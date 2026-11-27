"""연결기 작업 scripts/asap_jobs.py 테스트. 실제 Aside·에이셉 대신 가짜 aside 실행 파일을 쓴다.

가짜 aside는 stdin으로 받은 코드의 '// step: history|fill|submit' 표시를 보고, 시나리오 파일의 응답을 차례로 돌려준다.
"""

import hashlib
import importlib.util
import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


agent = _load("agent")
asap_jobs = _load("asap_jobs")

FILE_BYTES = b"approved-xls-bytes"
TRACKING = ["SF0000000000001", "JT0000000000002"]

FAKE_ASIDE = r"""
import json, os, re, sys
code = sys.stdin.read()
step = re.search(r"// step: (\w+)", code).group(1)
log_path = os.environ["FAKE_ASIDE_LOG"]
with open(log_path, "a", encoding="utf-8") as f:
    f.write(json.dumps({"step": step, "argv": sys.argv[1:], "code": code}) + "\n")
scenario = json.load(open(os.environ["FAKE_ASIDE_SCENARIO"], encoding="utf-8"))
count_path = log_path + "." + step
n = int(open(count_path).read()) if os.path.exists(count_path) else 0
open(count_path, "w").write(str(n + 1))
replies = scenario.get(step, [])
reply = replies[min(n, len(replies) - 1)] if replies else {}
if reply.get("exit"):
    sys.exit(reply["exit"])
print("some log line")
print(json.dumps(reply))
"""

FILLED_OK = {
    "stage": "filled",
    "state": {"agree": True, "weihai": True, "japan": False, "korea": True, "deposit": False, "file_name": "asap_261127-1.xls"},
}
NOT_FOUND = {"stage": "searched", "found": [], "request_nos": []}
ALL_FOUND = {"stage": "searched", "found": TRACKING, "request_nos": ["GR0000000001"]}


class FakeApi:
    def __init__(self, job, download_error: int | None = None, content: bytes = FILE_BYTES):
        self.jobs = [job]
        self.sent = []
        self.downloads = []
        self.download_error = download_error
        self.content = content

    def json(self, method, path, body=None):
        if path == "/api/agent/jobs/claim":
            return {"job": self.jobs.pop(0) if self.jobs else None}
        self.sent.append((path, body))
        return {"accepted": True}

    def request(self, method, path, body=None, timeout=30):
        self.downloads.append(path)
        if self.download_error:
            raise urllib.error.HTTPError(path, self.download_error, "conflict", {}, io.BytesIO(b"{}"))
        return self.content


def make_job(submit=False, **payload):
    base = {
        "bundle_id": 3,
        "bundle_no": "261127-1",
        "sha256": hashlib.sha256(FILE_BYTES).hexdigest(),
        "tracking_nos": TRACKING,
        "item_count": 3,
        "submit": submit,
    }
    base.update(payload)
    return {"id": 9, "kind": "asap_upload", "bundle_id": 3, "payload": base, "aside_profile": "profile-1"}


@pytest.fixture
def fake(tmp_path, monkeypatch):
    script = tmp_path / "fake_aside.py"
    script.write_text(FAKE_ASIDE, encoding="utf-8")
    log = tmp_path / "calls.log"
    scenario = tmp_path / "scenario.json"
    monkeypatch.setenv("FAKE_ASIDE_LOG", str(log))
    monkeypatch.setenv("FAKE_ASIDE_SCENARIO", str(scenario))

    class Fake:
        bin = f"{sys.executable} {script}"

        def run(self, scenario_data: dict, job=None, **api_kw):
            scenario.write_text(json.dumps(scenario_data), encoding="utf-8")
            api = FakeApi(job or make_job(), **api_kw)
            assert agent.serve_once(api, asap_jobs.HANDLERS, self.bin) is True
            path, body = api.sent[-1]
            assert path == "/api/agent/jobs/9/result"
            self.api = api
            return body

        def calls(self) -> list[dict]:
            if not log.exists():
                return []
            return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

        def steps(self) -> list[str]:
            return [c["step"] for c in self.calls()]

    return Fake()


def test_stops_before_submit_by_default(fake):
    body = fake.run({"history": [NOT_FOUND], "fill": [FILLED_OK]})
    assert body["status"] == "done"
    assert body["result"]["stage"] == "ready"
    assert "[신청하기]" in body["message"]
    assert fake.steps() == ["history", "fill"]  # [신청하기]는 누르지 않는다
    assert fake.api.downloads == ["/api/agent/asap/bundles/3/excel?job=9"]
    calls = fake.calls()
    assert all(c["argv"][:3] == ["repl", "--profile", "profile-1"] for c in calls)
    # 트래킹 번호로 신청 내역을 찾고, 받은 파일을 넣는다
    assert all(t in calls[0]["code"] for t in TRACKING)
    assert "asap_261127-1.xls" in calls[1]["code"]
    assert "checkboxDP_gume1" in calls[1]["code"]


def test_submits_when_allowed_and_verifies(fake):
    body = fake.run(
        {
            "history": [NOT_FOUND, ALL_FOUND],
            "fill": [FILLED_OK],
            "submit": [{"stage": "clicked", "clicked": True, "request_nos": ["GR0000000001"]}],
        },
        job=make_job(submit=True),
    )
    assert body["status"] == "done"
    assert body["result"]["stage"] == "submitted"
    assert body["result"]["request_no"] == "GR0000000001"
    assert fake.steps() == ["history", "fill", "submit", "history"]


def test_submit_without_confirmation_is_needs_check(fake):
    body = fake.run(
        {"history": [NOT_FOUND, NOT_FOUND], "fill": [FILLED_OK], "submit": [{"stage": "clicked", "clicked": True}]},
        job=make_job(submit=True),
    )
    assert body["status"] == "needs_check"


def test_submit_crash_is_needs_check(fake):
    body = fake.run(
        {"history": [NOT_FOUND], "fill": [FILLED_OK], "submit": [{"exit": 1}]},
        job=make_job(submit=True),
    )
    assert body["status"] == "needs_check"
    assert fake.steps() == ["history", "fill", "submit"]  # 다시 누르지 않는다


def test_submit_precheck_fails_is_failed(fake):
    body = fake.run(
        {"history": [NOT_FOUND], "fill": [FILLED_OK], "submit": [{"stage": "not_ready", "reason": "deposit"}]},
        job=make_job(submit=True),
    )
    assert body["status"] == "failed"
    assert "신청하지 않았어요" in body["message"]


def test_already_applied(fake):
    body = fake.run({"history": [{"stage": "searched", "found": [TRACKING[1]], "request_nos": []}]}, job=make_job(submit=True))
    assert body["status"] == "failed"
    assert body["result"]["stage"] == "already_applied"
    assert fake.steps() == ["history"]  # 엑셀등록 화면을 열지 않는다


def test_deposit_not_off(fake):
    body = fake.run(
        {"history": [NOT_FOUND], "fill": [{"stage": "deposit_not_off", "dialogs": ["자동결제를 해제할까요?"]}]},
        job=make_job(submit=True),
    )
    assert body["status"] == "failed"
    assert body["result"]["stage"] == "deposit_not_off"
    assert "예치금 자동결제" in body["message"]
    assert "submit" not in fake.steps()


def test_deposit_still_on_after_fill_stops(fake):
    still_on = json.loads(json.dumps(FILLED_OK))
    still_on["state"]["deposit"] = True
    body = fake.run({"history": [NOT_FOUND], "fill": [still_on]}, job=make_job(submit=True))
    assert body["status"] == "failed"
    assert "deposit" in body["message"]
    assert "submit" not in fake.steps()


def test_file_not_set_stops(fake):
    no_file = json.loads(json.dumps(FILLED_OK))
    no_file["state"]["file_name"] = ""
    body = fake.run({"history": [NOT_FOUND], "fill": [no_file]}, job=make_job(submit=True))
    assert body["status"] == "failed"
    assert "submit" not in fake.steps()


def test_fields_mismatch(fake):
    body = fake.run(
        {"history": [NOT_FOUND], "fill": [{"stage": "fields_mismatch", "mismatch": ["deposit:missing"]}]},
        job=make_job(submit=True),
    )
    assert body["status"] == "failed"
    assert body["result"] == {"stage": "fields_mismatch", "mismatch": ["deposit:missing"]}
    assert "submit" not in fake.steps()


@pytest.mark.parametrize("stage, step", [("login", "history"), ("security", "history"), ("login", "fill")])
def test_login_or_security_stops(fake, stage, step):
    scenario = {"history": [NOT_FOUND], "fill": [FILLED_OK]}
    scenario[step] = [{"stage": stage}]
    body = fake.run(scenario, job=make_job(submit=True))
    assert body["status"] == "failed"
    assert body["result"]["stage"] == stage
    assert "submit" not in fake.steps()


def test_search_field_missing_stops(fake):
    body = fake.run({"history": [{"stage": "search_field_missing"}]})
    assert body["status"] == "failed"
    assert "검색 칸" in body["message"]
    assert fake.steps() == ["history"]


def test_unreadable_history_stops(fake):
    body = fake.run({"history": [{"exit": 1}]})
    assert body["status"] == "failed"
    assert fake.steps() == ["history"]


def test_changed_excel_conflict(fake):
    body = fake.run({}, download_error=409)
    assert body["status"] == "failed"
    assert body["result"]["stage"] == "changed"
    assert fake.steps() == []  # Aside를 부르지 않는다


def test_fingerprint_mismatch(fake):
    body = fake.run({}, content=b"other-bytes")
    assert body["status"] == "failed"
    assert fake.steps() == []


def test_bad_payload(fake):
    body = fake.run({}, job=make_job(tracking_nos=[]))
    assert body["status"] == "failed"
    assert fake.steps() == []


def test_parse_nested_output():
    run = agent.AsideRun(0, json.dumps({"ok": True, "output": 'x\n{"stage": "filled"}'}), "")
    assert asap_jobs.parse(run) == {"stage": "filled"}
    assert asap_jobs.parse(agent.AsideRun(0, "not json", "")) == {}


def test_scripts_never_open_payment_pages():
    for code in (asap_jobs.history_script(TRACKING), asap_jobs.fill_script("C:/x/a.xls", "a.xls")):
        assert "pay" not in code.lower().replace("payload", "")
        assert "btn.click()" not in code  # 채우기·찾기에서는 [신청하기]를 누르지 않는다
        assert "accept()" not in code  # 확인 창도 받아들이지 않는다
    assert "btn.click()" in asap_jobs.submit_script("C:/x/a.xls", "a.xls")
