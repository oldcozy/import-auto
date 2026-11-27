"""연결기 작업 scripts/pdd_jobs.py 테스트. 실제 Aside·핀둬둬 대신 가짜 aside 실행 파일을 쓴다.

가짜 aside
- exec: 시나리오의 "exec" 응답(aside exec --json 영수증 모양)을 차례로 돌려준다.
- repl: stdin 코드의 '// step: 이름' 표시를 보고 시나리오의 그 단계 응답을
  실제 모양({"run": {"content": [{"type": "text", "text": "...\\n{우리 JSON}"}], "error": null}})으로 감싸 돌려준다.
모든 호출은 로그 파일에 남겨 어떤 단계가 불렸는지(특히 Pay Now 단계) 확인한다.
"""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


agent = _load("agent")
pdd_jobs = _load("pdd_jobs")

FAKE_ASIDE = r"""
import json, os, re, sys
args = sys.argv[1:]
cmd = args[0]
code = sys.stdin.read() if cmd == "repl" else ""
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
    print(json.dumps(reply, ensure_ascii=False))
elif isinstance(reply, dict) and "repl_error" in reply:
    print(json.dumps({"run": {"content": [], "error": reply["repl_error"]}}))
else:
    text = "✔︎ Opened page\nsome log\n" + json.dumps(reply, ensure_ascii=False)
    print(json.dumps({"run": {"content": [{"type": "text", "text": text}], "error": None}}, ensure_ascii=False))
"""


class FakeApi:
    """연결기 API 가짜. 결제 시작 허락(start)과 결과 보내기를 기록한다."""

    def __init__(self, job, start_reply=None):
        self.jobs = [job]
        self.sent = []
        self.start_reply = start_reply if start_reply is not None else {"ok": True}

    def json(self, method, path, body=None):
        if path == "/api/agent/jobs/claim":
            return {"job": self.jobs.pop(0) if self.jobs else None}
        self.sent.append((path, body))
        if path.startswith("/api/agent/pdd/pay/"):
            if isinstance(self.start_reply, Exception):
                raise self.start_reply
            return self.start_reply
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

        def calls(self):
            if not log.exists():
                return []
            return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

        def steps(self):
            return [c["step"] for c in self.calls()]

    return Aside()


def receipt(answer: str, outcome: str = "completed") -> dict:
    return {"session": {"id": "s-1"}, "outcome": outcome, "answer": answer, "error": None}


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
    assert out["result"] == {"stage": "picked", "candidates": cands}
    call = aside.calls()[0]
    assert call["argv"][:3] == ["exec", "--profile", "p-mom"]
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
