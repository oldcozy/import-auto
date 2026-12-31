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
import urllib.request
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
    assert "알렸어요" not in body["message"]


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


# ---------------------------------------------------------------- 저절로 다시 로그인(asap_login_check auto_login, 이슈 #9)
# 누를지 말지는 브라우저 코드가 정하므로, 실제 코드를 가짜 화면으로 node에서 돌려 본다.
# 로그인 정보는 진짜 credentials.hand_over가 연 문에서 받아 간다. 실제 Aside·에이셉에서 되는지는 이 시험으로 알 수 없다.

credentials = _load("credentials")
SECRET_ID, SECRET_PW = "fake-mom-id", "fake-secret-pw"
LOGIN = credentials.Login(SECRET_ID, SECRET_PW)

LOGIN_PAGE_JS = r"""
const S = __SCENARIO__;
const did = [];           // 채운 칸과 누른 단추
let loggedIn = false;
let here = "";
let dialogHandler = null;
const field = (name) => S.form.find((f) => f.name === name);
// 화면이 새로 열림: 칸이 비고, 연결기가 남긴 표시도 사라진다
const fresh = () => {
  for (const n of ["id", "pw"]) field(n).value = "";
  for (const d of [form, ...S.form]) if (d.attrs) delete d.attrs["data-ruda"];
};
const form = { tag: "form", items: S.form, attrs: { get action() { return S.action ?? "/bbs/login_check.php"; } } };
const pinned = (sel, all) => {
  const mark = sel.match(/\[data-ruda="([0-9a-f]{16}-\w+)"\]/)[1];
  return list(() => all().filter((d) => (d.attrs || {})["data-ruda"] === mark).map(el));
};
// 연결기가 받아 간 바로 뒤에 화면을 바꿔 본다
const realFetch = globalThis.fetch;
globalThis.fetch = async (...a) => { const r = await realFetch(...a); change(S.after_receive); return r; };
function change(to) {
  if (!to) return;
  if (to.moves_to) here = to.moves_to;
  if (to.new_fields) for (const d of S.form) delete (d.attrs || {})["data-ruda"];  // 같은 모양의 다른 칸으로 바뀜
  Object.assign(S, to);
}
const el = (d) => ({
  tagName: (d.tag || "input").toUpperCase(), type: d.type, innerText: d.text || "", d,
  get value() { return d.value || ""; },
  set value(v) { d.value = v; },
  setAttribute: (n, v) => { (d.attrs ??= {})[n] = v; },
  getAttribute: (n) => (n === "type" ? d.type : n === "value" ? d.value : (d.attrs || {})[n]) ?? null,
  querySelectorAll: () => (d.imgs || []).map((a) => ({ getAttribute: (n) => a[n] ?? null })),
});
// 진짜 locator처럼 쓸 때마다 화면에서 다시 찾는다(찾는 함수를 받으면)
const list = (src) => { const now = () => (typeof src === "function" ? src() : src); return {
  count: async () => now().length,
  nth: (i) => list([now()[i]]),
  isVisible: async () => now()[0].d.visible !== false,
  getAttribute: async (n) => now()[0].getAttribute(n),
  evaluate: async (fn) => fn(now()[0]),
  innerText: async () => now()[0].innerText,
  fill: async (v) => {
    const name = now()[0].d.name;
    did.push("fill " + name);
    if (S.fill_ignored !== name) now()[0].d.value = v;
    if (S.fill_error === name) throw new Error(`fill("${v}") failed`);  // 실제 도구처럼 오류 글에 값이 든다
    change(name === "id" ? S.after_id : S.after_fill);
  },
  click: async () => {
    did.push(now()[0].d.name);
    const both = field("id").value && field("pw").value;
    const text = `click ${field("id").value} ${field("pw").value}`;
    here = "https://asap-china.com/after";
    fresh();
    if (S.alert) dialogHandler({ message: () => S.alert, dismiss: async () => {}, accept: async () => did.push("accept") });
    loggedIn = !!(S.accept && both);
    if (S.click_error) throw new Error(text);
  },
  locator: (sel) => {
    check(sel);
    if (sel.includes("data-ruda")) return pinned(sel, () => now().flatMap((e) => e.d.items));
    const inner = now()[0].d.items.map(el);
    if (sel === 'input[type="password"]') return list(inner.filter((e) => e.type === "password"));
    if (sel === "input") return list(inner.filter((e) => e.tagName === "INPUT"));
    if (sel.startsWith("button")) return list(inner.filter((e) => e.d.button));
    throw new Error("모르는 선택자 " + sel);
  },
}; };
// 실제 Aside에서 오류가 나는 선택자(.claude/agent-rules.md)
function check(sel) {
  if (/:visible|text=/.test(sel) || (sel.includes(":has-text") && sel.includes(","))) throw new Error("DOMException " + sel);
}
let page = null;
async function openTab(url) {
  const visit = async (u) => { fresh(); here = loggedIn || S.logged ? u : S.login_url || "https://asap-china.com/bbs/login.php"; };
  const onLogin = () => /login\.php/.test(here);
  page = {
    url: () => here,
    goto: visit,
    waitForLoadState: async () => {},
    on: (_n, fn) => { dialogHandler = fn; },
    off: () => {},
    locator: (sel) => {
      check(sel);
      if (sel === P.listBodySelector) return list(!onLogin() && !S.no_list ? [el({})] : []);
      if (sel.startsWith("form[data-ruda=")) return pinned(sel, () => (onLogin() ? [form] : []));
      if (sel === "body" && field("pw").value) change(S.before_click);  // 채운 뒤 보안 확인 글을 보는 사이
      if (sel === "body") return list([el({ tag: "body", text: onLogin() ? S.text || "" : S.after_text || "" })]);
      if (sel.includes("captcha")) return list(onLogin() && S.captcha ? [el({})] : []);
      if (sel === 'input[type="password"]') return list(onLogin() ? S.form.filter((f) => f.type === "password").map(el) : []);
      if (sel.startsWith("form:has(")) return list(onLogin() ? [el(form)] : []);
      throw new Error("모르는 선택자 " + sel);
    },
  };
  await visit(url);
}
process.on("exit", () => console.error("DID " + JSON.stringify({ did, left: !!field("pw").value })));
"""

ID_FIELD = {"name": "id", "type": "text"}
PW_FIELD = {"name": "pw", "type": "password"}
LOGIN_BUTTON = {"name": "login", "tag": "button", "type": "submit", "text": " 로그인 ", "button": True}
NAVER = {"name": "naver", "tag": "a", "text": "네이버 로그인", "button": True}
KAKAO = {"name": "kakao", "tag": "a", "button": True, "imgs": [{"alt": "로그인", "src": "/img/kakao_login.png"}]}
JOIN = {"name": "join", "tag": "a", "text": "회원가입", "button": True}
FILLED = ["fill id", "fill pw"]
SEEN = {
    "ok": {"stage": "login_check", "state": "ok", "list_shown": True},
    "login": {"stage": "login_check", "state": "login"},
    "security": {"stage": "login_check", "state": "security"},
}
UNSURE = {"stage": "login_check", "state": "ok", "list_shown": False}


def secret_free(*texts: str) -> bool:
    return not any(secret in text for secret in (SECRET_ID, SECRET_PW) for text in texts)


def run_relogin_js(tmp_path, *buttons, url=None, **scenario):
    """(결과, 채우고 누른 순서). 값이 코드·출력·오류 글 어디에도 없고 비밀번호 칸이 비었는지도 늘 본다."""
    items = [ID_FIELD, PW_FIELD, *(buttons or (LOGIN_BUTTON, NAVER, KAKAO, JOIN))]
    with credentials.hand_over(LOGIN) as door:
        code = asap_jobs.relogin_script(url or door)
        assert secret_free(code)
        head, body = code.split("async function guard()", 1)
        head = re.sub(r'"afterClickMs": \d+', '"afterClickMs": 1', head)
        harness = LOGIN_PAGE_JS.replace("__SCENARIO__", json.dumps({"form": items, **scenario}, ensure_ascii=False))
        path = tmp_path / "relogin.mjs"
        path.write_text(f"{head}\n{harness}\nasync function guard(){body}\nprocess.exit(0);", encoding="utf-8")
        proc = subprocess.run([NODE, str(path)], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert proc.returncode == 0, proc.stderr
    assert secret_free(proc.stdout, proc.stderr)
    end = json.loads(proc.stderr.split("DID ")[1])
    assert end["left"] is False
    return json.loads(proc.stdout.strip().splitlines()[-1]), end["did"]


@needs_node
def test_relogin_fills_and_clicks_once(tmp_path):
    out, did = run_relogin_js(tmp_path, accept=True)
    assert out == {**SEEN["ok"], "relogin": "ok"} and did == [*FILLED, "login"]
    # 로그인된 뒤 간 화면에 '인증번호' 같은 글이 있어도 신청 내역이 열리면 된 것이다
    assert run_relogin_js(tmp_path, accept=True, after_text="인증번호 안내")[0]["relogin"] == "ok"


@needs_node
def test_relogin_does_nothing_when_already_logged_in(tmp_path):
    out, did = run_relogin_js(tmp_path, logged=True)
    assert out == SEEN["ok"] and did == []


@needs_node
def test_relogin_ok_needs_the_real_list(tmp_path):
    """로그인 화면이 아니라고 다 된 것이 아니다. 점검·오류 화면이면 확실하지 않다고 남긴다(서버가 셈을 풀지 않는다)."""
    out, did = run_relogin_js(tmp_path, accept=True, no_list=True)
    assert out == UNSURE and did == [*FILLED, "login"]
    assert run_relogin_js(tmp_path, logged=True, no_list=True)[0] == UNSURE


@needs_node
def test_relogin_stops_when_handover_fails(tmp_path):
    with credentials.hand_over(LOGIN) as url:
        pass  # 이미 닫힌 문
    out, did = run_relogin_js(tmp_path, accept=True, url=url)
    assert (out["state"], out["relogin"], out["why"], did) == ("login", "fill_error", "handover", [])


@needs_node
@pytest.mark.parametrize("name, did_wanted", [("id", ["fill id"]), ("pw", FILLED)])
def test_relogin_fill_error_hides_error_text(tmp_path, name, did_wanted):
    out, did = run_relogin_js(tmp_path, accept=True, fill_error=name)
    assert (out["state"], out["relogin"], out["why"], did) == ("login", "fill_error", "fill", did_wanted)


@needs_node
@pytest.mark.parametrize("name", ["id", "pw"])
def test_relogin_not_filled_never_clicks(tmp_path, name):
    out, did = run_relogin_js(tmp_path, accept=True, fill_ignored=name)
    assert (out["state"], out["relogin"], did) == ("login", "not_filled", FILLED)


@needs_node
@pytest.mark.parametrize("buttons, why", [
    ([LOGIN_BUTTON, {**LOGIN_BUTTON, "name": "login2"}], "button_many"),
    ([NAVER, KAKAO, JOIN], "button_none"),
    ([{**LOGIN_BUTTON, "visible": False}], "button_none"),
    ([{**LOGIN_BUTTON, "text": "회원가입"}], "button_none"),
    ([{**LOGIN_BUTTON, "attrs": {"formaction": "https://example.net/login"}}], "action"),
])
def test_relogin_needs_exactly_one_button(tmp_path, buttons, why):
    out, did = run_relogin_js(tmp_path, *buttons, accept=True)
    assert (out["state"], out["relogin"], out["why"], did) == ("login", "no_button", why, [])  # 채우지도 않는다


@needs_node
def test_relogin_unlabelled_image_button(tmp_path):
    out, did = run_relogin_js(tmp_path, {"name": "image", "type": "image", "button": True}, NAVER, accept=True)
    assert out["relogin"] == "ok" and did == [*FILLED, "image"]


@needs_node
@pytest.mark.parametrize("scenario, why", [
    ({"login_url": "http://asap-china.com/bbs/login.php"}, "page"),
    ({"login_url": "https://asap-china.com.example.net/bbs/login.php"}, "page"),
    ({"login_url": "https://asap-china.com:8443/bbs/login.php"}, "page"),
    ({"action": "https://example.net/login"}, "action"),
    ({"action": "http://asap-china.com/bbs/login_check.php"}, "action"),
])
def test_relogin_never_fills_on_other_address(tmp_path, scenario, why):
    out, did = run_relogin_js(tmp_path, accept=True, **scenario)
    assert (out["state"], out["relogin"], out["why"], did) == ("login", "no_button", why, [])


CHANGES = [
    ({"moves_to": "https://example.net/login.php"}, "page"),
    ({"action": "https://example.net/login"}, "action"),
    ({"new_fields": True}, "changed"),  # 확인한 칸이 아니면 같은 모양이어도 쓰지 않는다
]


@needs_node
@pytest.mark.parametrize("change, why", CHANGES)
@pytest.mark.parametrize("when, wanted", [
    ("after_receive", []),  # 값을 받은 뒤 바뀌면 채우지 않는다
    ("after_id", ["fill id"]),  # 비밀번호는 적지 않는다
    ("after_fill", FILLED),  # [로그인]을 누르지 않는다
    ("before_click", FILLED),  # 채운 것을 확인한 뒤, 누르기 직전에 바뀌어도
])
def test_relogin_stops_when_page_changes_midway(tmp_path, when, wanted, change, why):
    out, did = run_relogin_js(tmp_path, accept=True, **{when: change})
    assert (out["relogin"], out["why"], did) == ("no_button", why, wanted)


@needs_node
@pytest.mark.parametrize("scenario, wanted", [
    ({"captcha": True}, []),
    ({"text": "자동등록방지 숫자를 순서대로 입력하세요"}, []),
    ({"after_fill": {"captcha": True}}, FILLED),
])
def test_relogin_never_clicks_with_security_check(tmp_path, scenario, wanted):
    out, did = run_relogin_js(tmp_path, accept=True, **scenario)
    assert (out["state"], out["relogin"], did) == ("security", "security", wanted)


@needs_node
@pytest.mark.parametrize("scenario", [{"alert": "비밀번호가 틀립니다"}, {"click_error": True}])
def test_relogin_failed_after_one_click(tmp_path, scenario):
    out, did = run_relogin_js(tmp_path, **scenario)
    assert (out["state"], out["relogin"], did) == ("login", "failed", [*FILLED, "login"])  # 다시 누르거나 창을 받아들이지 않는다


@needs_node
@pytest.mark.parametrize("scenario", [{"after_text": "인증번호를 입력해 주세요"}, {"alert": "보안문자를 입력하세요"}])
def test_relogin_security_after_click(tmp_path, scenario):
    out, did = run_relogin_js(tmp_path, **scenario)
    assert (out["state"], out["relogin"], did) == ("security", "security", [*FILLED, "login"])


def login_job(**payload):
    return {"id": 9, "kind": "asap_login_check", "payload": payload, "aside_profile": "profile-1"}


@pytest.fixture
def saved(monkeypatch):
    """저장소에 있는 것(기본: 가짜 로그인 정보). saved["login"] = None이면 없음, "error"면 읽기 오류."""
    box = {"login": LOGIN, "reads": 0}

    def read(service):
        assert service == "asap"
        box["reads"] += 1
        if box["login"] == "error":
            raise credentials.CredentialError("읽지 못했어요")
        return box["login"]

    monkeypatch.setattr(credentials, "read", read)
    monkeypatch.setattr(asap_jobs, "_credentials", lambda: credentials)
    return box


@needs_node
@pytest.mark.parametrize("scenario, wanted", [
    ({"logged": True}, SEEN["ok"]),
    ({"logged": True, "no_list": True}, UNSURE),
    ({}, {**SEEN["login"], "list_shown": False}),
])
def test_login_check_says_if_list_is_shown(tmp_path, scenario, wanted):
    head, body = asap_jobs.login_check_script().split("async function guard()", 1)
    harness = LOGIN_PAGE_JS.replace("__SCENARIO__", json.dumps({"form": [ID_FIELD, PW_FIELD], **scenario}))
    path = tmp_path / "check.mjs"
    path.write_text(f"{head}\n{harness}\nasync function guard(){body}", encoding="utf-8")
    proc = subprocess.run([NODE, str(path)], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout.strip().splitlines()[-1]) == wanted


@pytest.mark.parametrize("reply", [{"repl_error": "Aside가 아직 안 떴어요"}, UNSURE])
def test_relogin_not_started_is_marked(fake, saved, reply):
    """상태도 읽지 못했으면 다시 로그인을 시작하지 않은 것이라 서버가 횟수로 세지 않게 적는다."""
    body = fake.run({"login_check": [reply]}, job=login_job(auto_login=True))
    assert body["result"]["not_started"] is True and fake.steps() == ["login_check"] and saved["reads"] == 0
    body = fake.run({"login_check": [reply]}, job=login_job())  # 맡기지 않은 확인에는 적지 않는다
    assert "not_started" not in body["result"]


def test_relogin_not_started_when_aside_cannot_run(saved):
    class Down:
        def aside_repl(self, code, timeout_s=120):
            raise FileNotFoundError("aside")

    outcome = asap_jobs.run_login_check(login_job(auto_login=True), Down())
    assert outcome.status == "failed" and outcome.result == {"stage": "login_check_error", "not_started": True}


def test_login_check_only_reads_unless_told(fake, saved):
    for payload in ({}, {"auto_login": False}, {"auto_login": "true"}):
        body = fake.run({"login_check": [SEEN["login"]]}, job=login_job(**payload))
        assert body["result"] == SEEN["login"]
    codes = [c["code"] for c in fake.calls()]
    assert len(codes) == 3 and not any(".click(" in c or ".fill(" in c for c in codes) and saved["reads"] == 0


@pytest.mark.parametrize("state", ["ok", "security"])
def test_relogin_only_when_logged_out(fake, saved, state):
    body = fake.run({"login_check": [SEEN[state]]}, job=login_job(auto_login=True))
    assert body["result"] == SEEN[state] and fake.steps() == ["login_check"] and saved["reads"] == 0


@pytest.mark.parametrize("login", [None, "error"])
def test_relogin_without_credential_touches_nothing(fake, saved, login):
    saved["login"] = login
    body = fake.run({"login_check": [SEEN["login"]]}, job=login_job(auto_login=True))
    assert body["status"] == "done" and body["result"] == {**SEEN["login"], "relogin": "no_credential"}
    assert fake.steps() == ["login_check"]  # 채우고 누르는 코드는 돌리지 않는다


def test_relogin_runs_once_without_secret_in_code(fake, saved, capsys):
    body = fake.run({"login_check": [SEEN["login"]], "relogin": [{**SEEN["ok"], "relogin": "ok"}]}, job=login_job(auto_login=True))
    assert body["result"] == {**SEEN["ok"], "relogin": "ok"}
    assert fake.steps() == ["login_check", "relogin"]
    assert secret_free(json.dumps(fake.calls()), json.dumps(body), capsys.readouterr().out)
    code = fake.calls()[1]["code"]
    assert code.count(".click(") == 1 and "screenshot" not in code
    # 작업이 끝나면 문은 닫혀 있다
    with pytest.raises(urllib.error.URLError):
        urllib.request.urlopen(params_of(code)["handover"], timeout=5)


def test_relogin_result_has_only_known_words(fake, saved):
    reply = {**SEEN["login"], "relogin": "no_button", "why": "button_many", "pw": SECRET_PW}
    body = fake.run({"login_check": [SEEN["login"]], "relogin": [reply]}, job=login_job(auto_login=True))
    assert body["result"] == {**SEEN["login"], "relogin": "no_button", "why": "button_many"}
    reply = {**reply, "relogin": SECRET_PW, "why": SECRET_ID}
    body = fake.run({"login_check": [SEEN["login"]], "relogin": [reply]}, job=login_job(auto_login=True))
    assert body["result"] == SEEN["login"] and secret_free(json.dumps(body))


def test_relogin_unknown_result_is_failed_without_error_text(fake, saved, capsys):
    scenario = {"login_check": [SEEN["login"]], "relogin": [{"repl_error": f"Error: {SECRET_PW}"}]}
    body = fake.run(scenario, job=login_job(auto_login=True))
    assert body["status"] == "failed" and body["result"] == {"stage": "login_check_error"}

    class Slow:
        def aside_repl(self, code, timeout_s=120):
            if "// step: login_check" in code:
                text = json.dumps({"run": {"content": [{"type": "text", "text": json.dumps(SEEN["login"])}], "error": None}})
                return agent.AsideRun(0, text, "")
            raise subprocess.TimeoutExpired(["aside"], timeout_s, output=SECRET_PW)

    outcome = asap_jobs.run_login_check(login_job(auto_login=True), Slow())
    # needs_check면 매번 알림이 간다. 시작한 뒤의 오류는 눌렀는지 모르므로 not_started가 아니다(서버가 센다)
    assert outcome.status == "failed" and outcome.result == {"stage": "login_check_error"}
    assert secret_free(json.dumps(body), outcome.message, capsys.readouterr().out)
