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
