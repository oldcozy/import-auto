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


def test_handler_error_becomes_needs_check(fake_aside):
    def boom(j, ctx):
        raise RuntimeError("x")

    api = FakeApi([job()])
    agent.serve_once(api, {"k": boom}, fake_aside)
    assert api.sent[0][1]["status"] == "needs_check"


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
