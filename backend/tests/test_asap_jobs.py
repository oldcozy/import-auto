"""연결기 작업 scripts/asap_jobs.py 테스트. 실제 Aside·에이셉 대신 가짜 aside 실행 파일을 쓴다.

가짜 aside는 stdin으로 받은 코드의 '// step: history|form' 표시를 보고, 시나리오 파일의 응답을 차례로 돌려준다.
출력은 실제 aside repl --json처럼 {"run": {"content": [{"type": "text", "text": ...}], "error": ...}}로 감싼다.
"""

import base64
import hashlib
import importlib.util
import io
import json
import re
import sys
import urllib.error
from datetime import date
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
FILE_NAME = "asap_261127-1.xls"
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
if "repl_error" in reply:
    print(json.dumps({"run": {"content": [], "error": reply["repl_error"], "elapsedMs": 5}}))
    sys.exit(1)
text = "✔︎ Opened a new tab and set it active: tabs[0], page → https://asap-china.com\n" + json.dumps(reply)
print(json.dumps({"run": {"content": [{"type": "text", "text": text}], "error": None, "elapsedMs": 677}}))
"""

STATE_OK = {"agree": True, "weihai": True, "japan": False, "korea": True, "deposit": False, "file_name": FILE_NAME}
FILLED_OK = {"stage": "filled", "state": STATE_OK}
CLICKED = {"stage": "clicked", "clicked": True, "state": STATE_OK, "request_nos": ["GR0000000001"]}
NOT_FOUND = {"stage": "searched", "found": [], "none": TRACKING, "request_nos": []}
ALL_FOUND = {"stage": "searched", "found": TRACKING, "none": [], "request_nos": ["GR0000000001"]}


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


def params_of(code: str) -> dict:
    """만든 브라우저 코드 맨 앞의 const P = {...}; 를 읽는다."""
    return json.loads(re.search(r"const P = (\{.*?\});?\n", code, re.S).group(1))


# ---------------------------------------------------------------- 시험 올리기(1단계)


def test_test_upload_fills_but_never_submits(fake):
    body = fake.run({"history": [NOT_FOUND], "form": [FILLED_OK]})
    assert body["status"] == "done"
    assert body["result"]["stage"] == "ready"
    assert "시험 올리기" in body["message"]
    assert fake.steps() == ["history", "form"]
    assert fake.api.downloads == ["/api/agent/asap/bundles/3/excel?job=9"]
    calls = fake.calls()
    assert all(c["argv"][:3] == ["repl", "--profile", "profile-1"] for c in calls)
    form = params_of(calls[1]["code"])
    assert form["submit"] is False
    # 엑셀은 base64로 코드에 넣고, 세션 폴더에 상대 경로로 쓴다
    assert base64.b64decode(form["fileBase64"]) == FILE_BYTES
    assert form["fileName"] == FILE_NAME
    assert "/" not in form["fileName"] and "\\" not in form["fileName"]
    assert "fs.writeFile(P.fileName" in calls[1]["code"]
    assert "fs.unlink(P.fileName" in calls[1]["code"]
    assert "checkboxDP_gume1" in calls[1]["code"]


def test_form_script_gates_submit_on_flag():
    code = asap_jobs.form_script(FILE_BYTES, FILE_NAME, submit=False)
    # [신청하기] 누르기는 P.submit이 true일 때만 지나가는 자리 뒤에 있다
    assert code.index("if (!P.submit) return") < code.index("btn.click()")
    assert code.index("acceptDialogs = true") > code.index("if (!P.submit) return")
    assert params_of(code)["submit"] is False
    assert params_of(asap_jobs.form_script(FILE_BYTES, FILE_NAME, submit=True))["submit"] is True


def test_history_script_never_clicks_or_types():
    code = asap_jobs.history_script(TRACKING)
    assert "click()" not in code and ".fill(" not in code and ".press(" not in code
    assert "accept()" not in code


def test_fill_state_wrong_stops(fake):
    still_on = {"stage": "filled", "state": {**STATE_OK, "deposit": True}}
    body = fake.run({"history": [NOT_FOUND], "form": [still_on]})
    assert body["status"] == "failed"
    assert "deposit" in body["message"]


def test_file_not_set_stops(fake):
    body = fake.run({"history": [NOT_FOUND], "form": [{"stage": "filled", "state": {**STATE_OK, "file_name": ""}}]})
    assert body["status"] == "failed"


# ---------------------------------------------------------------- 신청까지(승인 뒤 또는 2단계)


def test_submit_and_verify(fake):
    body = fake.run({"history": [NOT_FOUND, ALL_FOUND], "form": [CLICKED]}, job=make_job(submit=True))
    assert body["status"] == "done"
    assert body["result"]["stage"] == "submitted"
    assert body["result"]["request_no"] == "GR0000000001"
    assert fake.steps() == ["history", "form", "history"]
    assert params_of(fake.calls()[1]["code"])["submit"] is True
    # 신청 뒤 찾기도 같은 주소 방식
    assert "find=it_local_invoice" in fake.calls()[2]["code"]


def test_submit_without_confirmation_is_needs_check(fake):
    body = fake.run({"history": [NOT_FOUND, NOT_FOUND], "form": [CLICKED]}, job=make_job(submit=True))
    assert body["status"] == "needs_check"


def test_after_submit_unconfirmed_is_needs_check(fake):
    body = fake.run(
        {"history": [NOT_FOUND, {"stage": "no_result_unconfirmed", "tracking": TRACKING[0]}], "form": [CLICKED]},
        job=make_job(submit=True),
    )
    assert body["status"] == "needs_check"


def test_submit_repl_error_is_needs_check(fake):
    body = fake.run(
        {"history": [NOT_FOUND], "form": [{"repl_error": "TypeError: x\n    at <eval>"}]}, job=make_job(submit=True)
    )
    assert body["status"] == "needs_check"
    assert fake.steps() == ["history", "form"]  # 다시 누르지 않는다


def test_submit_precheck_stop_is_failed(fake):
    body = fake.run(
        {"history": [NOT_FOUND], "form": [{"stage": "not_ready", "reason": "submit_button"}]}, job=make_job(submit=True)
    )
    assert body["status"] == "failed"
    assert "신청하지 않았어요" in body["message"]


def test_test_upload_repl_error_is_failed(fake):
    # 시험 올리기는 [신청하기]를 누르지 않으므로 오류여도 멈춤(failed)
    body = fake.run({"history": [NOT_FOUND], "form": [{"repl_error": "Error: boom"}]})
    assert body["status"] == "failed"
    assert body["result"]["error"] == "Error: boom"


# ---------------------------------------------------------------- 멈춤


def test_already_applied(fake):
    body = fake.run(
        {"history": [{"stage": "searched", "found": [TRACKING[1]], "none": [TRACKING[0]], "request_nos": []}]},
        job=make_job(submit=True),
    )
    assert body["status"] == "failed"
    assert body["result"]["stage"] == "already_applied"
    assert fake.steps() == ["history"]  # 엑셀등록 화면을 열지 않는다


def test_deposit_not_off(fake):
    body = fake.run(
        {"history": [NOT_FOUND], "form": [{"stage": "deposit_not_off", "dialogs": ["자동결제를 해제할까요?"]}]},
        job=make_job(submit=True),
    )
    assert body["status"] == "failed"
    assert body["result"]["stage"] == "deposit_not_off"
    assert "예치금 자동결제" in body["message"]


def test_fields_mismatch(fake):
    body = fake.run(
        {"history": [NOT_FOUND], "form": [{"stage": "fields_mismatch", "mismatch": ["deposit:missing"]}]},
        job=make_job(submit=True),
    )
    assert body["status"] == "failed"
    assert body["result"] == {"stage": "fields_mismatch", "mismatch": ["deposit:missing"]}


@pytest.mark.parametrize("stage, step", [("login", "history"), ("security", "history"), ("login", "form")])
def test_login_or_security_stops(fake, stage, step):
    scenario = {"history": [NOT_FOUND], "form": [FILLED_OK]}
    scenario[step] = [{"stage": stage}]
    body = fake.run(scenario, job=make_job(submit=True))
    assert body["status"] == "failed"
    assert body["result"]["stage"] == stage
    assert body["result"]["need_admin"] is True  # 메인 jobs가 관리자에게 알린다
    assert "관리자(아들)에게 알렸어요" in body["message"]


def test_search_form_mismatch_stops(fake):
    body = fake.run({"history": [{"stage": "search_form_mismatch", "reason": "find"}]})
    assert body["status"] == "failed"
    assert body["result"] == {"stage": "search_form_mismatch", "reason": "find"}
    assert fake.steps() == ["history"]


def test_no_result_unconfirmed_stops(fake):
    # 번호도 '검색 결과 없음' 표시도 안 보이면 needs_check가 아니라 멈춤(아직 아무것도 안 했으므로)
    body = fake.run(
        {"history": [{"stage": "no_result_unconfirmed", "tracking": TRACKING[0]}]}, job=make_job(submit=True)
    )
    assert body["status"] == "failed"
    assert body["result"]["stage"] == "no_result_unconfirmed"
    assert "검색 결과 없음" in body["message"]
    assert fake.steps() == ["history"]


def test_partial_history_stops(fake):
    body = fake.run({"history": [{"stage": "searched", "found": [], "none": TRACKING[:1], "request_nos": []}]})
    assert body["status"] == "failed"
    assert fake.steps() == ["history"]


def test_history_repl_error_stops(fake):
    body = fake.run({"history": [{"repl_error": "TypeError: page.locator is not a function"}]})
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


# ---------------------------------------------------------------- 주소·출력 읽기


def test_search_url():
    url = asap_jobs.search_url("SF 0001/+", today=date(2026, 11, 27))
    assert url == (
        "https://asap-china.com/mypage/service_list.php?type=ship&state=&find=it_local_invoice"
        "&value=SF+0001%2F%2B&sdate=2025-11-27&edate=2026-11-27"
    )
    assert asap_jobs.search_url("X", today=date(2028, 2, 29)).endswith("sdate=2027-02-28&edate=2028-02-29")


def test_history_script_opens_search_urls_and_checks_form():
    code = asap_jobs.history_script(TRACKING)
    assert "find=it_local_invoice&value=SF0000000000001" in code
    assert "find=it_local_invoice&value=JT0000000000002" in code
    assert 'form[name="search"] select[name="find"]' in code
    assert 'form[name="search"] input[name="value"]' in code


def test_parse_wrapped_output():
    text = "✔︎ Opened a new tab\n" + json.dumps({"stage": "filled", "state": {}})
    run = agent.AsideRun(0, json.dumps({"run": {"content": [{"type": "text", "text": text}], "error": None}}), "")
    assert asap_jobs.parse(run) == {"stage": "filled", "state": {}}
    # 여러 조각이면 이어 붙여 마지막 JSON 줄
    parts = [{"type": "text", "text": '{"stage": "old"}'}, {"type": "text", "text": 'log\n{"stage": "new"}'}]
    run = agent.AsideRun(0, json.dumps({"run": {"content": parts, "error": None}}), "")
    assert asap_jobs.parse(run)["stage"] == "new"


def test_parse_error_and_garbage():
    run = agent.AsideRun(1, json.dumps({"run": {"content": [], "error": "TypeError: x\n    at <eval>"}}), "")
    assert asap_jobs.parse(run) == {"stage": "repl_error", "error": "TypeError: x"}
    assert asap_jobs.parse(agent.AsideRun(0, "not json", "")) == {}
    assert asap_jobs.parse(agent.AsideRun(0, json.dumps({"run": {"content": [], "error": None}}), "")) == {}


# ---------------------------------------------------------------- 신청 내역 판단(브라우저 코드를 node로 직접 돌림)
# 가짜 aside는 정해 둔 JSON만 돌려주므로, '결과 없음' 판단 자체는 실제 history 코드를 가짜 page로 돌려 본다.

import shutil  # noqa: E402
import subprocess  # noqa: E402

NODE = shutil.which("node")

FAKE_PAGE_JS = r"""
const SCENARIO = __SCENARIO__;
let page = null;
let current = null;
function screenFor(url) {
  const value = new URL(url).searchParams.get("value");
  return { value, find: "it_local_invoice", text: "신청 내역", rows: 0, tbody: true, ...(SCENARIO[value] || {}) };
}
function makePage(url) {
  let here = url;
  current = screenFor(url);
  const loc = (sel) => ({
    count: async () => {
      if (sel.includes("captcha") || sel.includes('type="password"')) return 0;
      if (sel.includes('select[name="find"]') || sel.includes('input[name="value"]') || sel === "body") return 1;
      if (sel === P.listBodySelector) return current.tbody ? 1 : 0;
      return 0;  // noResultSelectors
    },
    inputValue: async () => (sel.includes('select[name="find"]') ? current.find : current.value),
    innerText: async () => current.text,
    locator: (child) => ({ count: async () => (child === ":scope > *" ? current.rows : 0) }),
  });
  return {
    url: () => here,
    goto: async (u) => { here = u; current = screenFor(u); },
    waitForLoadState: async () => {},
    locator: loc,
  };
}
async function openTab(url) { page = makePage(url); }
"""


def run_history_js(tmp_path, scenario: dict, tracking=TRACKING) -> dict:
    code = asap_jobs.history_script(tracking)
    harness = FAKE_PAGE_JS.replace("__SCENARIO__", json.dumps(scenario, ensure_ascii=False))
    # const P가 harness보다 먼저 있어야 하므로 P 선언 뒤에 harness를 넣는다
    head, rest = code.split("\n", 2)[0:2], code.split("\n", 2)[2]
    script = "\n".join(head) + "\n" + harness + "\n" + rest
    path = tmp_path / "history.mjs"
    path.write_text(script, encoding="utf-8")
    proc = subprocess.run([NODE, str(path)], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


needs_node = pytest.mark.skipif(NODE is None, reason="node가 없어요")


@needs_node
def test_history_empty_list_means_none(tmp_path):
    # 실제 확인: 결과가 없으면 안내 글 없이 tbody#nt_order_list_member가 비어 있다
    out = run_history_js(tmp_path, {})
    assert out == {"stage": "searched", "found": [], "none": TRACKING, "request_nos": []}


@needs_node
def test_history_row_with_number_means_found(tmp_path):
    t = TRACKING[0]
    out = run_history_js(tmp_path, {t: {"rows": 1, "text": f"GR0000000007 ... {t}(已验11.8大件2) ..."}})
    assert out["found"] == [t]
    assert out["none"] == [TRACKING[1]]
    assert out["request_nos"] == ["GR0000000007"]


@needs_node
def test_history_rows_without_number_is_unconfirmed(tmp_path):
    # 목록에 줄이 있는데 번호가 안 보이면 '없음'으로 보지 않는다
    out = run_history_js(tmp_path, {TRACKING[0]: {"rows": 2, "text": "다른 신청서"}})
    assert out == {"stage": "no_result_unconfirmed", "tracking": TRACKING[0]}


@needs_node
def test_history_missing_list_body_is_unconfirmed(tmp_path):
    out = run_history_js(tmp_path, {TRACKING[0]: {"tbody": False}})
    assert out["stage"] == "no_result_unconfirmed"


@needs_node
def test_history_no_result_text_means_none(tmp_path):
    out = run_history_js(tmp_path, {t: {"tbody": False, "text": "검색 결과가 없습니다."} for t in TRACKING})
    assert out["stage"] == "searched" and out["none"] == TRACKING


@needs_node
def test_history_search_form_changed(tmp_path):
    out = run_history_js(tmp_path, {TRACKING[0]: {"find": "it_name"}})
    assert out == {"stage": "search_form_mismatch", "reason": "find"}
    out = run_history_js(tmp_path, {TRACKING[0]: {"value": "OTHER"}})
    assert out == {"stage": "search_form_mismatch", "reason": "value"}


def test_empty_list_result_continues_to_form(fake):
    # 빈 목록 → searched/none 결과면 엑셀등록 화면으로 넘어간다
    empty = {"stage": "searched", "found": [], "none": TRACKING, "request_nos": []}
    body = fake.run({"history": [empty], "form": [FILLED_OK]})
    assert body["status"] == "done" and body["result"]["stage"] == "ready"
    assert "tbody#nt_order_list_member" in fake.calls()[0]["code"]


# ---------------------------------------------------------------- [신청하기] 뒤 기록(2026-11-29 실제: 눌렸는데 신청 내역에 없음)


def test_after_submit_keeps_dialogs_path_and_text(fake):
    clicked = {
        **CLICKED,
        "request_nos": [],
        "path_before": "/service/service_03_excel.php",
        "path": "/elpisaction/action_ship.php",
        "navs": ["/elpisaction/action_ship.php"],
        "went_action": True,
        "dialogs": ["[누른 뒤] confirm: 주의사항을 모두 확인하고 배대지, 받는국가 등의 설정을 확인하셨습니까?",
                    "[누른 뒤] alert: 엑셀 등록 중 오류가 발생했습니다. 3행 P123456789012 확인"],
        "text_head": "홍길동 서울시 어딘가 010-1234-5678\n엑셀 등록에 실패했습니다. 다시 확인해 주세요.\n받는분 김가짜",
    }
    body = fake.run({"history": [NOT_FOUND, NOT_FOUND], "form": [clicked]}, job=make_job(submit=True))
    assert body["status"] == "needs_check"
    diag = body["result"]["diagnosis"]
    assert diag["went_action"] is True and diag["path"] == "/elpisaction/action_ship.php"
    assert len(diag["dialogs"]) == 2 and "confirm" in diag["dialogs"][0]
    assert "P123456789012" not in json.dumps(body, ensure_ascii=False)  # 통관번호는 가린다
    assert "실패" in diag["text_head"]
    for secret in ("홍길동", "010-1234-5678", "김가짜", "서울시"):
        assert secret not in diag["text_head"]
    assert "action_ship.php로 감" in body["result"]["admin_detail"]


def test_after_submit_without_dialog_says_so(fake):
    body = fake.run({"history": [NOT_FOUND, NOT_FOUND], "form": [{**CLICKED, "request_nos": [], "dialogs": []}]},
                    job=make_job(submit=True))
    assert body["status"] == "needs_check"
    assert "창 없음" in body["result"]["admin_detail"]
    assert "action_ship.php로 안 감" in body["result"]["admin_detail"]


def test_form_script_records_after_click():
    code = asap_jobs.form_script(FILE_BYTES, FILE_NAME, submit=True)
    assert "framenavigated" in code and "went_action" in code and "text_head" in code
    assert params_of(code)["actionPath"] == "/elpisaction/action_ship.php"


REJECTED_TEXT = (
    "배송대행 엑셀등록\n오류안내\n3행 품목번호[General] 입력오류\n4행 품목번호[General] 입력오류\n"
    "5행 받는분 P123456789012 입력오류\n확인 후 신청해주세요.\n받는분 홍길동 010-1234-5678"
)


def test_asap_rejection_is_failed_with_error_lines(fake):
    clicked = {**CLICKED, "request_nos": [], "path": "/service/service_03_excel.php", "text_head": REJECTED_TEXT}
    body = fake.run({"history": [NOT_FOUND], "form": [clicked]}, job=make_job(submit=True))
    assert body["status"] == "failed"  # 확인 필요가 아니라 실패(등록 안 된 것이 확실)
    r = body["result"]
    assert r["stage"] == "asap_rejected" and r["need_admin"] is True
    assert r["errors"][:2] == ["3행 품목번호[General] 입력오류", "4행 품목번호[General] 입력오류"]
    assert len(r["errors"]) == 3
    dumped = json.dumps(body, ensure_ascii=False)
    for secret in ("P123456789012", "홍길동", "010-1234-5678"):
        assert secret not in dumped
    assert body["message"] == asap_jobs.REJECTED_MESSAGE
    assert "오류안내" in r["admin_detail"]
    assert fake.steps() == ["history", "form"]  # 거절이면 신청 내역을 다시 찾지 않는다


def test_rejected_lines_limits_and_ignores_normal_pages():
    assert asap_jobs.rejected_lines("신청이 완료되었습니다") == []
    many = "오류안내\n" + "\n".join(f"{n}행 품목번호[General] 입력오류" for n in range(3, 20))
    assert len(asap_jobs.rejected_lines(many)) == 10
    one_line = "오류안내 3행 품목번호[General] 입력오류 4행 품목번호[General] 입력오류 확인 후 신청해주세요."
    assert asap_jobs.rejected_lines(one_line) == ["오류안내 3행 품목번호[General] 입력오류", "4행 품목번호[General] 입력오류"]
