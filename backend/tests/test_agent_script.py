"""연결기(scripts/agent.py) 테스트. 실제 Aside 대신 가짜 aside 실행 파일을 쓴다."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "agent.py"
_spec = importlib.util.spec_from_file_location("agent_script", SCRIPT)
agent = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(agent)

FAKE_ASIDE = """
import json, sys
print(json.dumps({"argv": sys.argv[1:], "stdin": sys.stdin.read() if "-" in sys.argv else ""}))
"""


class FakeApi:
    def __init__(self, jobs=None):
        self.jobs = list(jobs or [])
        self.sent = []

    def json(self, method, path, body=None):
        if path == "/api/agent/jobs/claim":
            return {"job": self.jobs.pop(0) if self.jobs else None}
        self.sent.append((path, body))
        return {"accepted": True}

    def request(self, method, path, body=None, timeout=30):
        return b"file-bytes"


@pytest.fixture
def fake_aside(tmp_path):
    path = tmp_path / "fake_aside.py"
    path.write_text(FAKE_ASIDE, encoding="utf-8")
    return f"{sys.executable} {path}"


def job(kind="k", profile="p-1"):
    return {"id": 7, "kind": kind, "bundle_id": 3, "payload": {}, "aside_profile": profile}


def test_aside_repl_uses_owner_profile_and_stdin(fake_aside):
    seen = {}

    def handler(j, ctx):
        run = ctx.aside_repl("console.log(1)")
        seen.update(run.json())
        assert ctx.download("/x", "a.xls").read_bytes() == b"file-bytes"
        return agent.Outcome("done", "ok", {"n": 1})

    api = FakeApi([job()])
    assert agent.serve_once(api, {"k": handler}, fake_aside) is True
    assert seen["argv"] == ["repl", "--profile", "p-1", "--json", "--file", "-"]
    assert seen["stdin"] == "console.log(1)"
    assert api.sent == [("/api/agent/jobs/7/result", {"status": "done", "message": "ok", "result": {"n": 1}})]


def test_aside_exec_args(fake_aside):
    seen = {}

    def handler(j, ctx):
        seen.update(ctx.aside_exec("read orders", timeout="5m").json())
        return agent.Outcome("done")

    agent.serve_once(FakeApi([job()]), {"k": handler}, fake_aside)
    assert seen["argv"] == ["exec", "--profile", "p-1", "--json", "--timeout", "5m", "read orders"]


def test_aside_exec_without_time_limit(fake_aside):
    """timeout=None이면 --timeout을 붙이지 않고 Aside가 끝날 때까지 기다린다(고르기, 2026-12-03 사용자)."""
    seen = {}

    def handler(j, ctx):
        seen.update(ctx.aside_exec("pick", timeout=None).json())
        return agent.Outcome("done")

    agent.serve_once(FakeApi([job()]), {"k": handler}, fake_aside)
    assert seen["argv"] == ["exec", "--profile", "p-1", "--json", "pick"]


def test_long_job_sends_alive_signal(fake_aside, monkeypatch):
    """작업하는 동안 ALIVE_SECONDS마다 '아직 하는 중'을 보낸다. 보내기가 실패해도 작업은 계속한다."""
    import threading

    monkeypatch.setattr(agent, "ALIVE_SECONDS", 0.05)
    beats = threading.Event()

    class Api(FakeApi):
        calls = 0

        def json(self, method, path, body=None):
            if path.endswith("/alive"):
                Api.calls += 1
                if Api.calls == 1:
                    raise ConnectionError("끊김")
                beats.set()
                return {"ok": True}
            return super().json(method, path, body)

    def slow(j, ctx):
        assert beats.wait(5)
        return agent.Outcome("done")

    api = Api([job()])
    agent.serve_once(api, {"k": slow}, fake_aside)
    assert Api.calls >= 2 and api.sent[-1][0] == "/api/agent/jobs/7/result"


def test_handler_error_becomes_needs_check(fake_aside):
    def boom(j, ctx):
        raise RuntimeError("x")

    api = FakeApi([job()])
    agent.serve_once(api, {"k": boom}, fake_aside)
    assert api.sent[0][1]["status"] == "needs_check"
    # 관리자가 원인을 보게 종류·글·난 곳을 결과에 남긴다(2026-12-02)
    detail = api.sent[0][1]["result"]["admin_detail"]
    assert detail.startswith("RuntimeError: x") and "test_agent_script.py:" in detail


def test_error_detail_hides_command_and_is_short():
    import subprocess

    secret_prompt = "지시문 " + "가" * 500
    detail = agent.error_detail(subprocess.TimeoutExpired(["aside", "exec", secret_prompt], 930))
    assert detail == "TimeoutExpired: 930초 안에 안 끝남" and secret_prompt[:20] not in detail
    assert len(agent.error_detail(ValueError("나" * 1000))) <= 300


def test_rejected_late_result_is_logged(fake_aside, capsys):
    """서버가 이미 끝난 작업으로 보면(accepted=false) 버려진 결과를 기록에 남긴다."""

    class Late(FakeApi):
        def json(self, method, path, body=None):
            if path.endswith("/result"):
                return {"accepted": False, "status": "needs_check"}
            return super().json(method, path, body)

    agent.serve_once(Late([job()]), {"k": lambda j, ctx: agent.Outcome("done", "읽었어요")}, fake_aside)
    out = capsys.readouterr().out
    assert "결과를 받지 않았어요(작업 7: 서버에서는 이미 needs_check)" in out and "done 읽었어요" in out


class DownApi(FakeApi):
    """결과 보내기만 정해진 오류를 내는 서버."""

    error: Exception | None = ConnectionError("끊김")
    claims = 0

    def json(self, method, path, body=None):
        if path.endswith("/claim"):
            self.claims += 1
        if path.endswith("/result") and self.error:
            raise self.error
        return super().json(method, path, body)


@pytest.fixture
def down(fake_aside, monkeypatch):
    monkeypatch.setattr(agent.time, "sleep", lambda _s: None)
    monkeypatch.setattr(agent, "_unsent", {})
    api = DownApi([job()])
    ran = []
    handlers = {"k": lambda j, ctx: ran.append(1) or agent.Outcome("done", "신청했어요", {"request_no": "GR1"})}
    agent.serve_once(api, handlers, fake_aside)  # 결과를 끝내 못 보냄
    return api, lambda: agent.serve_once(api, handlers, fake_aside), ran


def test_unsent_result_is_sent_before_next_claim(down):
    """못 보낸 결과는 버리지 않고, 서버에 다시 붙으면 새 작업을 받기 전에 보낸다. 작업을 다시 하지는 않는다(이슈 #45)."""
    api, serve, ran = down
    assert api.sent == [] and api.claims == 1
    with pytest.raises(ConnectionError):
        serve()
    assert api.claims == 1  # 아직 끊겨 있으면 새 작업을 받지 않는다
    api.error = None
    assert serve() is False
    body = {"status": "done", "message": "신청했어요", "result": {"request_no": "GR1"}}
    assert api.sent == [("/api/agent/jobs/7/result", body)] and api.claims == 2
    serve()
    assert len(api.sent) == 1 and ran == [1]


def test_unsent_result_gives_up_on_server_error(down, capsys):
    """서버가 그 결과에 계속 5xx로 답해도 다른 작업은 이어서 하고, 정해진 만큼만 다시 보낸다."""
    import urllib.error

    api, serve, _ran = down
    api.error = urllib.error.HTTPError("http://x", 500, "x", {}, None)
    for _ in range(agent.RESEND_TRIES):
        assert serve() is False
    assert api.claims == 1 + agent.RESEND_TRIES and agent._unsent == {}
    assert "끝내 보내지 못했어요(작업 7): done 신청했어요" in capsys.readouterr().out


def test_unknown_kind_fails_and_no_job_returns_false(fake_aside):
    api = FakeApi([job(kind="nope")])
    agent.serve_once(api, {"k": lambda j, c: agent.Outcome("done")}, fake_aside)
    assert api.sent[0][1]["status"] == "failed"
    assert agent.serve_once(FakeApi([]), {}, fake_aside) is False


def test_missing_profile_never_runs_aside(fake_aside):
    def handler(j, ctx):
        ctx.aside_repl("x")
        return agent.Outcome("done")

    api = FakeApi([job(profile="")])
    agent.serve_once(api, {"k": handler}, fake_aside)
    assert api.sent[0][1]["status"] == "needs_check"
    assert json.dumps(api.sent).find("p-1") == -1


def test_pid_file_written_and_superseded(tmp_path):
    """배포가 PowerShell 없이 연결기를 끄고 다시 켜졌는지 보게 번호 파일을 쓴다(2026-12-02)."""
    pid_file = tmp_path / "sub" / "agent.pid"
    agent.write_pid(str(pid_file))
    assert pid_file.read_text(encoding="ascii") == str(agent.os.getpid())
    assert agent.superseded(str(pid_file)) is False
    pid_file.write_text("999999", encoding="ascii")  # 새 연결기가 켜짐
    assert agent.superseded(str(pid_file)) is True
    pid_file.write_text("", encoding="ascii")  # 못 읽거나 비면 계속 돈다
    assert agent.superseded(str(pid_file)) is False
    assert agent.superseded(str(tmp_path / "none.pid")) is False


def test_serve_exits_when_newer_agent_took_over(tmp_path, monkeypatch):
    pid_file = tmp_path / "agent.pid"
    monkeypatch.setenv(agent.PID_ENV, str(pid_file))
    monkeypatch.setattr(agent, "read_token", lambda: "t")
    monkeypatch.setattr(agent, "load_handlers", lambda: {})

    def take_over(api, handlers, aside_bin):
        pid_file.write_text("999999", encoding="ascii")
        return False

    monkeypatch.setattr(agent, "serve_once", take_over)
    monkeypatch.setattr(agent.time, "sleep", lambda s: None)
    assert agent.main(["serve", "--server", "http://127.0.0.1:9"]) == agent.SUPERSEDED


def test_run_agent_cmd_sets_pid_file_and_stops_on_superseded():
    cmd = (SCRIPT.parent / "server" / "run_agent.cmd").read_text(encoding="utf-8")
    assert r"set AGENT_PID_FILE=%ProgramData%\infra-deploy\ruda-agent.pid" in cmd
    assert "if %errorlevel%==3 (" in cmd and "exit /b 0" in cmd


# 시간이 넘은 Aside 세션 멈추기. 가짜 aside는 부른 인자를 calls.jsonl에 적고, 지시문(JSON)대로 출력하고 끝낸다
STOP_ASIDE = """
import json, sys, time
from pathlib import Path
with Path(__file__).with_name("calls.jsonl").open("a", encoding="utf-8") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
if sys.argv[1] == "session":
    sys.exit(int(Path(__file__).with_name("stop_code").read_text()))
plan = json.loads(sys.stdin.read() if sys.argv[1] == "repl" else sys.argv[-1])
sys.stdout.write(plan.get("out", ""))
sys.stderr.write(plan.get("err", ""))
sys.stdout.flush()
sys.stderr.flush()
time.sleep(plan.get("sleep", 0))
sys.exit(plan.get("code", 0))
"""

TIMED_OUT = json.dumps({"session": {"id": "sess-123"}, "outcome": "timed_out", "answer": "비밀 답"})


@pytest.fixture
def stop_aside(tmp_path):
    path = tmp_path / "stop_aside.py"
    path.write_text(STOP_ASIDE, encoding="utf-8")
    (tmp_path / "stop_code").write_text("0")

    def calls():
        lines = (tmp_path / "calls.jsonl").read_text(encoding="utf-8").splitlines()
        return [argv for argv in map(json.loads, lines) if argv[0] == "session"]

    ctx = agent.Context(FakeApi(), job(), tmp_path, f"{sys.executable} {path}")
    return ctx, calls, tmp_path


@pytest.mark.parametrize("stop_code, word", [(0, "멈췄어요"), (1, "멈추지 못했어요")])
def test_aside_timed_out_stops_that_session_once(stop_aside, capsys, stop_code, word):
    ctx, calls, tmp = stop_aside
    (tmp / "stop_code").write_text(str(stop_code))
    run = ctx.aside_exec(json.dumps({"out": TIMED_OUT, "code": 1}), timeout="5m")
    assert (run.code, run.stdout) == (1, TIMED_OUT)  # 멈추기가 실패해도 결과는 그대로
    assert calls() == [["session", "stop", "sess-123"]]
    out = capsys.readouterr().out
    assert f"{word}: sess-123" in out and "비밀 답" not in out


@pytest.mark.parametrize("error", [OSError("없음"), agent.subprocess.TimeoutExpired("aside", 20)])
def test_stop_error_keeps_the_result(stop_aside, monkeypatch, error):
    ctx, _, _ = stop_aside
    real = agent.subprocess.run

    def run(cmd, **kwargs):
        if "session" in cmd:
            assert kwargs["timeout"] == agent.STOP_TIMEOUT_S
            raise error
        return real(cmd, **kwargs)

    monkeypatch.setattr(agent.subprocess, "run", run)
    assert ctx.aside_exec(json.dumps({"out": TIMED_OUT, "code": 1})).stdout == TIMED_OUT


@pytest.mark.parametrize(
    "err, stopped",
    [
        ("Session ID: sess-123\n지시문\n", [["session", "stop", "sess-123"]]),
        ("session: sess-123\nsession: sess-123\n", [["session", "stop", "sess-123"]]),
        ("", []),
        ("opened session sess-123 for you\n", []),  # 모르는 모양
        ("session: sess-123\nsession: sess-999\n", []),  # 어느 것인지 모름
        ("session id: --all\n", []),
    ],
)
def test_our_timeout_stops_only_a_clearly_named_session(stop_aside, monkeypatch, capsys, err, stopped):
    ctx, calls, tmp = stop_aside
    real = agent.subprocess.run

    def run(cmd, **kwargs):
        if "exec" in cmd:
            kwargs["timeout"] = 3  # 실제 제한(분)을 기다리지 않게
        return real(cmd, **kwargs)

    monkeypatch.setattr(agent.subprocess, "run", run)
    with pytest.raises(agent.subprocess.TimeoutExpired):
        ctx.aside_exec(json.dumps({"err": err, "sleep": 30}))
    assert calls() == stopped
    assert "지시문" not in capsys.readouterr().out


@pytest.mark.parametrize(
    "outcome, code, timeout",
    [("completed", 0, "5m"), ("error", 1, "5m"), ("timed_out", 1, None)],
)
def test_no_stop_for_other_outcomes(stop_aside, outcome, code, timeout):
    ctx, calls, _ = stop_aside
    out = json.dumps({"session": {"id": "sess-123"}, "outcome": outcome})
    ctx.aside_exec(json.dumps({"out": out, "code": code}), timeout=timeout)
    assert calls() == []


def test_repl_never_stops_a_session(stop_aside):
    ctx, calls, _ = stop_aside
    ctx.aside_repl(json.dumps({"out": TIMED_OUT, "code": 1}))
    assert calls() == []
