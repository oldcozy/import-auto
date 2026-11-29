"""연결기 작업 asap_status(배송 상태 읽기, 읽기만) 테스트. 실제 Aside·에이셉에는 접속하지 않는다.

- 가짜 aside(test_asap_jobs의 fake)로 결과 처리를 본다.
- 읽는 브라우저 코드는 가짜 page로 node에서 직접 돌려 본다(지난 신청서에서 본 모양 기준).
"""

import json
import re
import subprocess
from datetime import date

import pytest

from tests.test_asap_jobs import NODE, agent, asap_jobs, fake  # noqa: F401  (fake는 fixture)

GR = "GR0000000001"
TRACKING = ["SF0000000000001", "JT0000000000002"]


def status_job(bundles=None):
    bundles = bundles or [
        {"bundle_id": 3, "bundle_no": "261127-1", "request_no": GR, "tracking_nos": TRACKING, "item_count": 2},
        {"bundle_id": 4, "bundle_no": "261127-2", "request_no": "", "tracking_nos": ["YT0000000000003"], "item_count": 1},
    ]
    return {"id": 9, "kind": "asap_status", "bundle_id": None, "payload": {"bundles": bundles}, "aside_profile": "profile-1"}


READ = {
    "stage": "read",
    "bundles": [
        {
            "bundle_id": 3,
            "found": True,
            "state_text": "출고완료",
            "arrived_count": 2,
            "photos": ["https://asap-china.com/data/photo1.jpg"],
            "weight_text": "3.2kg",
            "fee_text": "27,450KRW",
            "kr_carrier": "CJ대한통운",
            "kr_tracking_nos": ["000000000001"],
            "request_nos": [GR],
            "secret": "should be dropped",
        },
        {"bundle_id": 4, "found": False},
        {"bundle_id": 99, "found": True, "state_text": "출고완료"},  # 작업에 없는 묶음은 버린다
    ],
}


# ---------------------------------------------------------------- 주소


def test_status_targets_use_request_no_or_tracking():
    targets = asap_jobs.status_targets(status_job()["payload"]["bundles"], today=date(2026, 11, 27))
    assert targets[0]["find"] == "or_gr_code" and targets[0]["value"] == GR
    assert "find=or_gr_code&value=GR0000000001" in targets[0]["url"]
    assert targets[0]["keys"] == [GR, *TRACKING]
    assert targets[1]["find"] == "it_local_invoice" and targets[1]["value"] == "YT0000000000003"
    assert "sdate=2025-11-27&edate=2026-11-27" in targets[1]["url"]


def test_status_script_only_reads():
    code = asap_jobs.status_script(asap_jobs.status_targets(status_job()["payload"]["bundles"]))
    for forbidden in ("click(", ".fill(", ".press(", ".check(", ".uncheck(", "setInputFiles", "accept()"):
        assert forbidden not in code
    assert "// step: status" in code


# ---------------------------------------------------------------- 가짜 aside


def test_status_read_result(fake):
    body = fake.run({"status": [READ]}, job=status_job())
    assert body["status"] == "done"
    assert fake.steps() == ["status"]
    bundles = body["result"]["bundles"]
    assert [b["bundle_id"] for b in bundles] == [3, 4]
    assert "secret" not in bundles[0]
    assert "1개" in body["message"] and "못 찾은 묶음 1개" in body["message"]


@pytest.mark.parametrize("stage", ["login", "security"])
def test_status_login_stops_with_need_admin(fake, stage):
    body = fake.run({"status": [{"stage": stage}]}, job=status_job())
    assert body["status"] == "failed"
    assert body["result"]["need_admin"] is True


def test_status_form_mismatch_and_error(fake):
    body = fake.run({"status": [{"stage": "search_form_mismatch", "reason": "find"}]}, job=status_job())
    assert body["status"] == "failed"
    body = fake.run({"status": [{"repl_error": "TypeError: x"}]}, job=status_job())
    assert body["status"] == "failed"  # 읽기만 하는 일이라 확인 필요가 아니라 멈춤


def test_status_no_targets(fake):
    body = fake.run({}, job=status_job([{"bundle_id": 3, "request_no": "", "tracking_nos": []}]))
    assert body["status"] == "failed"
    assert fake.steps() == []


# ---------------------------------------------------------------- 읽는 코드(node, 가짜 page)

FAKE_PAGE_JS = r"""
const SCENARIO = __SCENARIO__;
let page = null;
let current = null;
const visits = {};
// 시나리오: {value: {rows, imgs, links, tbody, find, then: {...}}}. then이 있으면 두 번째 방문부터 그 값을 쓴다
// ([신청하기] 직후에는 아직 없다가 조금 뒤 생기는 모양).
function screenFor(url) {
  const u = new URL(url);
  const value = u.searchParams.get("value");
  visits[value] = (visits[value] || 0) + 1;
  const cfg = SCENARIO[value] || {};
  const now = cfg.then && visits[value] > 1 ? { ...cfg, ...cfg.then } : cfg;
  return { find: u.searchParams.get("find"), value, rows: [], imgs: [], links: [], tbody: true, ...now };
}
// 실제 Aside처럼 :has-text를 쉼표 목록에 섞은 선택자는 DOMException으로 막는다(.claude/agent-rules.md)
function checkSelector(sel) {
  if (/:has-text/.test(sel) && sel.includes(",")) throw new Error("DOMException");
  if (/:visible|(^|[\s,])text=/.test(sel)) throw new Error("DOMException");
}
const list = (items, fn) => ({
  count: async () => items.length,
  nth: (i) => fn(items[i]),
  filter: () => list(items, fn),
});
// 줄: 글자(td 하나) 또는 {cells: [td의 innerHTML…], inputs: [입력칸 value…]}(실제 목록 모양).
// innerText에는 입력칸 값이 들어가지 않는다(실제 브라우저와 같다).
const strip = (html) => html.replace(/<!--[\s\S]*?-->/g, " ").replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();
const cellsOf = (row) => (typeof row === "string" ? [row] : row.cells);
const inputsOf = (row) => (typeof row === "string" ? [] : row.inputs || []);
const textOf = (row) => cellsOf(row).map(strip).join("\t");
const inputList = (values) => list(values, (v) => ({ inputValue: async () => v, getAttribute: async () => v }));
const rowOf = (row) => ({
  innerText: async () => textOf(row),
  locator: (sel) =>
    sel === "input"
      ? inputList(inputsOf(row))
      : list(cellsOf(row), (html) => ({ innerHTML: async () => html, innerText: async () => strip(html) })),
});
function makePage(url) {
  let here = url;
  current = screenFor(url);
  const loc = (sel) => {
    checkSelector(sel);
    if (sel === P.listBodySelector) {
      return {
        count: async () => (current.tbody ? 1 : 0),
        innerText: async () => current.rows.map(textOf).join("\n"),
        locator: (child) => {
          checkSelector(child);
          if (child === ":scope > tr" || child === ":scope > *") return list(current.rows, rowOf);
          if (child === "input") return inputList(current.rows.flatMap(inputsOf));
          if (child === "img") return list(current.imgs, (src) => ({ getAttribute: async () => src }));
          return list(current.links, (l) => ({ getAttribute: async (a) => l[a] || null }));
        },
      };
    }
    if (sel === "body") return { innerText: async () => current.rows.map(textOf).join("\n") };
    if (sel === P.noResultSelectors) return { count: async () => 0 };
    return {
      count: async () => (sel.includes("captcha") || sel.includes('type="password"') ? 0 : 1),
      inputValue: async () => (sel.includes('select[name="find"]') ? current.find : current.value),
    };
  };
  return {
    url: () => here,
    goto: async (u) => { here = u; current = screenFor(u); },
    waitForLoadState: async () => {},
    locator: loc,
  };
}
async function openTab(url) { page = makePage(url); }
"""


def run_status_js(tmp_path, scenario: dict, bundles=None) -> dict:
    targets = asap_jobs.status_targets((bundles or status_job()["payload"]["bundles"]))
    code = asap_jobs.status_script(targets)
    first, decl, rest = code.split("\n", 2)
    script = "\n".join([first, decl]) + "\n" + FAKE_PAGE_JS.replace("__SCENARIO__", json.dumps(scenario, ensure_ascii=False)) + "\n" + rest
    path = tmp_path / "status.mjs"
    path.write_text(script, encoding="utf-8")
    proc = subprocess.run([NODE, str(path)], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


needs_node = pytest.mark.skipif(NODE is None, reason="node가 없어요")


@needs_node
def test_js_reads_shipped_application(tmp_path):
    # 지난 신청서 모양: [배송대행] GR…·출고완료·CJ대한통운 번호 2개·입고사진·무게 kg·배송비 KRW
    rows = [
        f"[배송대행] {GR} 출고완료 무게 3.2kg 배송비 27,450KRW CJ대한통운 000000000001 CJ대한통운 000000000002",
        f"IT0001 golf bag {TRACKING[0]}(已验11.8大件2) 입고완료",
        f"IT0002 cap {TRACKING[1]} 입고완료",
    ]
    scenario = {
        GR: {"rows": rows, "imgs": ["/data/item/photo1.jpg", "/img/icon_photo.png"],
             "links": [{"onclick": "openPhoto('/data/item/photo2.jpg')"}]},
        "YT0000000000003": {"rows": []},
    }
    out = run_status_js(tmp_path, scenario)
    assert out["stage"] == "read"
    first, second = out["bundles"]
    assert first["found"] is True and first["state_text"] == "출고완료"
    assert first["weight_text"] == "3.2kg" and first["fee_text"] == "27,450KRW"
    assert first["kr_carrier"] == "CJ대한통운" and first["kr_tracking_nos"] == ["000000000001", "000000000002"]
    assert first["request_nos"] == [GR]
    assert first["arrived_count"] == 3
    assert first["photos"] == ["https://asap-china.com/data/item/photo1.jpg", "https://asap-china.com/data/item/photo2.jpg"]
    assert second == {"bundle_id": 4, "found": False}


@needs_node
def test_js_waiting_for_arrival(tmp_path):
    rows = [f"[배송대행] {GR} 미트레킹 입고대기", f"IT0001 {TRACKING[0]} 입고대기"]
    out = run_status_js(tmp_path, {GR: {"rows": rows}, "YT0000000000003": {"rows": []}})
    first = out["bundles"][0]
    assert first["state_text"] == "미트레킹 입고대기"
    assert first["arrived_count"] == 0 and first["kr_tracking_nos"] == [] and first["fee_text"] == ""


@needs_node
def test_js_rows_of_other_application_are_not_mine(tmp_path):
    out = run_status_js(tmp_path, {GR: {"rows": ["[배송대행] GR0000000999 출고완료"]}, "YT0000000000003": {"rows": []}})
    assert out["bundles"][0] == {"bundle_id": 3, "found": False}


@needs_node
def test_js_form_changed_or_list_missing(tmp_path):
    assert run_status_js(tmp_path, {GR: {"find": "it_name"}})["stage"] == "search_form_mismatch"
    assert run_status_js(tmp_path, {GR: {"tbody": False}})["stage"] == "list_missing"


@needs_node
def test_js_status_reads_ship_date_from_real_shape(tmp_path):
    from tests.test_asap_match_job import real_rows

    scenario = {GR: {"rows": real_rows(GR, TRACKING, "2026-11-09")}, "YT0000000000003": {"rows": []}}
    out = run_status_js(tmp_path, scenario)
    first = out["bundles"][0]
    assert first["found"] is True and first["ship_date"] == "2026-11-09" and first["ship_method"] == 29
    assert first["kr_tracking_nos"] == ["000000000011", "000000000012"]
    assert out["bundles"][1] == {"bundle_id": 4, "found": False}


def test_scripts_avoid_selectors_real_aside_rejects():
    """실제 Aside는 :has-text를 쉼표 목록에 섞거나 :visible·text=를 쓰면 DOMException(2026-11-29 메인 재현)."""
    import re as _re

    targets = asap_jobs.status_targets(status_job()["payload"]["bundles"])
    codes = [
        asap_jobs.status_script(targets),
        asap_jobs.match_script(["SF0000000000001"]),
        asap_jobs.history_script(TRACKING),
        asap_jobs.form_script(b"x", "a.xls", submit=True),
    ]
    for code in codes:
        for _, text in _re.findall(r"locator\((['\"])(.*?)\1\)", code):
            assert not (":has-text" in text and "," in text), text
            assert ":visible" not in text and "text=" not in text, text
    params = json.loads(_re.search(r"const P = (\{.*?\});?\n", codes[3], _re.S).group(1))
    for c in params["submitSelectors"]:
        assert "," not in c["css"] and ":has-text" not in c["css"]



@needs_node
def test_js_status_finds_tracking_in_input_value(tmp_path):
    from tests.test_asap_match_job import real_rows

    rows = real_rows("GR261129000001", ["YT0000000000003"], "", state="입고대기", kr=(), in_input=True)
    bundles = [{"bundle_id": 4, "bundle_no": "261129-1", "request_no": "", "tracking_nos": ["YT0000000000003"]}]
    out = run_status_js(tmp_path, {"YT0000000000003": {"rows": rows}}, bundles=bundles)
    first = out["bundles"][0]
    assert first["found"] is True and first["state_text"] == "입고대기" and first["request_nos"] == ["GR261129000001"]


def run_history_js(tmp_path, scenario: dict, tracking: list[str], attempts: int = 1) -> dict:
    code = asap_jobs.history_script(tracking, attempts=attempts, wait_ms=10)
    first, decl, rest = code.split("\n", 2)
    script = "\n".join([first, decl]) + "\n" + FAKE_PAGE_JS.replace("__SCENARIO__", json.dumps(scenario, ensure_ascii=False)) + "\n" + rest
    path = tmp_path / "history.mjs"
    path.write_text(script, encoding="utf-8")
    proc = subprocess.run([NODE, str(path)], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


@needs_node
def test_js_history_finds_tracking_in_input_value(tmp_path):
    from tests.test_asap_match_job import real_rows

    rows = real_rows("GR261129932939", TRACKING, "", state="입고대기", kr=(), in_input=True)
    scenario = {t: {"rows": rows} for t in TRACKING}
    out = run_history_js(tmp_path, scenario, TRACKING)
    assert out == {"stage": "searched", "found": TRACKING, "none": [], "request_nos": ["GR261129932939"]}


@needs_node
def test_js_history_retries_until_registered(tmp_path):
    from tests.test_asap_match_job import real_rows

    rows = real_rows("GR261129932939", TRACKING, "", state="입고대기", kr=(), in_input=True)
    # 처음에는 빈 목록, 다시 찾으면 등록돼 있다
    scenario = {t: {"rows": [], "then": {"rows": rows}} for t in TRACKING}
    assert run_history_js(tmp_path, scenario, TRACKING, attempts=1)["found"] == []
    out = run_history_js(tmp_path, scenario, TRACKING, attempts=3)
    assert out["found"] == TRACKING and out["none"] == []


@needs_node
def test_js_history_not_found_after_all_attempts(tmp_path):
    out = run_history_js(tmp_path, {t: {"rows": []} for t in TRACKING}, TRACKING, attempts=3)
    assert out == {"stage": "searched", "found": [], "none": TRACKING, "request_nos": []}


def test_after_submit_search_retries():
    def params(code):
        return json.loads(re.search(r"const P = (\{.*?\});?\n", code, re.S).group(1))

    code = asap_jobs.history_script(TRACKING, attempts=asap_jobs.AFTER_SUBMIT_ATTEMPTS, wait_ms=asap_jobs.AFTER_SUBMIT_WAIT_MS)
    assert params(code)["attempts"] >= 3 and params(code)["waitMs"] >= 2000
    assert params(asap_jobs.history_script(TRACKING))["attempts"] == 1
