"""Aside 연결기(공용 뼈대, 메인 담당). Windows PC에서 돌린다. Python 3.12 표준 라이브러리만 쓴다.

    python scripts/agent.py serve [--server http://localhost:8000] [--once]
    python scripts/agent.py ping

하는 일
- 서버에서 작업(jobs)을 하나씩 가져와(claim) 기능별 작업 코드에 넘기고, 결과를 서버에 보낸다.
- 기능별 작업 코드: scripts/asap_jobs.py(에이셉), scripts/pdd_jobs.py(핀둬둬). 각 파일의 HANDLERS = {kind: 함수}.
  함수 모양: handler(job: dict, ctx: Context) -> Outcome
- Aside는 작업 주인의 프로필(job["aside_profile"])로만 실행한다. 프로필이 없으면 서버가 작업을 주지 않는다.

안전
- 작업 코드에서 예외가 나면 '실패'가 아니라 '확인 필요(needs_check)'로 보낸다. 올리기·결제처럼 실제로 됐는지 모르는
  일을 다시 하지 않게 하려는 것이다. 다시 해도 되는 일은 작업 코드가 Outcome("failed", ...)를 직접 돌려준다.
- 결과 보내기는 연결 오류면 같은 요청을 다시 보낸다. Aside를 다시 실행하지는 않는다.
  끝내 못 보낸 결과는 들고 있다가, 서버에 다시 붙으면 다음 작업을 받기 전에 먼저 보낸다(_unsent. 연결기를 끄면 잃는다).
- 토큰은 환경 변수 AGENT_TOKEN 또는 저장소 루트 .env에서 읽는다. 로그에 찍지 않는다.
- 시험용: 환경 변수 ASIDE_BIN으로 가짜 aside 실행 파일을 쓸 수 있다.
"""

import argparse
import contextlib
import http.client
import importlib.util
import json
import os
import queue
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JOB_MODULES = ("asap_jobs", "pdd_jobs")
POLL_SECONDS = 6
RESULT_RETRIES = 5
RESEND_TRIES = 20  # 들고 있던 결과에 서버가 계속 오류(5xx)로 답하면 이만큼만 다시 보낸다


@dataclass
class Outcome:
    status: str  # done / failed / needs_check
    message: str = ""
    result: dict = field(default_factory=dict)


@dataclass
class AsideRun:
    code: int
    stdout: str
    stderr: str

    def json(self) -> dict:
        try:
            value = json.loads(self.stdout.strip() or "{}")
        except ValueError:
            return {}
        return value if isinstance(value, dict) else {"value": value}


STOP_TIMEOUT_S = 20
_SESSION_ID = r"[A-Za-z0-9][A-Za-z0-9_-]*"
# 시간이 넘어 끊었을 때 stderr에서 id를 찾는 줄. 실제 Aside 출력 모양은 아직 확인 못 해서, 줄 전체가 "session id: <id>" 꼴일 때만 믿는다
_SESSION_LINE = re.compile(rf"^[ \t]*session(?:[ _-]?id)?[ \t]*[:=][ \t]*({_SESSION_ID})[ \t\r]*$", re.IGNORECASE | re.MULTILINE)


def _receipt_session_id(receipt: dict) -> str:
    """aside exec --json 결과의 session.id. 명령 인자로 써도 되는 모양이 아니면 빈 글."""
    session = receipt.get("session")
    value = session.get("id") if isinstance(session, dict) else None
    return value if isinstance(value, str) and re.fullmatch(_SESSION_ID, value) else ""


def _partial_session_id(stdout: str | bytes | None, stderr: str | bytes | None) -> str:
    """끊기 전까지 나온 출력에서 세션 id를 찾는다. 없거나 서로 다른 것이 둘 이상이면 빈 글(짐작해서 멈추지 않는다)."""
    out, err = (v.decode("utf-8", "replace") if isinstance(v, bytes) else v or "" for v in (stdout, stderr))
    found = {_receipt_session_id(AsideRun(0, out, "").json()), *_SESSION_LINE.findall(err)} - {""}
    return found.pop() if len(found) == 1 else ""


def _is_timeout(error: Exception | None) -> bool:
    reason = getattr(error, "reason", None) if isinstance(error, urllib.error.URLError) else error
    return isinstance(reason, TimeoutError)


class Api:
    """server는 쉼표로 여러 주소를 줄 수 있다. 앞 주소가 연결 오류·시간 초과면 그 요청을 다음 주소로 다시 보낸다.
    서버 노트북: Tailscale 주소 먼저, 127.0.0.1(WSL 중계) 다음(2026-12-03 infra: 루프백 중계가 10~20초씩 끊김).
    같은 요청이 두 번 닿아도 괜찮게 서버 쪽이 맞춰 둔다(작업 받기 표, 결과는 한 번만 받음)."""

    def __init__(self, server: str, token: str):
        self.servers = [s.strip().rstrip("/") for s in server.split(",") if s.strip()]
        self.token = token

    # 주소를 한 바퀴 다 실패하면 쉬었다가 다시 돈다(2026-12-10 infra: Windows→WSL 중계가 가끔 연결을 바로 끊음, curl 56,
    # 1분 안에 회복. Tailscale·127.0.0.1 둘 다 이 중계를 지나 함께 끊긴다). 시간 초과만으로 실패한 바퀴는 다시 돌지 않는다
    # (서버가 멈춘 경우 오래 묶이지 않게).
    RETRY_WAITS = (2, 5)

    def request(self, method: str, path: str, body: dict | None = None, timeout: float = 30) -> bytes:
        error: Exception | None = None
        for wait in (0, *self.RETRY_WAITS):
            if wait:
                if _is_timeout(error):
                    break
                time.sleep(wait)
            for base in self.servers:
                try:
                    return self._send(base, method, path, body, timeout)
                except urllib.error.HTTPError:
                    raise  # 서버가 대답했다(401·500 등). 다른 주소로 다시 보내지 않는다
                except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                    error = e
                except http.client.HTTPException as e:  # 응답을 읽다 끊김(IncompleteRead 등): 연결 오류로 본다
                    error = ConnectionError(f"응답을 끝까지 받지 못했어요({type(e).__name__})")
        raise error or urllib.error.URLError("서버 주소가 없어요")

    def _send(self, base: str, method: str, path: str, body: dict | None, timeout: float) -> bytes:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(base + path, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()

    def json(self, method: str, path: str, body: dict | None = None) -> dict:
        raw = self.request(method, path, body)
        return json.loads(raw.decode() or "{}")


MCP_START_S = 20  # `aside mcp`가 켜지고 첫 대답을 하기까지
MCP_CLOSE_S = 5   # stdin을 닫은 뒤 스스로 끝나기를 기다리는 시간. 넘으면 강제로 끝낸다


class AsideMcp:
    """`aside mcp` 프로세스 하나(stdio, 줄마다 JSON-RPC 하나). repl을 여러 번 불러도 연 탭이 이어진다(2026-12-31).

    `aside repl`은 한 번에 120초가 끝이고, 끝나면 연 탭도 닫힌다. 이 세션은 프로세스가 끝날 때 탭이 닫힌다.
    - 부르는 도구는 repl 하나뿐이다.
    - 주고받은 글에는 QR·쿠키·주소가 섞일 수 있어 기록이나 오류 글에 넣지 않는다. 어떻게 됐는지는 정해진 이름으로만 준다.
    - 읽기와 쓰기는 따로 도는 스레드가 한다. 대답이 없거나 파이프가 막혀도 부른 쪽은 정해진 시간에 돌아온다.
    - 쓴 쪽은 끝날 때 꼭 close()를 부른다.
    연결기가 강제로 꺼지면(배포) close()를 부르지 못한다. 그때는 stdin이 닫히면 `aside mcp`가 스스로 끝나며 탭을 닫는 것에 기댄다
    (2026-12-31 회사 PC의 Aside 1.26: 부르는 도중 부모를 강제로 껐더니 3초 안에 프로세스와 탭이 모두 닫혔다)."""

    def __init__(self, cmd: list[str], cwd: Path):
        self._cmd, self._cwd = cmd, cwd
        self._proc: subprocess.Popen | None = None
        self._inbox: queue.Queue = queue.Queue()   # 받은 대답(None이면 프로세스가 끝남)
        self._outbox: queue.Queue = queue.Queue()  # 보낼 줄(None이면 stdin을 닫는다)
        self._last_id = 0
        self._closing = threading.Lock()

    def start(self) -> bool:
        """켜고 인사한다. 안 켜지거나 repl 도구가 없으면(Aside 판이 다름) False."""
        try:
            self._proc = subprocess.Popen(self._cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                          cwd=self._cwd, start_new_session=os.name != "nt")
        except OSError:
            return False
        for work in (self._read, self._write):
            threading.Thread(target=work, name=f"aside-mcp-{work.__name__}", daemon=True).start()
        hello = {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "ruda-agent", "version": "1"}}
        if self._ask("initialize", hello, MCP_START_S)[0] != "ok":
            return False
        self._send({"method": "notifications/initialized"})
        did, listed = self._ask("tools/list", {}, MCP_START_S)
        if did in ("timeout", "died"):
            return False
        tools = listed.get("tools")
        if did != "ok" or not isinstance(tools, list) or listed.get("nextCursor"):
            return True  # 목록을 다 못 봤다. 없으면 부를 때 안다
        return any(isinstance(t, dict) and t.get("name") == "repl" for t in tools)

    def repl(self, code: str, timeout_s: float, title: str = "ruda") -> tuple[str, str]:
        """코드를 이어지는 세션에서 돌린다. (어떻게 됐나, console.log 글).
        ok / call_error(오류로 끝남) / timeout(대답이 없음. 이 세션은 더 쓰지 않는다) / died(프로세스가 끝남). ok가 아니면 글은 빈 글자."""
        did, result = self._ask("tools/call", {"name": "repl", "arguments": {"title": title, "code": code}}, timeout_s)
        if did != "ok":
            return did, ""
        if result.get("isError"):
            return "call_error", ""
        parts = result.get("content") if isinstance(result.get("content"), list) else []
        return "ok", "\n".join(p["text"] for p in parts if isinstance(p, dict) and isinstance(p.get("text"), str))

    def close(self) -> None:
        """stdin을 닫아 스스로 끝나게 하고(탭도 닫힌다), 안 끝나면 강제로 끝낸다. 몇 번을 불러도, 다른 스레드에서 불러도 된다."""
        proc = self._proc
        if proc is None:
            return
        with self._closing:
            self._outbox.put(None)
            try:
                proc.wait(MCP_CLOSE_S)
            except subprocess.TimeoutExpired:
                self._kill(proc)

    @staticmethod
    def _kill(proc: subprocess.Popen) -> None:
        with contextlib.suppress(OSError, subprocess.SubprocessError):  # 딸린 프로세스까지 끝낸다
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=STOP_TIMEOUT_S)
            else:
                os.killpg(proc.pid, signal.SIGKILL)
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            proc.kill()
            proc.wait(MCP_CLOSE_S)

    def _send(self, message: dict) -> None:
        self._outbox.put(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")

    def _ask(self, method: str, params: dict, timeout_s: float) -> tuple[str, dict]:
        self._last_id += 1
        self._send({"id": self._last_id, "method": method, "params": params})
        deadline = time.monotonic() + timeout_s
        while True:
            try:
                answer = self._inbox.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                return "timeout", {}
            if answer is None:
                self._inbox.put(None)  # 다음에 물어도 바로 안다
                return "died", {}
            if answer.get("id") == self._last_id:  # 앞의 물음에 늦게 온 대답은 버린다
                result = answer.get("result")
                return ("ok", result) if isinstance(result, dict) else ("call_error", {})

    def _read(self) -> None:
        with contextlib.suppress(OSError, ValueError), self._proc.stdout as lines:
            for line in lines:
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(message, dict) or "id" not in message:
                    continue
                if "method" not in message:
                    self._inbox.put(message)
                elif message["method"] == "ping":
                    self._send({"id": message["id"], "result": {}})
                else:  # Aside가 우리에게 시키는 것은 하지 않는다
                    self._send({"id": message["id"], "error": {"code": -32601, "message": "not supported"}})
        self._inbox.put(None)

    def _write(self) -> None:
        with contextlib.suppress(OSError, ValueError), self._proc.stdin as pipe:
            while (line := self._outbox.get()) is not None:
                pipe.write(line)
                pipe.flush()


class Context:
    """작업 코드에 넘기는 도구. 작업마다 빈 작업 폴더(workdir)를 준다."""

    def __init__(self, api: Api, job: dict, workdir: Path, aside_bin: str):
        self.api = api
        self.job = job
        self.workdir = workdir
        self.profile = job.get("aside_profile", "")
        self.aside_bin = aside_bin

    def download(self, path: str, name: str) -> Path:
        target = self.workdir / name
        target.write_bytes(self.api.request("GET", path, timeout=60))
        return target

    def _aside(self, args: list[str], stdin: str | None, timeout_s: int | None) -> AsideRun:
        if not self.profile:
            raise RuntimeError("Aside 프로필이 없어 실행하지 않아요")
        cmd = [*self.aside_bin.split(), *args[:1], "--profile", self.profile, *args[1:]]
        proc = subprocess.run(
            cmd,
            input=stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=None if timeout_s is None else timeout_s + 30,
            cwd=self.workdir,
        )
        return AsideRun(proc.returncode, proc.stdout, proc.stderr)

    def aside_repl(self, code: str, timeout_s: int = 120) -> AsideRun:
        """Playwright 방식 코드를 Aside 브라우저에서 돌린다(정해진 순서의 일). 코드는 stdin으로 넘긴다."""
        return self._aside(["repl", "--json", "--file", "-"], code, timeout_s)

    def aside_mcp(self) -> AsideMcp | None:
        """여러 번 이어서 부를 수 있는 Aside 세션을 연다(탭을 120초 넘게 붙잡을 때). 못 열면 None. 쓴 쪽이 close()를 부른다."""
        if not self.profile:
            raise RuntimeError("Aside 프로필이 없어 실행하지 않아요")
        session = AsideMcp([*self.aside_bin.split(), "mcp", "--profile", self.profile], self.workdir)
        if session.start():
            return session
        session.close()
        return None

    def aside_exec(self, prompt: str, timeout: str | None = "15m", permission: str | None = None) -> AsideRun:
        """AI 브라우저 작업(읽기·고르기 등). permission은 파일을 써야 할 때만 준다.
        timeout=None이면 시간 제한 없이 Aside가 끝날 때까지(성공·오류) 기다린다(고르기, 2026-12-03 사용자)."""
        args = ["exec", "--json"] + (["--timeout", timeout] if timeout else [])
        if permission:
            args += ["--permission", permission]
        if timeout is None:
            return self._aside([*args, prompt], None, None)
        minutes = int(timeout.rstrip("m")) if timeout.endswith("m") else 15
        try:
            run = self._aside([*args, prompt], None, minutes * 60)
        except subprocess.TimeoutExpired as e:
            self._stop_session(_partial_session_id(e.stdout, e.stderr))
            raise
        if run.code == 1:
            receipt = run.json()
            if receipt.get("outcome") == "timed_out":
                self._stop_session(_receipt_session_id(receipt))
        return run

    def _stop_session(self, session_id: str) -> None:
        """시간이 넘은 Aside 세션을 멈춘다(--timeout은 기다리기만 끝내고 세션은 계속 돈다). 실패해도 원래 결과는 그대로.
        기록에는 멈췄는지와 세션 id만 남긴다. `session stop`에는 --profile이 없어 _aside를 거치지 않는다."""
        if not session_id:
            log("시간이 넘은 Aside 세션을 멈추지 못했어요(세션 id를 못 찾음)")
            return
        try:
            stopped = (
                subprocess.run(
                    [*self.aside_bin.split(), "session", "stop", session_id],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=STOP_TIMEOUT_S,
                    cwd=self.workdir,
                ).returncode
                == 0
            )
        except (OSError, subprocess.SubprocessError):
            stopped = False
        log(f"시간이 넘은 Aside 세션을 {'멈췄어요' if stopped else '멈추지 못했어요'}: {session_id}")


def read_token() -> str:
    token = os.environ.get("AGENT_TOKEN", "")
    env_file = ROOT / ".env"
    if not token and env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if line.startswith("AGENT_TOKEN="):
                token = line.split("=", 1)[1].strip()
    return token


def load_handlers() -> dict:
    handlers: dict = {}
    for name in JOB_MODULES:
        path = Path(__file__).with_name(f"{name}.py")
        if not path.exists():
            continue
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        handlers.update(getattr(module, "HANDLERS", {}))
    return handlers


def _error_text(e: BaseException) -> str:
    """오류에서 남겨도 되는 글. 명령(지시문)과 화면 출력, 값이 섞일 수 있는 글(ValueError·KeyError 등)은 버린다."""
    if isinstance(e, subprocess.TimeoutExpired):
        return f"{e.timeout:.0f}초 안에 안 끝남"
    if isinstance(e, subprocess.CalledProcessError):
        return f"끝 코드 {e.returncode}"
    if isinstance(e, (OSError, RuntimeError, TypeError, AttributeError)):
        return str(e)
    return ""


def error_detail(e: Exception) -> str:
    """관리자가 볼 오류 한 줄: 종류, 글(_error_text), 난 곳(파일:줄)."""
    text = _error_text(e)
    frames = traceback.extract_tb(e.__traceback__)
    where = f" @ {Path(frames[-1].filename).name}:{frames[-1].lineno}" if frames else ""
    return (f"{type(e).__name__}: {text}" if text else type(e).__name__)[:300] + where


def safe_traceback(e: BaseException) -> str:
    """기록에 남길 traceback. 파이썬 기본 traceback은 오류 글에 실행한 명령(지시문이 통째로 든다)을 찍어 쓰지 않는다.
    난 곳(파일:줄 함수)과 종류, _error_text만 남긴다. 원인이 된 오류도 이어서 적는다."""
    parts, seen = [], set()
    error: BaseException | None = e
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        lines = [f"  {Path(f.filename).name}:{f.lineno} {f.name}" for f in traceback.extract_tb(error.__traceback__)]
        text = _error_text(error)[:300]
        lines.append(f"{type(error).__name__}: {text}" if text else type(error).__name__)
        parts.append("\n".join(lines))
        error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
    return "\n이 오류의 원인:\n".join(parts)


def log_uncaught(_type, error: BaseException, _tb=None) -> None:
    """잡지 않은 오류(sys.excepthook). agent.log에는 stderr도 들어간다."""
    log(f"연결기 오류:\n{safe_traceback(error)}")


ALIVE_SECONDS = 60


@contextlib.contextmanager
def keep_alive(api: Api, job_id: int):
    """작업하는 동안 ALIVE_SECONDS마다 서버에 '아직 하는 중'을 보낸다. 서버는 이 신호가 20분 끊겨야 '확인 필요'로 둔다.
    그래서 고르기처럼 오래 걸리는 작업도 시간 제한 없이 끝까지 할 수 있다(2026-12-03 사용자). 못 보내면 다음 차례에 다시 보낸다."""
    stop = threading.Event()

    def beat() -> None:
        while not stop.wait(ALIVE_SECONDS):
            try:
                api.json("POST", f"/api/agent/jobs/{job_id}/alive", {})
            except Exception as e:  # 연결 오류 등: 작업은 계속한다
                log(f"작업 {job_id} '하는 중' 신호를 못 보냈어요: {e}")

    thread = threading.Thread(target=beat, name=f"alive-{job_id}", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=5)


def run_job(api: Api, job: dict, handlers: dict, aside_bin: str) -> Outcome:
    handler = handlers.get(job["kind"])
    if handler is None:
        return Outcome("failed", f"이 연결기는 '{job['kind']}' 작업을 모르네요. 연결기를 새로 받아 주세요.")
    with tempfile.TemporaryDirectory(prefix=f"job{job['id']}-") as tmp, keep_alive(api, job["id"]):
        ctx = Context(api, job, Path(tmp), aside_bin)
        try:
            outcome = handler(job, ctx)
        except Exception as e:  # 작업 코드 오류: 실제로 됐는지 모르므로 확인 필요
            # 원인을 노트북에 들어가지 않고 볼 수 있게 기록과 결과(admin_detail)에 남긴다(2026-12-02 검토)
            log(f"작업 {job['id']} 오류: {safe_traceback(e)}")
            return Outcome(
                "needs_check",
                f"작업 중 오류가 나서 멈췄어요({type(e).__name__}). 실제로 됐는지 확인해 주세요.",
                {"admin_detail": error_detail(e)},
            )
    if outcome.status not in ("done", "failed", "needs_check"):
        return Outcome("needs_check", "작업 결과를 알 수 없어요. 확인해 주세요.")
    return outcome


_unsent: dict[int, dict] = {}  # 끝내 못 보낸 결과 {작업 번호: {"body", "tries"}}


def _post_result(api: Api, job_id: int, body: dict) -> None:
    """결과를 한 번 보낸다. 다시 보내 볼 만한 오류(연결 오류, 5xx)면 예외."""
    try:
        answer = api.json("POST", f"/api/agent/jobs/{job_id}/result", body)
    except urllib.error.HTTPError as e:
        if e.code >= 500:
            raise
        log(f"결과를 받지 않았어요(작업 {job_id}, HTTP {e.code})")
        return
    if answer.get("accepted") is False:
        # 서버가 이미 끝난 작업으로 봄. '하는 중' 신호가 20분 끊겨 닫힌 것이면 올리기·고르기는 늦어도 받지만,
        # 그 사이 사람이 손댔거나 다른 종류면 반영하지 않는다
        log(f"결과를 받지 않았어요(작업 {job_id}: 서버에서는 이미 {answer.get('status')}). 보낸 결과: {body['status']} {body['message']}")


def send_result(api: Api, job_id: int, outcome: Outcome) -> None:
    body = {"status": outcome.status, "message": outcome.message, "result": outcome.result}
    for attempt in range(RESULT_RETRIES):
        try:
            return _post_result(api, job_id, body)
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            time.sleep(min(30, 2**attempt))
    _unsent[job_id] = {"body": body, "tries": 0}
    log(f"결과를 보내지 못했어요(작업 {job_id}). 서버에 다시 붙으면 다시 보내요.")


def resend_results(api: Api) -> None:
    """들고 있던 결과를 다시 보낸다. 연결 오류는 그대로 올려 이번 차례에는 새 작업을 받지 않는다."""
    for job_id, item in list(_unsent.items()):
        try:
            _post_result(api, job_id, item["body"])
        except urllib.error.HTTPError:
            item["tries"] += 1
            if item["tries"] < RESEND_TRIES:
                continue
            log(f"결과를 끝내 보내지 못했어요(작업 {job_id}): {item['body']['status']} {item['body']['message']}")
        else:
            log(f"들고 있던 결과를 보냈어요(작업 {job_id})")
        del _unsent[job_id]


def result_note(outcome: Outcome) -> str:
    """기록에 덧붙일 결과 요약(단계, 보안 확인 기다린 결과). 서버가 결과를 버려도 노트북 기록에는 남는다(2026-12-03)."""
    keys = ("stage", "wait", "wait_path")
    parts = [f"{k}={outcome.result[k]}" for k in keys if isinstance(outcome.result, dict) and outcome.result.get(k)]
    return f" [{' '.join(parts)}]" if parts else ""


# 작업 받기 표. 대답을 못 받으면(연결 끊김) 같은 표로 다시 물어 서버가 이미 준 작업을 다시 받는다.
# 대답을 받으면 다음 물음에는 새 표를 쓴다(2026-12-03 작업 82: 서버는 줬는데 대답이 끊겨 60분 묶임).
_claim = {"token": ""}


def serve_once(api: Api, handlers: dict, aside_bin: str) -> bool:
    """작업이 있으면 하나 하고 True."""
    resend_results(api)
    if not _claim["token"]:
        _claim["token"] = uuid.uuid4().hex
    claimed = api.json("POST", "/api/agent/jobs/claim", {"kinds": sorted(handlers), "claim_token": _claim["token"]})
    _claim["token"] = ""
    job = claimed.get("job")
    if not job:
        return False
    log(f"작업 {job['id']} 시작: {job['kind']}")
    outcome = run_job(api, job, handlers, aside_bin)
    log(f"작업 {job['id']} 끝: {outcome.status} {outcome.message}{result_note(outcome)}")
    send_result(api, job["id"], outcome)
    return True


def log(text: str) -> None:
    print(time.strftime("%H:%M:%S"), text, flush=True)


# 연결기 번호(PID) 파일. 배포(infra ci-cd/deploy.sh)가 PowerShell 없이 이 번호로 끄고, 다시 켜졌는지 본다(2026-12-02).
# run_agent.cmd가 AGENT_PID_FILE을 정한다. 다른 연결기가 이 파일을 새 번호로 바꾸면 이 연결기는 끝낸다(겹쳐 돌지 않게).
PID_ENV = "AGENT_PID_FILE"
SUPERSEDED = 3  # run_agent.cmd는 이 끝 코드면 다시 켜지 않는다


def write_pid(path: str) -> None:
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(str(os.getpid()), encoding="ascii")
    except OSError as e:
        log(f"연결기 번호 파일을 못 썼어요: {e}")


def superseded(path: str) -> bool:
    """번호 파일에 다른 번호가 적혔으면(새 연결기가 켜짐) True. 못 읽으면 False(계속 돈다)."""
    try:
        text = Path(path).read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return False
    return text.isdigit() and text != str(os.getpid())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python scripts/agent.py")
    parser.add_argument("cmd", choices=["serve", "ping"])
    parser.add_argument("--server", default=os.environ.get("AGENT_SERVER", "http://localhost:8000"))
    parser.add_argument("--once", action="store_true", help="작업 하나만 하고 끝낸다")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # Windows 콘솔에서 한글이 깨지지 않게
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    token = read_token()
    if not token:
        print("AGENT_TOKEN이 없어요(.env 또는 환경 변수)", file=sys.stderr)
        return 2
    api = Api(args.server, token)
    handlers = load_handlers()
    aside_bin = os.environ.get("ASIDE_BIN", "aside")

    if args.cmd == "ping":
        print(api.json("GET", "/api/agent/ping"), "연결기 작업:", sorted(handlers))
        return 0

    pid_file = os.environ.get(PID_ENV, "").strip()
    if pid_file:
        write_pid(pid_file)
    log(f"연결기 시작: {args.server}, 작업 {sorted(handlers) or '없음'}, 번호 {os.getpid()}")
    while True:
        if pid_file and superseded(pid_file):
            log("새 연결기가 켜져서 이 연결기는 끝내요")
            return SUPERSEDED
        try:
            did = serve_once(api, handlers, aside_bin)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            log(f"서버에 연결하지 못했어요: {e}")
            did = False
        if args.once:
            return 0
        time.sleep(1 if did else POLL_SECONDS)


if __name__ == "__main__":
    sys.excepthook = log_uncaught
    threading.excepthook = lambda args: log_uncaught(args.exc_type, args.exc_value or args.exc_type())
    sys.exit(main())
