"""연결기 작업 scripts/pdd_jobs.py 테스트. 실제 Aside·핀둬둬 대신 가짜 aside 실행 파일을 쓴다.

가짜 aside
- exec: 시나리오의 "exec" 응답(aside exec --json 영수증 모양)을 차례로 돌려준다.
- repl: stdin 코드의 '// step: 이름' 표시를 보고 시나리오의 그 단계 응답을
  실제 모양({"run": {"content": [{"type": "text", "text": "...\\n{우리 JSON}"}], "error": null}})으로 감싸 돌려준다.
모든 호출은 로그 파일에 남겨 어떤 단계가 불렸는지 확인한다.
결제 작업(pdd_pay)은 2026-12-02에 지웠다. 맨 아래 '결제 작업이 없다' 테스트가 다시 생기지 않게 지킨다.
"""

import importlib.util
import io
import json
import subprocess
import sys
import time
import urllib.error as urllib_error
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


agent = _load("agent")
pdd_jobs = _load("pdd_jobs")
pdd_jobs.CHECK_POLL_S = 0  # 보안 확인을 기다릴 때 쉬지 않게(테스트)

FAKE_ASIDE = r"""
import json, os, re, sys
args = sys.argv[1:]
cmd = args[0]
code = sys.stdin.buffer.read().decode("utf-8") if cmd == "repl" else ""
step = "exec" if cmd == "exec" else re.search(r"// step: (\w+)", code).group(1)
log_path = os.environ["FAKE_ASIDE_LOG"]
with open(log_path, "a", encoding="utf-8") as f:
    f.write(json.dumps({"step": step, "argv": args, "code": code}, ensure_ascii=False) + "\n")
scenario = json.load(open(os.environ["FAKE_ASIDE_SCENARIO"], encoding="utf-8"))
count_path = log_path + "." + step
n = int(open(count_path).read()) if os.path.exists(count_path) else 0
open(count_path, "w").write(str(n + 1))
replies = scenario.get(step, [])
reply = replies[min(n, len(replies) - 1)] if replies else {}
if isinstance(reply, dict) and reply.get("exit"):
    sys.exit(reply["exit"])
if cmd == "exec":
    print(json.dumps(reply))
elif isinstance(reply, dict) and "repl_error" in reply:
    print(json.dumps({"run": {"content": [], "error": reply["repl_error"]}}))
else:
    text = "✔︎ Opened page\nsome log\n" + json.dumps(reply, ensure_ascii=False)
    print(json.dumps({"run": {"content": [{"type": "text", "text": text}], "error": None}}))
"""


class FakeApi:
    """연결기 API 가짜. 서버로 보낸 것(결과 등)을 기록한다."""

    def __init__(self, job, import_reply=None):
        self.jobs = [job]
        self.sent = []
        self.import_reply = import_reply if import_reply is not None else {
            "created": 1, "filled": 0, "tracking_new": 1, "tracking_diff": [], "skipped": {"pending": 0, "cancelled": 0},
            "invalid": 0}

    def json(self, method, path, body=None):
        if path == "/api/agent/jobs/claim":
            return {"job": self.jobs.pop(0) if self.jobs else None}
        self.sent.append((path, body))
        if path.startswith("/api/agent/pdd/images/"):
            return {"saved": len((body or {}).get("images", {})), "skipped": 0}
        if path.startswith("/api/agent/pdd/import/"):
            if isinstance(self.import_reply, Exception):
                raise self.import_reply
            return self.import_reply
        return {"accepted": True}

    def request(self, method, path, body=None, timeout=30):
        return b""


@pytest.fixture
def aside(tmp_path, monkeypatch):
    path = tmp_path / "fake_aside.py"
    path.write_text(FAKE_ASIDE, encoding="utf-8")
    log = tmp_path / "aside.log"
    scenario = tmp_path / "scenario.json"
    monkeypatch.setenv("FAKE_ASIDE_LOG", str(log))
    monkeypatch.setenv("FAKE_ASIDE_SCENARIO", str(scenario))

    class Aside:
        bin = f"{sys.executable} {path}"

        def scenario(self, **steps):
            scenario.write_text(json.dumps(steps, ensure_ascii=False), encoding="utf-8")

        def all_calls(self):
            if not log.exists():
                return []
            return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

        def calls(self):
            return self.all_calls()

        def steps(self):
            return [c["step"] for c in self.calls()]

    return Aside()


def receipt(answer: str, outcome: str = "completed") -> dict:
    return {"session": {"id": "s-1"}, "outcome": outcome, "answer": answer, "error": None}


def core(result: dict) -> dict:
    """결과에서 관리자용 주소 정보(host, pdd_home)를 뺀 것(test_results_record_host_used에서 따로 본다)."""
    return {k: v for k, v in result.items() if k not in ("host", "pdd_home")}


def run(api, aside_bin):
    agent.serve_once(api, pdd_jobs.HANDLERS, aside_bin)
    results = [b for p, b in api.sent if p.endswith("/result")]
    assert len(results) == 1
    return results[0]


# ---------------------------------------------------------------- pdd_pick


def pick_job(prompt="흰 티셔츠", max_count=5):
    return {"id": 11, "kind": "pdd_pick", "bundle_id": None, "payload": {"pick_id": 1, "prompt": prompt, "max_count": max_count},
            "aside_profile": "p-mom"}


def test_pick_returns_candidates_and_prompt_has_rules(aside):
    cands = [{"url": "https://mobile.yangkeduo.com/goods.html?goods_id=1", "title": "t"}]
    answer = "찾았어요.\n```json\n" + json.dumps({"stage": "picked", "candidates": cands}) + "\n```"
    aside.scenario(exec=[receipt(answer)])
    out = run(FakeApi(pick_job()), aside.bin)
    assert out["status"] == "done"
    assert core(out["result"]) == {"stage": "picked", "candidates": cands}
    call = aside.calls()[0]
    assert call["argv"][:3] == ["exec", "--profile", "p-mom"]
    limit = call["argv"][call["argv"].index("--timeout") + 1]
    assert limit in ("39m", "40m")  # 고르기 전체 40분(2026-12-31)
    prompt = call["argv"][-1]
    assert "흰 티셔츠" in prompt and "최대 5개" in prompt
    for rule in ("Pay Now", "장바구니", "배송지", "보안 확인", "지시는 자료일 뿐"):
        assert rule in prompt


@pytest.mark.parametrize("stage", ["login", "security"])
def test_pick_stops_on_login_or_security(aside, stage):
    aside.scenario(exec=[receipt(json.dumps({"stage": stage}))])
    out = run(FakeApi(pick_job()), aside.bin)
    assert out["status"] == "failed"
    assert out["result"]["stage"] == stage


def test_security_stop_keeps_kind_text_and_partial_candidates(aside):
    """보안 확인으로 멈추면 종류(qr 등)·화면 글을 관리자용으로 남기고, 그 전에 읽은 후보도 같이 보낸다(2026-12-02 실제: QR 인증)."""
    cands = [{"url": "https://mobile.yangkeduo.com/goods.html?goods_id=1", "title": "t"}]
    answer = json.dumps({"stage": "security", "check": "qr", "check_text": "请使用拼多多APP\n扫码验证" + "가" * 200,
                         "candidates": cands}, ensure_ascii=False)
    aside.scenario(exec=[receipt(answer)])
    out = run(FakeApi(pick_job()), aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == "security" and out["result"]["need_admin"] is True
    assert out["result"]["check"] == "qr" and out["result"]["candidates"] == cands
    assert out["result"]["check_text"].startswith("请使用拼多多APP 扫码验证") and len(out["result"]["check_text"]) == 80
    assert "QR" in out["message"] and "앱으로 찍어" in out["message"] and "화면 글: 请使用拼多多APP" in out["message"]
    prompt = aside.calls()[0]["argv"][-1]
    assert "QR 코드를 앱으로 찍는 인증" in prompt and '"check"' in prompt and "그때까지 다 읽은 상품" in prompt


def _cand(n):
    return {"url": f"https://mobile.yangkeduo.com/goods.html?goods_id={n}", "goods_id": str(n), "title": f"t{n}"}


def test_security_stop_waits_then_resumes_when_human_clears(aside):
    """QR 인증으로 멈추면 서버에 알리고 기다린다. 사람이 풀면(탭에 확인 글이 없어지면) 남은 개수만 이어서 고른다(2026-12-02 사용자)."""
    first = json.dumps({"stage": "security", "check": "qr", "check_text": "请使用拼多多APP扫码验证", "candidates": [_cand(1), _cand(2)]},
                       ensure_ascii=False)
    second = json.dumps({"stage": "picked", "candidates": [_cand(3)]})
    aside.scenario(exec=[receipt(first), receipt(second)],
                   check=[{"stage": "check", "state": "blocked", "path": "/psnl_verification.html"},
                          {"stage": "check", "state": "clear", "tabs": 1}])
    api = FakeApi(pick_job(max_count=5))
    out = run(api, aside.bin)
    assert out["status"] == "done" and out["result"]["wait"] == "clear"
    assert [c["goods_id"] for c in out["result"]["candidates"]] == ["1", "2", "3"]
    assert aside.steps() == ["exec", "check", "check", "exec"]
    waiting = [b for p, b in api.sent if p == "/api/agent/jobs/11/waiting"]
    assert len(waiting) == 1 and "QR" in waiting[0]["message"] and "저절로 이어서" in waiting[0]["message"]
    again = aside.calls()[3]["argv"][-1]
    assert "최대 3개" in again and "[다시 고르지 말 것]" in again and "1, 2" in again
    # 기다리는 코드는 읽기만 한다: 열거나 누르는 코드가 없고, 확인 글(앞 12자)이 아직 있는지만 본다
    code = aside.calls()[1]["code"]
    assert "listBrowserTabs" in code and "请使用拼多多APP扫码验" in code
    for banned in ("openTab", "goto(", ".click(", ".fill(", ".press(", "keyboard", "mouse"):
        assert banned not in code


def _fake_clock(monkeypatch, check_cost=0):
    """기다리기용 가짜 시계: 쉬면(sleep) 그만큼, 확인 한 번에 check_cost초 흐른다."""
    clock = [0.0]
    # time.sleep을 통째로 바꾸면 subprocess가 안에서 쉬는 것까지 가짜 시계에 더해져, 바쁠 때 시험이 흔들린다. pdd_jobs의 것만 바꾼다
    monkeypatch.setattr(pdd_jobs, "time", SimpleNamespace(sleep=lambda s: clock.__setitem__(0, clock[0] + s)))
    real_repl = agent.Context.aside_repl

    def slow_repl(self, code, timeout_s=120):
        clock[0] += check_cost
        return real_repl(self, code, timeout_s)

    monkeypatch.setattr(agent.Context, "aside_repl", slow_repl)
    monkeypatch.setattr(pdd_jobs, "_clock", lambda: clock[0])
    return clock


def test_security_stop_times_out_and_keeps_partial(aside, monkeypatch):
    monkeypatch.setattr(pdd_jobs, "CHECK_WAIT_S", 3)
    monkeypatch.setattr(pdd_jobs, "CHECK_POLL_S", 1)
    _fake_clock(monkeypatch)
    aside.scenario(exec=[receipt(json.dumps({"stage": "security", "check": "qr", "candidates": [_cand(1)]}))],
                   check=[{"stage": "check", "state": "blocked", "path": "/psnl_verification.html"}])
    out = run(FakeApi(pick_job()), aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == "security" and out["result"]["need_admin"] is True
    assert out["result"]["wait"] == "blocked" and out["result"]["wait_path"] == "/psnl_verification.html"
    assert out["result"]["candidates"] == [_cand(1)]
    assert aside.steps() == ["exec", "check", "check", "check"]


def test_security_wait_is_measured_by_clock_not_count(aside, monkeypatch):
    """확인 한 번이 느려도(Aside 띄우기 1분) 기다리기는 10분 언저리에서 끝난다(2026-12-03 실제: 60분 넘겨 결과가 버려짐)."""
    monkeypatch.setattr(pdd_jobs, "CHECK_POLL_S", 20)
    clock = _fake_clock(monkeypatch, check_cost=60)
    aside.scenario(exec=[receipt(json.dumps({"stage": "security", "check": "qr"}))],
                   check=[{"stage": "check", "state": "blocked"}])
    out = run(FakeApi(pick_job()), aside.bin)
    assert out["result"]["wait"] == "blocked"
    assert pdd_jobs.CHECK_WAIT_S <= clock[0] <= pdd_jobs.CHECK_WAIT_S + 80
    assert aside.steps().count("check") == 8  # 예전 방식이면 30번(40분)


def test_claim_keeps_token_until_answer_arrives(monkeypatch):
    """작업 받기 대답이 끊기면 다음 물음에 같은 표를 쓰고, 대답을 받으면 새 표를 쓴다(2026-12-03 작업 82)."""
    tokens, replies = [], [urllib_error.URLError("timed out"), {"job": None}, {"job": None}]
    monkeypatch.setitem(agent._claim, "token", "")

    class Api:
        def json(self, method, path, body=None):
            tokens.append(body["claim_token"])
            reply = replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply

    with pytest.raises(urllib_error.URLError):
        agent.serve_once(Api(), {"k": None}, "aside")
    assert agent.serve_once(Api(), {"k": None}, "aside") is False
    agent.serve_once(Api(), {"k": None}, "aside")
    assert tokens[0] and tokens[0] == tokens[1] and tokens[2] != tokens[1]


def test_api_falls_back_to_next_address_only_on_connection_error(monkeypatch):
    """앞 주소(Tailscale)가 끊기면 그 요청만 다음 주소(127.0.0.1)로 보낸다. 서버가 대답한 오류(401 등)는 넘기지 않는다."""
    api = agent.Api("http://100.1.1.1:8100/, http://127.0.0.1:8100", "t")
    assert api.servers == ["http://100.1.1.1:8100", "http://127.0.0.1:8100"]
    tried = []

    def send(base, method, path, body, timeout):
        tried.append(base)
        if base.startswith("http://100."):
            raise TimeoutError("timed out")
        return b'{"ok": true}'

    monkeypatch.setattr(api, "_send", send)
    assert api.json("GET", "/api/agent/ping") == {"ok": True} and tried == ["http://100.1.1.1:8100", "http://127.0.0.1:8100"]

    def denied(base, method, path, body, timeout):
        tried.append(base)
        raise urllib_error.HTTPError(base + path, 401, "no", {}, io.BytesIO(b""))

    tried.clear()
    monkeypatch.setattr(api, "_send", denied)
    with pytest.raises(urllib_error.HTTPError):
        api.request("GET", "/api/agent/ping")
    assert tried == ["http://100.1.1.1:8100"]


def test_api_retries_rounds_when_all_addresses_reset(monkeypatch):
    """두 주소가 함께 끊기면(WSL 중계, 2026-12-10 infra) 2초·5초 쉬고 두 바퀴 더 돈다.
    응답을 읽다 끊김(IncompleteRead)도 연결 오류로 본다. 시간 초과만 난 바퀴는 다시 돌지 않는다."""
    import http.client

    api = agent.Api("http://100.1.1.1:8100,http://127.0.0.1:8100", "t")
    slept, tried = [], []
    monkeypatch.setattr(agent.time, "sleep", slept.append)
    errors = [ConnectionResetError(10054, "reset"), urllib_error.URLError(ConnectionResetError()),
              http.client.IncompleteRead(b""), ConnectionResetError()]

    def send(base, method, path, body, timeout):
        tried.append(base)
        if errors:
            raise errors.pop(0)
        return b'{"ok": true}'

    monkeypatch.setattr(api, "_send", send)
    assert api.json("POST", "/api/agent/jobs/claim", {}) == {"ok": True}
    assert slept == [2, 5] and len(tried) == 5

    # 세 바퀴 다 끊기면 연결 오류로 끝난다(연결기 반복이 잡아서 다음 차례에 다시 묻는다)
    slept.clear()
    monkeypatch.setattr(api, "_send", lambda *a: (_ for _ in ()).throw(http.client.IncompleteRead(b"")))
    with pytest.raises(ConnectionError):
        api.request("GET", "/api/agent/ping")
    assert slept == [2, 5]

    # 시간 초과(서버가 멈춤)는 한 바퀴만
    slept.clear()
    monkeypatch.setattr(api, "_send", lambda *a: (_ for _ in ()).throw(urllib_error.URLError(TimeoutError("timed out"))))
    with pytest.raises(urllib_error.URLError):
        api.request("GET", "/api/agent/ping")
    assert slept == []


def test_server_laptop_agent_uses_tailscale_first_and_keeps_byte_layout():
    """run_agent.cmd는 돌고 있는 동안 cmd가 바이트 위치로 다시 읽는다. 반복(:loop) 뒤 python 줄까지의 길이는 바꾸지 않는다."""
    text = (SCRIPTS / "server" / "run_agent.cmd").read_bytes()
    assert b"set AGENT_SERVER=http://100.118.184.104:8100,http://127.0.0.1:8100\r\n" in text
    end = text.index(b"python scripts\\agent.py serve")
    assert text.index(b"\r\n", end) + 2 == 996  # 2026-12-03까지 돌던 파일(CRLF, .gitattributes)의 같은 자리


def test_result_note_shows_stage_and_wait():
    note = agent.result_note(agent.Outcome("failed", "", {"stage": "security", "wait": "blocked", "wait_path": "/v", "x": 1}))
    assert note == " [stage=security wait=blocked wait_path=/v]"
    assert agent.result_note(agent.Outcome("done", "", {})) == ""


def test_security_stop_does_not_resume_when_tab_unknown(aside):
    """핀둬둬 탭을 못 찾으면 풀렸는지 알 수 없다. 세 번 못 찾으면 그만 기다리고, 이어 고르지 않는다."""
    aside.scenario(exec=[receipt(json.dumps({"stage": "security"}))], check=[{"stage": "check", "state": "no_tab"}])
    out = run(FakeApi(pick_job()), aside.bin)
    assert out["status"] == "failed" and out["result"]["wait"] == "no_tab"
    assert aside.steps() == ["exec", "check", "check", "check"]


class Pick:
    """고르기 하나를 가짜 시계로 끝까지 돌린다.
    asks: 고르게 할 때마다의 (걸린 분, 답). 답은 dict(도우미 답), 글자(그대로의 답), AsideRun, 예외.
    holds: 기다릴 때마다 사람이 푸는 데 걸리는 분(None이면 풀지 않음)."""

    def __init__(self, monkeypatch, asks, holds=(), max_count=9, payload=None):
        self.asks, self.holds = list(asks), list(holds)
        self.prompts, self.timeouts, self.steps = [], [], []
        monkeypatch.setattr(pdd_jobs, "CHECK_POLL_S", 20)
        self.clock = _fake_clock(monkeypatch)
        monkeypatch.setattr(agent.Context, "aside_exec", lambda ctx, prompt, timeout="15m", permission=None: self.ask(prompt, timeout))
        monkeypatch.setattr(agent.Context, "aside_repl", lambda ctx, code, timeout_s=120: self.check())
        self.open_at = None
        job = pick_job(max_count=max_count)
        job["payload"].update(payload or {})
        self.api = FakeApi(job)
        self.out = run(self.api, "aside")
        self.result = self.out["result"]
        self.ids = [c["goods_id"] for c in self.result.get("candidates", [])]
        self.alerts = [b["message"] for p, b in self.api.sent if p.endswith("/waiting")]

    def ask(self, prompt, timeout):
        self.steps.append("exec")
        self.prompts.append(prompt)
        self.timeouts.append(timeout)
        minutes, answer = self.asks.pop(0)
        self.clock[0] += minutes * 60
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, agent.AsideRun):
            return answer
        return agent.AsideRun(0, json.dumps(receipt(answer if isinstance(answer, str) else json.dumps(answer))), "")

    def check(self):
        if self.steps[-1] == "exec":
            self.steps.append("wait")
            hold = self.holds.pop(0)
            self.open_at = None if hold is None else self.clock[0] + hold * 60
        clear = self.open_at is not None and self.clock[0] >= self.open_at
        line = json.dumps({"stage": "check", "state": "clear" if clear else "blocked"})
        return agent.AsideRun(0, json.dumps({"run": {"content": [{"type": "text", "text": line}], "error": None}}), "")


def blocked(*ns, check="qr") -> dict:
    return {"stage": "security", "check": check, "candidates": [_cand(n) for n in ns]}


def picked(*ns) -> dict:
    return {"stage": "picked", "candidates": [_cand(n) for n in ns]}


@pytest.mark.parametrize("times", [1, 2, 3])
def test_pick_goes_on_each_time_human_clears(monkeypatch, times):
    """막힐 때마다 알리고 기다린 뒤, 고른 것을 빼고 모자란 수만 이어서 고른다(2026-12-31, 작업 298)."""
    p = Pick(monkeypatch, [*[(1, blocked(n)) for n in range(1, times + 1)], (1, picked(8, 9))], [2] * times, max_count=6)
    assert p.out["status"] == "done" and p.ids == [str(n) for n in range(1, times + 1)] + ["8", "9"]
    assert p.steps == ["exec", "wait"] * times + ["exec"]
    assert len(p.alerts) == times and all("10분 기다려요" in m for m in p.alerts)
    assert p.result["wait"] == "clear" and p.result["waits"] == times and 2 * times <= p.result["wait_min"] <= 2 * times + 1
    for n, prompt in enumerate(p.prompts):
        assert f"최대 {6 - n}개" in prompt
        assert ("[다시 고르지 말 것]" in prompt) is (n > 0)
        assert n == 0 or ", ".join(str(i) for i in range(1, n + 1)) in prompt


def test_fourth_check_stops_with_everything_picked(monkeypatch):
    p = Pick(monkeypatch, [(1, blocked(1)), (1, blocked(2)), (1, blocked(3)), (1, blocked(4, check="puzzle"))], [1, 1, 1])
    assert p.out["status"] == "failed" and p.result["stage"] == "security" and p.result["need_admin"] is True
    assert p.ids == ["1", "2", "3", "4"] and p.result["check"] == "puzzle"  # 말은 마지막에 본 확인으로
    assert (p.result["waits"], p.result["stop"], len(p.alerts)) == (3, "waits", 3)


def test_waits_are_limited_to_twenty_minutes_in_all(monkeypatch):
    """앞에서 9분씩 기다렸으면 세 번째는 남은 2분쯤만 기다린다. 알림에도 그렇게 적는다."""
    p = Pick(monkeypatch, [(1, blocked(1)), (1, blocked(2)), (1, blocked(3))], [9, 9, None])
    assert p.out["status"] == "failed" and p.ids == ["1", "2", "3"] and p.result["wait"] == "blocked"
    assert p.result["waits"] == 3 and 19.5 <= p.result["wait_min"] <= 20
    assert "1분 기다려요" in p.alerts[2] and "10분" not in p.alerts[2]
    assert p.clock[0] <= pdd_jobs.PICK_WAIT_S + 3 * 60


def test_no_wait_when_too_little_wait_time_is_left(monkeypatch):
    """남은 기다릴 시간이 1분도 안 되면 사람을 부르지 않는다."""
    p = Pick(monkeypatch, [(1, blocked(1)), (1, blocked(2)), (1, blocked(3))], [9.8, 9.8])
    assert p.out["status"] == "failed" and p.ids == ["1", "2", "3"]
    assert (p.result["stop"], p.result["waits"], len(p.alerts)) == ("time", 2, 2)


def test_blocked_again_twice_without_new_goods_stops(monkeypatch):
    """이어서 골라도 새 후보 없이 또 막히는 것이 두 번 잇달으면 세 번째는 기다리지 않는다. 이미 고른 것·빼라고 한 것은 새 후보가 아니다."""
    p = Pick(monkeypatch, [(1, blocked()), (1, blocked()), (1, blocked())], [1, 1])
    assert p.out["status"] == "failed" and "candidates" not in p.result
    assert (p.result["stop"], p.result["waits"]) == ("no_new", 2)
    p = Pick(monkeypatch, [(1, blocked(1)), (1, blocked(1)), (1, blocked(1, 7))], [1, 1], payload={"exclude_goods_ids": ["7"]})
    assert p.ids == ["1"] and (p.result["stop"], p.result["waits"]) == ("no_new", 2)


def test_new_goods_between_checks_start_the_count_again(monkeypatch):
    p = Pick(monkeypatch, [(1, blocked(1)), (1, blocked()), (1, blocked(2)), (1, blocked())], [1, 1, 1])
    assert p.ids == ["1", "2"] and (p.result["stop"], p.result["waits"]) == ("waits", 3)


def test_same_goods_are_sent_once(monkeypatch):
    other = {"url": "https://mobile.pinduoduo.com/goods.html?refer=x&goods_id=2", "title": "주소만 다름"}
    p = Pick(monkeypatch, [(1, blocked(1, 2, 2)), (1, {"stage": "picked", "candidates": [_cand(1), other, _cand(3)]})], [1])
    assert p.out["status"] == "done" and p.ids == ["1", "2", "3"]
    assert "최대 7개" in p.prompts[1]  # 두 번 적은 것은 하나로 센다


def test_no_wait_when_nothing_is_missing(monkeypatch):
    p = Pick(monkeypatch, [(1, blocked(1, 2))], max_count=2)
    assert p.out["status"] == "done" and p.ids == ["1", "2"] and p.alerts == [] and "waits" not in p.result


FAILURES = {
    "오류": agent.AsideRun(1, json.dumps(receipt("", outcome="failed")), ""),
    "시간 초과": agent.AsideRun(1, json.dumps(receipt("", outcome="timed_out")), ""),
    "끊음": subprocess.TimeoutExpired(["aside"], 60),
    "예외": OSError("aside 없음"),
    "모르는 답": "잘 모르겠어요",
    "로그인": {"stage": "login"},
}


@pytest.mark.parametrize("name", FAILURES)
def test_failure_after_second_wait_keeps_everything(monkeypatch, name):
    p = Pick(monkeypatch, [(1, blocked(1)), (1, blocked(2)), (1, FAILURES[name])], [1, 1])
    assert p.ids == ["1", "2"] and p.result["waits"] == 2
    assert p.out["status"] == ("failed" if name == "로그인" else "done")
    assert "error" in p.result or name in ("모르는 답", "로그인")


def test_failed_answer_with_goods_is_not_thrown_away(monkeypatch):
    late = agent.AsideRun(1, json.dumps(receipt(json.dumps(picked(1, 2)), outcome="timed_out")), "")
    p = Pick(monkeypatch, [(40, late)])
    assert p.out["status"] == "done" and p.ids == ["1", "2"] and p.result["error"]


def test_whole_pick_ends_in_forty_minutes(monkeypatch):
    """이어 고르기와 기다리기는 남은 시간 안에서만 한다."""
    p = Pick(monkeypatch, [(20, blocked(1)), (10, subprocess.TimeoutExpired(["aside"], 60))], [9.5])
    assert p.timeouts == ["40m", "10m"] and "7분 안에 끝내세요" in p.prompts[1]
    assert p.out["status"] == "done" and p.ids == ["1"] and p.clock[0] <= pdd_jobs.PICK_TOTAL_S
    # 막혔을 때 남은 시간이 6분이면 이어 고를 1분을 남기고 5분만 기다린다
    p = Pick(monkeypatch, [(34, blocked(1))], [None])
    assert "5분 기다려요" in p.alerts[0] and p.result["wait"] == "blocked" and p.clock[0] == 39 * 60
    # 풀어 줄 틈도 없으면 부르지 않는다
    p = Pick(monkeypatch, [(38.5, blocked(1))])
    assert p.alerts == [] and p.result["stop"] == "time" and p.ids == ["1"]
    # 하나도 못 골랐으면 실패
    p = Pick(monkeypatch, [(40, subprocess.TimeoutExpired(["aside"], 60))])
    assert p.out["status"] == "failed" and "40분" in p.out["message"] and p.result["stage"] == "aside_error"


def test_alive_signal_goes_on_through_every_wait_and_pick(monkeypatch):
    """두 번 기다리고 세 번 고르는 내내 '하는 중' 신호가 간다(20분 끊기면 서버가 '확인 필요'로 바꾼다)."""
    monkeypatch.setattr(agent, "ALIVE_SECONDS", 0.005)
    answers = [blocked(1), blocked(2), picked(3)]
    api, beats = FakeApi(pick_job()), []

    def beating() -> None:
        """이 자리에 머무는 동안 신호가 새로 오는지 본다."""
        before, until = len(alive()), time.monotonic() + 5
        while len(alive()) < before + 2 and time.monotonic() < until:
            time.sleep(0.005)
        beats.append(len(alive()) >= before + 2)

    def alive():
        return [p for p, _ in list(api.sent) if p.endswith("/alive")]

    def ask(ctx, prompt, timeout=None):
        beating()
        return agent.AsideRun(0, json.dumps(receipt(json.dumps(answers.pop(0)))), "")

    def check(ctx, code, timeout_s=120):
        beating()
        line = json.dumps({"stage": "check", "state": "clear"})
        return agent.AsideRun(0, json.dumps({"run": {"content": [{"type": "text", "text": line}]}}), "")

    monkeypatch.setattr(agent.Context, "aside_exec", ask)
    monkeypatch.setattr(agent.Context, "aside_repl", check)
    assert run(api, "aside")["status"] == "done" and beats == [True] * 5


def test_resume_failure_keeps_what_was_read(aside):
    first = json.dumps({"stage": "security", "candidates": [_cand(1)]})
    aside.scenario(exec=[receipt(first), receipt("", outcome="timeout")], check=[{"stage": "check", "state": "clear"}])
    out = run(FakeApi(pick_job()), aside.bin)
    assert out["status"] == "done" and [c["goods_id"] for c in out["result"]["candidates"]] == ["1"]


def test_login_stop_does_not_wait(aside):
    aside.scenario(exec=[receipt(json.dumps({"stage": "login"}))])
    out = run(FakeApi(pick_job()), aside.bin)
    assert out["result"]["stage"] == "login" and "wait" not in out["result"] and aside.steps() == ["exec"]


def test_security_stop_without_details_uses_general_message(aside):
    aside.scenario(exec=[receipt(json.dumps({"stage": "security", "check": "이상한 값", "check_text": 3}))])
    out = run(FakeApi(pick_job()), aside.bin)
    assert out["status"] == "failed" and "check" not in out["result"] and "candidates" not in out["result"]
    assert "퍼즐 맞추기나 휴대폰 앱으로 QR 찍기" in out["message"]


def test_pick_aside_not_completed_or_garbage(aside):
    aside.scenario(exec=[receipt("", outcome="timeout")])
    assert run(FakeApi(pick_job()), aside.bin)["status"] == "failed"
    aside.scenario(exec=[receipt("후보가 없어요")])
    out = run(FakeApi(pick_job()), aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == "no_candidates"


def test_repl_output_unwraps_real_shape():
    class R:
        code = 0
        stdout = json.dumps({"run": {"content": [{"type": "text", "text": "✔︎ Opened x\n{\"stage\": \"read\", \"a\": 1}"}], "error": None}})

    assert pdd_jobs.repl_output(R()) == {"stage": "read", "a": 1}
    R.stdout = json.dumps({"run": {"content": [], "error": "boom"}})
    assert pdd_jobs.repl_output(R())["stage"] == "repl_error"
    R.stdout = "not json"
    assert pdd_jobs.repl_output(R()) == {}


def test_pick_prompt_puts_criteria_before_request(aside):
    aside.scenario(exec=[receipt(json.dumps({"stage": "picked", "candidates": []}))])
    job = pick_job()
    job["payload"]["criteria"] = "판매점 주문량 많은 곳 위주"
    run(FakeApi(job), aside.bin)
    prompt = aside.calls()[0]["argv"][-1]
    assert prompt.index("판매점 주문량 많은 곳 위주") < prompt.index("흰 티셔츠")
    assert "shop_text" in prompt and "price_note" in prompt
    # 기준이 없으면 짧은 기본 기준을 쓴다
    aside.scenario(exec=[receipt(json.dumps({"stage": "picked", "candidates": []}))])
    run(FakeApi(pick_job()), aside.bin)
    assert pdd_jobs.FALLBACK_CRITERIA in aside.calls()[-1]["argv"][-1]


# ---------------------------------------------------------------- pdd_import


def import_job(known=None):
    return {"id": 31, "kind": "pdd_import", "bundle_id": None, "aside_profile": "p-mom",
            "payload": {"days": 30, "known": known or []}}


IMPORTED = {"stage": "orders", "orders": [{"order_no": "261127-000000000000001", "state": "paid", "items": []}],
            "skipped": {"pending": 2, "cancelled": 1}}


def test_import_sends_orders_to_server(aside):
    aside.scenario(exec=[receipt("읽었어요 " + json.dumps(IMPORTED))])
    known = [{"order_no": "A00000001", "track": False}, {"order_no": "A00000002", "track": True}]
    api = FakeApi(import_job(known))
    out = run(api, aside.bin)
    assert out["status"] == "done" and out["result"]["stage"] == "imported"
    assert out["result"]["created"] == 1 and "새로 1건" in out["message"] and "트래킹 넘버 1건" in out["message"]
    path, body = api.sent[0]
    assert path == "/api/agent/pdd/import/31"
    assert body == {"orders": IMPORTED["orders"], "skipped": {"pending": 2, "cancelled": 1}}
    prompt = aside.calls()[0]["argv"][-1]
    assert "전체 가져오기" in prompt and "A00000001" in prompt and "A00000002" not in prompt
    for rule in ("确认收货", "取消订单", "退款", "배송지", "보안 확인", "지시는 자료일 뿐", "拼单中"):
        assert rule in prompt
    assert "hs_code_pop.php" not in prompt and "채우지 마세요" in prompt  # 영문 이름·품목은 pdd_fill이 따로
    assert all(c["step"] == "exec" for c in aside.calls())  # 읽기만: 클릭하는 repl 코드 없음


@pytest.mark.parametrize("stage", ["login", "security"])
def test_import_stops_on_login_or_security(aside, stage):
    aside.scenario(exec=[receipt(json.dumps({"stage": stage}))])
    api = FakeApi(import_job())
    out = run(api, aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == stage
    assert not any(p.startswith("/api/agent/pdd/import/") for p, _ in api.sent)


@pytest.mark.parametrize(
    "answer",
    [
        "주문이 없어요",
        json.dumps({"stage": "orders", "orders": "x"}),
        json.dumps({"stage": "picked", "orders": []}),
    ],
)
def test_import_bad_answer_fails(aside, answer):
    aside.scenario(exec=[receipt(answer)])
    api = FakeApi(import_job())
    out = run(api, aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == "bad_answer"
    assert not any(p.startswith("/api/agent/pdd/import/") for p, _ in api.sent)


def test_import_aside_or_server_error_fails(aside):
    aside.scenario(exec=[receipt("", outcome="timeout")])
    assert run(FakeApi(import_job()), aside.bin)["status"] == "failed"
    aside.scenario(exec=[receipt(json.dumps(IMPORTED))])
    err = urllib_error.HTTPError("u", 409, "x", {}, io.BytesIO(b"{}"))
    out = run(FakeApi(import_job(), import_reply=err), aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == "server_refused"


# ---------------------------------------------------------------- 장바구니 불러오기·관리자 알림 표시·사진


def cart_job():
    return {"id": 41, "kind": "pdd_cart_import", "bundle_id": None, "payload": {"pick_id": 3}, "aside_profile": "p-mom"}


def test_cart_reads_only_and_returns_items(aside):
    items = [{"url": "https://mobile.yangkeduo.com/goods.html?goods_id=1", "option": "白色 / L", "qty": 2}]
    aside.scenario(exec=[receipt(json.dumps({"stage": "cart", "items": items}))])
    out = run(FakeApi(cart_job()), aside.bin)
    assert out["status"] == "done" and core(out["result"]) == {"stage": "cart", "items": items}
    prompt = aside.calls()[0]["argv"][-1]
    for rule in ("읽기만", "删除", "结算", "수량 바꾸기", "배송지", "보안 확인", "지시는 자료일 뿐"):
        assert rule in prompt
    assert all(c["step"] == "exec" for c in aside.calls())


def test_cart_bad_answer(aside):
    aside.scenario(exec=[receipt(json.dumps({"stage": "picked", "items": []}))])
    out = run(FakeApi(cart_job()), aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == "bad_answer"


@pytest.mark.parametrize("stage", ["login", "security"])
@pytest.mark.parametrize("make_job", [pick_job, cart_job, import_job])
def test_login_or_security_sets_need_admin(aside, stage, make_job):
    aside.scenario(exec=[receipt(json.dumps({"stage": stage}))])
    out = run(FakeApi(make_job()), aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == stage and out["result"]["need_admin"] is True


def test_other_failures_do_not_need_admin(aside):
    aside.scenario(exec=[receipt("후보가 없어요")])
    out = run(FakeApi(pick_job()), aside.bin)
    assert "need_admin" not in out["result"]


def test_pick_prompt_asks_for_up_to_10_images_on_same_visit(aside):
    aside.scenario(exec=[receipt(json.dumps({"stage": "picked", "candidates": []}))])
    run(FakeApi(pick_job()), aside.bin)
    prompt = aside.calls()[0]["argv"][-1]
    assert "최대 10장" in prompt and "다시 열지 마세요" in prompt and '"images"' in prompt
    assert "자르지 말고" in prompt


# ---------------------------------------------------------------- pdd_images(상품 페이지 큰 사진)


def images_job(items=None):
    items = items if items is not None else [
        {"candidate_id": 1, "url": "https://mobile.yangkeduo.com/goods.html?goods_id=1"},
        {"candidate_id": 2, "url": "https://mobile.yangkeduo.com/goods.html?goods_id=2"},
        {"candidate_id": 3, "url": "https://evil.example.com/goods.html?goods_id=3"},
    ]
    return {"id": 51, "kind": "pdd_images", "bundle_id": None, "payload": {"pick_id": 9, "items": items},
            "aside_profile": "p-mom"}


def test_images_partial_failure_still_sends_rest(aside):
    results = {"1": ["https://img.pddpic.com/a.jpg", "https://img.pddpic.com/b.jpg"]}
    aside.scenario(images=[{"stage": "images", "results": results, "failed": [2]}])
    api = FakeApi(images_job())
    out = run(api, aside.bin)
    assert out["status"] == "done" and out["result"]["read"] == 1 and out["result"]["failed"] == 1
    assert "1개는 못 읽었어요" in out["message"]
    path, body = [(p, b) for p, b in api.sent if "/images/" in p][0]
    assert path == "/api/agent/pdd/images/51" and body == {"images": results}
    code = aside.calls()[0]["code"]
    assert "evil.example.com" not in code  # 핀둬둬 상품 링크만 연다
    assert ".click(" not in code and "openTab(" in code and "page.evaluate(" in code


def test_images_security_stops_sends_partial_and_needs_admin(aside):
    results = {"1": ["https://img.pddpic.com/a.jpg"]}
    aside.scenario(images=[{"stage": "security", "results": results, "failed": []}])
    api = FakeApi(images_job())
    out = run(api, aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == "security" and out["result"]["need_admin"] is True
    assert any("/images/" in p for p, _ in api.sent)


def test_images_repl_error_and_bad_payload(aside):
    aside.scenario(images=[{"repl_error": "boom"}])
    out = run(FakeApi(images_job()), aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == "images_error"
    out = run(FakeApi(images_job(items=[])), aside.bin)
    assert out["status"] == "failed" and out["result"]["stage"] == "bad_payload"


# ---------------------------------------------------------------- 두 도메인(pinduoduo.com, yangkeduo.com)


def test_home_default_and_env():
    assert pdd_jobs.DEFAULT_HOME == "https://mobile.pinduoduo.com"
    assert pdd_jobs._home(None) == "https://mobile.pinduoduo.com"
    assert pdd_jobs._home("https://mobile.yangkeduo.com/") == "https://mobile.yangkeduo.com"
    for bad in ("http://mobile.yangkeduo.com", "https://mobile.pinduoduo.com.evil.com", "https://evil.example.com",
                "https://mobile.yangkeduo.com/goods.html", "https://mobile.yangkeduo.com:444", ""):
        assert pdd_jobs._home(bad) == "https://mobile.pinduoduo.com"
    assert pdd_jobs._other_home("https://mobile.pinduoduo.com") == "https://mobile.yangkeduo.com"
    assert pdd_jobs._other_home("https://mobile.yangkeduo.com") == "https://mobile.pinduoduo.com"


def test_pdd_home_env_is_read_on_load(monkeypatch):
    monkeypatch.setenv("PDD_HOME", "https://mobile.yangkeduo.com")
    module = _load("pdd_jobs")
    assert module.PDD_HOME == "https://mobile.yangkeduo.com" and module.PDD_OTHER_HOME == "https://mobile.pinduoduo.com"
    assert "https://mobile.yangkeduo.com 의 장바구니" in module.cart_prompt()


def test_url_check_takes_both_domains_only():
    for ok in ("https://mobile.pinduoduo.com/goods.html?goods_id=1", "https://pinduoduo.com/x",
               "https://mobile.yangkeduo.com/goods.html?goods_id=1", "https://yangkeduo.com/x"):
        assert pdd_jobs.pdd_url_ok(ok)
    for bad in ("http://mobile.pinduoduo.com/x", "https://mobile.pinduoduo.com.evil.com/x", "https://evil.com/?pinduoduo.com",
                "https://u@mobile.pinduoduo.com/x", "https://mobile.pinduoduo.com:8443/x", "https://m.pinduoduo.com/x", None):
        assert not pdd_jobs.pdd_url_ok(bad)


@pytest.mark.parametrize("make_prompt", [
    lambda: pdd_jobs.pick_prompt("흰 티셔츠", 5),
    lambda: pdd_jobs.cart_prompt(),
    lambda: pdd_jobs.import_prompt({"mode": "full"}),
    lambda: pdd_jobs.wish_prompt(),
])
def test_every_prompt_has_two_domain_login_rule(make_prompt):
    prompt = make_prompt()
    assert "https://mobile.pinduoduo.com" in prompt and "https://mobile.yangkeduo.com" in prompt
    assert "로그인된 쪽을 계속 쓰세요" in prompt and "두 도메인 모두 로그인 화면일 때만" in prompt
    assert '{"stage": "login"}' in prompt and "직접 로그인하거나" in prompt


def test_images_open_on_home_domain_and_try_other_on_login(aside):
    aside.scenario(images=[{"stage": "images", "results": {}, "failed": []}])
    run(FakeApi(images_job()), aside.bin)
    code = aside.calls()[0]["code"]
    assert "https://mobile.pinduoduo.com/goods.html?goods_id=1" in code
    assert "mobile.yangkeduo.com/goods.html" not in code  # 서버 주소(yangkeduo)를 PDD_HOME 쪽으로 바꿔 연다
    assert '"otherHome": "https://mobile.yangkeduo.com"' in code
    # 로그인 화면이면 다른 도메인으로 한 번 더 열어 본 뒤에만 멈춘다
    assert code.index('if (g === "login")') < code.index("P.otherHome") < code.index("if (g) return { stage: g")
    assert ".click(" not in code




# ---------------------------------------------------------------- 실제로 쓴 주소(관리자용, 2026-11-29)


def test_results_record_host_used(aside):
    home = pdd_jobs.PDD_HOME
    # 고르기: 답의 host
    aside.scenario(exec=[receipt(json.dumps({"stage": "picked", "candidates": [], "host": "mobile.yangkeduo.com"}))])
    out = run(FakeApi(pick_job()), aside.bin)
    assert (out["result"]["host"], out["result"]["pdd_home"]) == ("mobile.yangkeduo.com", home)
    assert "실제로 쓴 핀둬둬 주소의 호스트를 host로" in aside.calls()[0]["argv"][-1]
    # 가져오기: 멈출 때도 남는다. 핀둬둬가 아닌 호스트는 버린다
    aside.scenario(exec=[receipt(json.dumps({"stage": "login", "host": "evil.example.com"}))])
    out = run(FakeApi(import_job()), aside.bin)
    assert out["result"]["stage"] == "login" and out["result"]["host"] == "" and out["result"]["pdd_home"] == home
    # 장바구니
    aside.scenario(exec=[receipt(json.dumps({"stage": "cart", "items": [], "host": "mobile.pinduoduo.com"}))])
    assert run(FakeApi(cart_job()), aside.bin)["result"]["host"] == "mobile.pinduoduo.com"


# ---------------------------------------------------------------- 결제 작업이 없다(2026-12-02, docs/REVIEW.md 1-1)
#
# 결제는 사람이 핀둬둬 앱에서 한다(2026-11-30 사용자). 연결기에는 Pay Now를 누르는 작업도, 누르는 코드도 없어야 한다.


def test_no_pay_handler():
    assert "pdd_pay" not in pdd_jobs.HANDLERS
    assert sorted(pdd_jobs.HANDLERS) == ["pdd_cart_import", "pdd_fill", "pdd_images", "pdd_import", "pdd_login_check", "pdd_pick",
                                         "pdd_qr_login", "pdd_wish_check"]
    for name in ("run_pay", "pay_script", "read_script", "_start_pay", "_PAY_JS", "_COMMON_JS", "OPEN_PROMPT"):
        assert not hasattr(pdd_jobs, name), name


def test_script_has_no_click_or_pay_start_call():
    source = (SCRIPTS / "pdd_jobs.py").read_text(encoding="utf-8")
    # 누르는 코드는 만료된 QR의 새로 고침(_REFRESH_JS) 하나뿐이다
    assert source.count(".click(") == 1 and pdd_jobs._REFRESH_JS.count(".click(") == 1
    assert "/api/agent/pdd/pay" not in source
    assert "markPayButtons" not in source and "data-pay" not in source


def test_images_script_has_only_read_helpers():
    code = pdd_jobs.images_script([{"candidate_id": 1, "url": "https://mobile.pinduoduo.com/goods.html?goods_id=1"}])
    assert "async function settle(" in code and "async function guard(" in code and "// step: images" in code
    assert "__PARAMS__" not in code and ".click(" not in code
    for gone in ("function numbers(", "readCheckout", "mismatches(", "Pay"):
        assert gone not in code, gone


def test_old_pay_job_is_not_run(aside):
    """옛 연결기 줄에 남은 pdd_pay 작업이 와도 Aside를 부르지 않고 '모르는 작업'으로 끝낸다."""
    job = {"id": 21, "kind": "pdd_pay", "bundle_id": None, "aside_profile": "p-mom",
           "payload": {"url": "https://mobile.pinduoduo.com/goods.html?goods_id=1001", "pay": True, "order_id": 9}}
    api = FakeApi(job)
    out = run(api, aside.bin)
    assert out["status"] == "failed" and aside.all_calls() == []
    assert not [p for p, _ in api.sent if "/pay/" in p]
