"""연결기 작업 asap_match(이미 신청한 주문 찾기, 읽기만) 테스트. 실제 Aside·에이셉에는 접속하지 않는다.

- 가짜 aside(test_asap_jobs의 fake)로 결과 처리를 본다. 찾을 주문은 가짜 서버(MatchApi)가 준다.
- 읽는 브라우저 코드는 가짜 page로 node에서 직접 돌려 본다(node가 없으면 건너뜀).
"""

import io
import json
import os
import subprocess
import urllib.error
from datetime import date

import pytest

from tests.test_asap_jobs import NODE, agent, asap_jobs, fake  # noqa: F401  (fake는 fixture)
from tests.test_asap_status_job import FAKE_PAGE_JS

GR1 = "GR0000000001"
GR2 = "GR0000000002"
ORDERS = [
    {"order_id": 11, "tracking_no": "SF0000000000001"},
    {"order_id": 12, "tracking_no": "SF0000000000001"},  # 같은 운송장 주문 둘(한 번만 찾는다)
    {"order_id": 13, "tracking_no": "JT0000000000002"},
    {"order_id": 14, "tracking_no": "YT0000000000003"},
]


def match_job():
    return {"id": 9, "kind": "asap_match", "bundle_id": None, "payload": {}, "aside_profile": "profile-1"}


class MatchApi:
    def __init__(self, orders=None, error: int | None = None):
        self.jobs = [match_job()]
        self.orders = ORDERS if orders is None else orders
        self.error = error
        self.sent = []
        self.gets = []

    def json(self, method, path, body=None):
        if path == "/api/agent/jobs/claim":
            return {"job": self.jobs.pop(0) if self.jobs else None}
        if method == "GET":
            self.gets.append(path)
            if self.error:
                raise urllib.error.HTTPError(path, self.error, "x", {}, io.BytesIO(b"{}"))
            return {"orders": self.orders}
        self.sent.append((path, body))
        return {"accepted": True}


def run(fake, scenario: dict, **api_kw) -> dict:
    # fake fixture가 FAKE_ASIDE_SCENARIO 환경 변수를 정해 둔다
    with open(os.environ["FAKE_ASIDE_SCENARIO"], "w", encoding="utf-8") as f:
        json.dump(scenario, f)
    api = MatchApi(**api_kw)
    assert agent.serve_once(api, asap_jobs.HANDLERS, fake.bin) is True
    path, body = api.sent[-1]
    assert path == "/api/agent/jobs/9/result"
    assert api.gets in ([], ["/api/agent/asap/match/orders?job=9"])
    return body


def found(tracking, gr=GR1, **kw):
    base = {"tracking": tracking, "found": True, "request_nos": [gr], "state_text": "출고완료", "ship_date": "2026-11-07",
            "kr_carrier": "CJ대한통운", "kr_tracking_nos": ["000000000001"]}
    base.update(kw)
    return base


# ---------------------------------------------------------------- 가짜 aside


def test_match_handler_registered():
    assert "asap_match" in asap_jobs.HANDLERS


def test_found_and_not_found(fake):
    read = {"stage": "read", "results": [
        found("SF0000000000001"),
        {"tracking": "JT0000000000002", "found": False},
        {"tracking": "YT0000000000003", "found": False},
    ]}
    body = run(fake, {"match": [read]})
    assert body["status"] == "done"
    assert fake.steps() == ["match"]
    r = body["result"]
    assert r["found"] == [{
        "order_ids": [11, 12], "tracking_no": "SF0000000000001", "request_no": GR1, "state_text": "출고완료",
        "ship_date": "2026-11-07", "kr_carrier": "CJ대한통운", "kr_tracking_nos": ["000000000001"],
    }]
    assert r["none"] == [13, 14] and r["unknown"] == [] and r["ambiguous"] == []
    assert "신청서 1개" in body["message"] and "주문 2건" in body["message"]
    # 같은 운송장은 한 번만 찾는다
    code = fake.calls()[0]["code"]
    assert code.count("value=SF0000000000001") == 1


def test_multiple_requests(fake):
    read = {"stage": "read", "results": [
        found("SF0000000000001", GR1),
        found("JT0000000000002", GR2, state_text="입고완료", ship_date="", kr_tracking_nos=[]),
        {"tracking": "YT0000000000003", "found": False},
    ]}
    body = run(fake, {"match": [read]})
    assert [f["request_no"] for f in body["result"]["found"]] == [GR1, GR2]
    assert "신청서 2개" in body["message"]


def test_unclear_results_are_not_guessed(fake):
    read = {"stage": "read", "results": [
        found("SF0000000000001", request_nos=[GR1, GR2]),  # 신청서가 여럿 → 사람이 본다
        {"tracking": "JT0000000000002", "found": None},  # 판단 못 함 → 다음에 다시
        found("ZZ0000000000009"),  # 묻지 않은 번호는 버린다
        found("YT0000000000003", ship_date="11/07", kr_tracking_nos=["abc", "000000000002"]),
    ]}
    body = run(fake, {"match": [read]})
    r = body["result"]
    assert r["ambiguous"] == [11, 12] and r["unknown"] == [13]
    assert [f["tracking_no"] for f in r["found"]] == ["YT0000000000003"]
    assert r["found"][0]["ship_date"] == "" and r["found"][0]["kr_tracking_nos"] == ["000000000002"]


def test_missing_results_are_unknown(fake):
    body = run(fake, {"match": [{"stage": "read", "results": [found("SF0000000000001")]}]})
    assert sorted(body["result"]["unknown"]) == [13, 14]


@pytest.mark.parametrize("stage", ["login", "security"])
def test_login_stops_with_need_admin(fake, stage):
    body = run(fake, {"match": [{"stage": stage}]})
    assert body["status"] == "failed"
    assert body["result"]["need_admin"] is True
    assert "found" not in body["result"]


def test_form_changed_and_errors(fake):
    assert run(fake, {"match": [{"stage": "search_form_mismatch", "reason": "find"}]})["status"] == "failed"
    assert run(fake, {"match": [{"stage": "list_missing"}]})["status"] == "failed"
    assert run(fake, {"match": [{"repl_error": "TypeError: x"}]})["status"] == "failed"


def test_nothing_to_find(fake):
    body = run(fake, {}, orders=[])
    assert body["status"] == "done" and body["result"]["found"] == []
    assert fake.steps() == []


def test_server_error_stops(fake):
    body = run(fake, {}, error=409)
    assert body["status"] == "failed" and fake.steps() == []


def test_match_script_only_reads():
    code = asap_jobs.match_script(["SF0000000000001"], today=date(2026, 11, 27))
    for forbidden in ("click(", ".fill(", ".press(", ".check(", ".uncheck(", "setInputFiles", "accept()"):
        assert forbidden not in code
    assert "// step: match" in code
    assert "find=it_local_invoice&value=SF0000000000001&sdate=2025-11-27&edate=2026-11-27" in code


# ---------------------------------------------------------------- 읽는 코드(node, 가짜 page)


def run_match_js(tmp_path, scenario: dict, tracking: list[str]) -> dict:
    code = asap_jobs.match_script(tracking)
    first, decl, rest = code.split("\n", 2)
    script = "\n".join([first, decl]) + "\n" + FAKE_PAGE_JS.replace("__SCENARIO__", json.dumps(scenario, ensure_ascii=False)) + "\n" + rest
    path = tmp_path / "match.mjs"
    path.write_text(script, encoding="utf-8")
    proc = subprocess.run([NODE, str(path)], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


needs_node = pytest.mark.skipif(NODE is None, reason="node가 없어요")


@needs_node
def test_js_reads_request_state_and_ship_date(tmp_path):
    rows = [
        f"[배송대행] {GR1} 출고완료 출고일 2026.11.08 CJ대한통운 000000000001",
        "IT0001 golf bag SF0000000000001(已验11.8大件2) 입고완료",
    ]
    out = run_match_js(tmp_path, {"SF0000000000001": {"rows": rows}, "YT0000000000003": {"rows": []}},
                       ["SF0000000000001", "YT0000000000003"])
    assert out["stage"] == "read"
    first, second = out["results"]
    assert first["found"] is True and first["request_nos"] == [GR1]
    assert first["state_text"] == "출고완료" and first["ship_date"] == "2026-11-08"
    assert first["kr_carrier"] == "CJ대한통운" and first["kr_tracking_nos"] == ["000000000001"]
    assert second == {"tracking": "YT0000000000003", "found": False}


@needs_node
def test_js_rows_without_the_number_are_unknown(tmp_path):
    out = run_match_js(tmp_path, {"SF0000000000001": {"rows": [f"[배송대행] {GR1} 출고완료"]}}, ["SF0000000000001"])
    assert out["results"][0] == {"tracking": "SF0000000000001", "found": None}


@needs_node
def test_js_login_and_form_changed(tmp_path):
    out = run_match_js(tmp_path, {"SF0000000000001": {"find": "or_gr_code"}}, ["SF0000000000001"])
    assert out == {"stage": "search_form_mismatch", "reason": "find"}
    out = run_match_js(tmp_path, {"SF0000000000001": {"tbody": False}}, ["SF0000000000001"])
    assert out == {"stage": "list_missing"}


@needs_node
def test_js_stage_word_with_spaces(tmp_path):
    rows = [f"[배송대행] {GR1} 미트레킹 입고대기 SF0000000000001"]
    out = run_match_js(tmp_path, {"SF0000000000001": {"rows": rows}}, ["SF0000000000001"])
    first = out["results"][0]
    assert first["state_text"] == "미트레킹 입고대기" and first["ship_date"] == "" and first["kr_tracking_nos"] == []
