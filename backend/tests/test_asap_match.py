"""이미 에이셉에 신청한 주문 찾기(asap_match) 서버 쪽 테스트. 실제 Aside·에이셉에는 접속하지 않는다."""

import json
from datetime import datetime, timedelta

import pytest

from app import models
from app.agent import jobs
from app.asap import match, status
from app.db import SessionLocal
from tests.conftest import login, make_user
from tests.test_asap_bundles import add, make_order, new_bundle, setup_settings
from tests.test_asap_upload import AGENT, set_profile

GR1 = "GR0000000001"
GR2 = "GR0000000002"


@pytest.fixture
def ready(logged_in):
    set_profile()
    return logged_in


def enqueue() -> int:
    with SessionLocal() as s:
        user = s.query(models.User).filter_by(username="mom").one()
        job = jobs.enqueue(s, user, "asap_match", {})  # pdd가 가져오기 뒤에 하는 것과 같다
        s.commit()
        return job.id


def claim(client) -> dict:
    r = client.post("/api/agent/jobs/claim", json={"kinds": ["asap_match"]}, headers=AGENT)
    job = r.json()["job"]
    assert job is not None and job["kind"] == "asap_match"
    return job


def targets(client, job_id: int) -> list[dict]:
    r = client.get(f"/api/agent/asap/match/orders?job={job_id}", headers=AGENT)
    assert r.status_code == 200, r.text
    return r.json()["orders"]


def send(client, job_id: int, result: dict, status_: str = "done", message: str = ""):
    r = client.post(
        f"/api/agent/jobs/{job_id}/result",
        json={"status": status_, "result": result, "message": message},
        headers=AGENT,
    )
    assert r.status_code == 200, r.text


def found(order_ids, gr=GR1, **kw) -> dict:
    base = {"order_ids": order_ids, "tracking_no": "x", "request_no": gr, "state_text": "출고완료",
            "ship_date": (datetime.now() - timedelta(days=2)).date().isoformat(), "kr_carrier": "CJ대한통운",
            "kr_tracking_nos": ["000000000001"]}
    base.update(kw)
    return base


def result(found_=(), none=(), unknown=(), ambiguous=()) -> dict:
    return {"stage": "matched", "found": list(found_), "none": list(none), "unknown": list(unknown), "ambiguous": list(ambiguous)}


def order_row(order_id: int) -> models.Order:
    with SessionLocal() as s:
        return s.get(models.Order, order_id)


def bundle_rows() -> list[models.Bundle]:
    with SessionLocal() as s:
        return s.query(models.Bundle).order_by(models.Bundle.id).all()


def start(client) -> tuple[int, list[dict]]:
    enqueue()
    job = claim(client)
    return job["id"], targets(client, job["id"])


# ---------------------------------------------------------------- 대상


def test_targets_are_unbundled_personal_unchecked_orders(ready):
    client = ready
    a = make_order(pdd_order_no="A", tracking_no="SF0000000000001")
    make_order(pdd_order_no="B", tracking_no="")  # 운송장 없음
    c = make_order(pdd_order_no="C", tracking_no="SF0000000000003", purpose="business")  # 판매용도 찾는다
    make_order(pdd_order_no="D", tracking_no="SF0000000000004", asap_checked_at=datetime(2026, 11, 1))  # 확인함
    setup_settings(client)
    b = new_bundle(client)
    e = make_order(pdd_order_no="E", tracking_no="SF0000000000005")
    add(client, b["id"], e)  # 묶음 있음
    make_user("me")
    other = make_order(owner="me", pdd_order_no="F", tracking_no="SF0000000000006")  # 다른 사람

    job_id, orders = start(client)
    assert orders == [{"order_id": a, "tracking_no": "SF0000000000001"}, {"order_id": c, "tracking_no": "SF0000000000003"}]
    assert other not in [o["order_id"] for o in orders]
    # 같은 작업에서 다시 물으면 같은 목록, 작업 payload에 적혀 있다
    assert targets(client, job_id) == orders
    with SessionLocal() as s:
        assert json.loads(s.get(models.Job, job_id).payload) == {"order_ids": [a, c]}


def test_targets_need_running_match_job(ready):
    client = ready
    job_id = enqueue()
    assert client.get(f"/api/agent/asap/match/orders?job={job_id}", headers=AGENT).status_code == 409  # 아직 queued
    assert client.get(f"/api/agent/asap/match/orders?job={job_id}").status_code in (401, 403)  # 연결기 토큰 필요
    assert client.get("/api/agent/asap/match/orders?job=999", headers=AGENT).status_code == 404


# ---------------------------------------------------------------- 결과 반영


def test_found_order_becomes_found_bundle(ready):
    client = ready
    a = make_order(pdd_order_no="A", tracking_no="SF0000000000001")
    b = make_order(pdd_order_no="B", tracking_no="SF0000000000001")
    job_id, _ = start(client)
    send(client, job_id, result([found([a, b], state_text="입고완료", kr_tracking_nos=[], ship_date="")]))
    [bundle] = bundle_rows()
    assert bundle.found_in_asap is True
    assert bundle.bundle_no == GR1 and bundle.asap_request_no == GR1
    assert bundle.purpose == "personal" and bundle.status == "arrived"
    assert bundle.asap_state == "입고완료"
    assert order_row(a).bundle_id == bundle.id and order_row(b).bundle_id == bundle.id
    assert order_row(a).asap_checked_at is not None
    # 이후 하루 3번 상태 읽기가 따라간다
    assert status.is_applied(bundle.status) and bundle.status in status.TRACKED


def test_not_found_only_marks_checked(ready):
    client = ready
    a = make_order(pdd_order_no="A", tracking_no="SF0000000000001")
    job_id, _ = start(client)
    send(client, job_id, result(none=[a]))
    assert bundle_rows() == []
    row = order_row(a)
    assert row.bundle_id is None and row.asap_checked_at is not None
    # 다시 찾지 않는다
    with SessionLocal() as s:
        user = s.query(models.User).filter_by(username="mom").one()
        assert match.enqueue_if_needed(s, user) is None


def test_multiple_requests_make_separate_bundles(ready):
    client = ready
    a = make_order(pdd_order_no="A", tracking_no="SF0000000000001")
    b = make_order(pdd_order_no="B", tracking_no="SF0000000000002")
    c = make_order(pdd_order_no="C", tracking_no="SF0000000000003")
    job_id, _ = start(client)
    send(client, job_id, result([found([a], GR1), found([b], GR2, state_text="결제대기", kr_tracking_nos=[]), found([c], GR1)]))
    bundles = bundle_rows()
    assert [x.asap_request_no for x in bundles] == [GR1, GR2]
    assert [x.status for x in bundles] == ["shipped", "payment_wait"]
    assert order_row(a).bundle_id == order_row(c).bundle_id == bundles[0].id
    assert order_row(b).bundle_id == bundles[1].id
    assert bundles[0].shipped_at is not None and bundles[0].kr_tracking_no == "000000000001"


def test_old_shipment_goes_to_received(ready):
    client = ready
    a = make_order(pdd_order_no="A", tracking_no="SF0000000000001")
    b = make_order(pdd_order_no="B", tracking_no="SF0000000000002")
    c = make_order(pdd_order_no="C", tracking_no="SF0000000000003")
    old = (datetime.now() - timedelta(days=20)).date().isoformat()
    job_id, _ = start(client)
    send(client, job_id, result([
        found([a], GR1, ship_date=old),
        found([b], GR2, state_text="배송완료", ship_date=""),
        found([c], "GR0000000003", ship_date=""),  # 출고일을 모르면 '오는 중'으로 두고 사람이 [받았어요]
    ]))
    bundles = bundle_rows()
    assert [x.status for x in bundles] == ["received", "received", "shipped"]
    assert bundles[2].shipped_at is None
    assert bundles[0].shipped_at.date().isoformat() == old and bundles[0].received_at is not None
    # 배송내역 '받은 것'에 보인다
    data = client.get("/api/shipments").json()
    assert {s["asap_request_no"] for s in data["received"]} == {GR1, GR2}
    assert all(s["found_in_asap"] for s in data["received"])
    assert [s["asap_request_no"] for s in data["active"]] == ["GR0000000003"]


def test_attaches_to_existing_bundle_with_same_request(ready):
    client = ready
    a = make_order(pdd_order_no="A", tracking_no="SF0000000000001")
    with SessionLocal() as s:
        owner = s.query(models.User).filter_by(username="mom").one()
        existing = models.Bundle(owner_id=owner.id, bundle_no="261101-1", status="applied", asap_request_no=GR1)
        s.add(existing)
        s.commit()
        existing_id = existing.id
    job_id, _ = start(client)
    send(client, job_id, result([found([a], GR1)]))
    assert len(bundle_rows()) == 1
    assert order_row(a).bundle_id == existing_id


def test_business_order_found_is_checked_but_not_bundled(ready):
    client = ready
    a = make_order(pdd_order_no="A", tracking_no="SF0000000000001")
    b = make_order(pdd_order_no="B", tracking_no="SF0000000000002", purpose="business")
    job_id, _ = start(client)
    send(client, job_id, result([found([a, b], GR1)]), message="찾았어요.")
    [bundle] = bundle_rows()
    assert bundle.purpose == "personal"
    assert order_row(a).bundle_id == bundle.id
    assert order_row(b).bundle_id is None and order_row(b).asap_checked_at is not None
    with SessionLocal() as s:
        assert "판매용 주문 1건" in s.get(models.Job, job_id).message


def test_tells_ready_to_bundle_after_match(ready):
    from app import notify

    notify._sent_for_tests.clear()
    client = ready
    a = make_order(pdd_order_no="A", tracking_no="SF0000000000001")
    b = make_order(pdd_order_no="B", tracking_no="SF0000000000002")
    job_id, _ = start(client)
    send(client, job_id, result([found([a])], none=[b]))
    assert "상자에 모아 보낼까요?" in [n["title"] for n in notify._sent_for_tests]
    # 묶을 주문이 없으면 보내지 않는다
    notify._sent_for_tests.clear()
    c = make_order(pdd_order_no="C", tracking_no="SF0000000000003")
    job_id, _ = start(client)
    send(client, job_id, result([found([c], GR2)]))
    assert "상자에 모아 보낼까요?" in [n["title"] for n in notify._sent_for_tests]  # b가 남아 있다
    notify._sent_for_tests.clear()
    with SessionLocal() as s:
        s.get(models.Order, b).asap_checked_at = None
        s.commit()
    job_id, _ = start(client)
    send(client, job_id, result(unknown=[b]))
    assert notify._sent_for_tests == []


def test_home_todo_skips_orders_not_yet_matched(ready):
    client = ready
    make_order(pdd_order_no="A", tracking_no="SF0000000000001")  # 아직 찾아보지 않음
    make_order(pdd_order_no="B", tracking_no="SF0000000000002", asap_checked_at=datetime(2026, 11, 1))
    make_order(pdd_order_no="C", tracking_no="")  # 운송장 없음(찾을 수 없음)
    from app.asap import todo

    with SessionLocal() as s:
        user = s.query(models.User).filter_by(username="mom").one()
        titles = [i["title"] for i in todo.asap_todo(s, user)]
    assert "아직 안 보낸 물건 2개" in titles


def test_unknown_stays_unchecked_and_ambiguous_is_checked(ready):
    client = ready
    a = make_order(pdd_order_no="A", tracking_no="SF0000000000001")
    b = make_order(pdd_order_no="B", tracking_no="SF0000000000002")
    job_id, _ = start(client)
    send(client, job_id, result(unknown=[a], ambiguous=[b]))
    assert order_row(a).asap_checked_at is None
    assert order_row(b).asap_checked_at is not None and order_row(b).bundle_id is None
    assert bundle_rows() == []


def test_ignores_orders_outside_the_job(ready):
    client = ready
    a = make_order(pdd_order_no="A", tracking_no="SF0000000000001")
    job_id, _ = start(client)
    later = make_order(pdd_order_no="B", tracking_no="SF0000000000002")  # 작업 뒤에 생긴 주문
    make_user("me")
    other = make_order(owner="me", pdd_order_no="C", tracking_no="SF0000000000003")
    send(client, job_id, result([found([a, later, other]), {"request_no": "nope", "order_ids": [a]}], none=[later, other]))
    assert order_row(a).bundle_id is not None
    assert order_row(later).bundle_id is None and order_row(later).asap_checked_at is None
    assert order_row(other).bundle_id is None and order_row(other).asap_checked_at is None


def test_login_stop_changes_nothing(ready):
    client = ready
    a = make_order(pdd_order_no="A", tracking_no="SF0000000000001")
    job_id, _ = start(client)
    send(client, job_id, {"stage": "login", "need_admin": True, "found": [found([a])]}, status_="failed",
         message="에이셉 로그인이 풀려서 멈췄어요.")
    assert bundle_rows() == []
    assert order_row(a).asap_checked_at is None and order_row(a).bundle_id is None


def test_next_job_when_more_remain(ready, monkeypatch):
    client = ready
    monkeypatch.setattr(match, "MAX_PER_JOB", 1)
    a = make_order(pdd_order_no="A", tracking_no="SF0000000000001")
    b = make_order(pdd_order_no="B", tracking_no="SF0000000000002")
    job_id, orders = start(client)
    assert [o["order_id"] for o in orders] == [a]
    send(client, job_id, result(none=[a]))
    job2 = claim(client)
    assert [o["order_id"] for o in targets(client, job2["id"])] == [b]


# ---------------------------------------------------------------- 일정·다시 찾기


def test_scheduled_status_run_also_enqueues_match_once(ready):
    make_order(pdd_order_no="A", tracking_no="SF0000000000001")
    make_user("me")
    make_order(owner="me", pdd_order_no="B", tracking_no="SF0000000000002")  # 프로필 없음 → 건너뜀
    with SessionLocal() as s:
        status.run_scheduled(s)
        status.run_scheduled(s)  # 진행 중이면 새로 만들지 않는다
        s.commit()
        rows = s.query(models.Job).filter_by(kind="asap_match").all()
    assert len(rows) == 1 and json.loads(rows[0].payload) == {"auto": True}


def test_scheduled_run_skips_match_when_all_checked(ready):
    make_order(pdd_order_no="A", tracking_no="SF0000000000001", asap_checked_at=datetime(2026, 11, 1))
    with SessionLocal() as s:
        status.run_scheduled(s)
        s.commit()
        assert s.query(models.Job).filter_by(kind="asap_match").count() == 0


def test_retry_clears_checked_and_enqueues(ready):
    client = ready
    a = make_order(pdd_order_no="A", tracking_no="SF0000000000001", asap_checked_at=datetime(2026, 11, 1))
    b = make_order(pdd_order_no="B", tracking_no="SF0000000000002", asap_checked_at=datetime(2026, 11, 1))
    assert client.get("/api/asap/match").json()["unchecked_count"] == 0
    r = client.post("/api/asap/match/retry", json={"order_ids": [a]})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["unchecked_count"] == 1 and data["job"]["status"] == "queued"
    assert order_row(a).asap_checked_at is None and order_row(b).asap_checked_at is not None
    # 진행 중이면 같은 작업
    r = client.post("/api/asap/match/retry")
    assert r.json()["job"]["id"] == data["job"]["id"] and r.json()["unchecked_count"] == 2


def test_retry_needs_profile_and_orders(logged_in):
    client = logged_in
    assert client.post("/api/asap/match/retry").status_code == 400  # 프로필 없음
    set_profile()
    assert client.post("/api/asap/match/retry").status_code == 400  # 다시 찾을 주문 없음


def test_retry_only_own_orders(client):
    make_user("mom")
    make_user("me")
    set_profile("me")
    mine = make_order(owner="mom", pdd_order_no="A", tracking_no="SF0000000000001", asap_checked_at=datetime(2026, 11, 1))
    login(client, "me")
    assert client.post("/api/asap/match/retry", json={"order_ids": [mine]}).status_code == 400
    assert order_row(mine).asap_checked_at is not None


def test_status_from_rules():
    today = datetime(2026, 11, 29).date()
    assert match.status_from("", [], None, today) == "applied"
    assert match.status_from("미트레킹 입고대기", [], None, today) == "applied"
    assert match.status_from("", ["000000000001"], None, today) == "applied"  # 단계 글 없이 운송장만으로는 출고로 안 본다(2026-12-02)
    assert match.status_from("출고완료", [], datetime(2026, 11, 22).date(), today) == "shipped"  # 딱 7일
    assert match.status_from("출고완료", [], datetime(2026, 11, 21).date(), today) == "received"
    assert match.status_from("배송완료", [], None, today) == "received"


# ---------------------------------------------------------------- 출고일(2026-11-29 실제 실행에서 못 읽었던 것)


def test_real_ship_date_makes_received_with_that_date(ready):
    client = ready
    a = make_order(pdd_order_no="A", tracking_no="SF0000000000001")
    job_id, _ = start(client)
    send(client, job_id, result([found([a], "GR261107000002", ship_date="2026-11-09")]))
    [bundle] = bundle_rows()
    if datetime.now() - datetime(2026, 11, 9) > timedelta(days=7):
        assert bundle.status == "received"
    assert bundle.shipped_at == datetime(2026, 11, 9)


def test_unknown_ship_date_leaves_shipped_at_empty(ready):
    client = ready
    a = make_order(pdd_order_no="A", tracking_no="SF0000000000001")
    job_id, _ = start(client)
    send(client, job_id, result([found([a], GR1, ship_date="")]))
    [bundle] = bundle_rows()
    assert bundle.status == "shipped"
    assert bundle.shipped_at is None and bundle.arrived_at is None  # 지금 시각을 실제 날짜처럼 넣지 않는다
    assert client.get("/api/shipments").json()["active"][0]["shipped_at"] is None
    # '받았나요?'는 찾은 시각부터 7일 뒤
    with SessionLocal() as s:
        user = s.query(models.User).filter_by(username="mom").one()
        b = s.get(models.Bundle, bundle.id)
        assert status.receive_check_since(b) == b.created_at
        soon = [i["title"] for i in status.shipment_todo(s, user, b.created_at + timedelta(days=2))]
        later = [i["title"] for i in status.shipment_todo(s, user, b.created_at + timedelta(days=8))]
    assert "한국으로 오는 중인 상자 1개" in soon and "받았는지 확인할 상자 1개" in later


def test_status_read_sets_real_ship_date_only(ready):
    with SessionLocal() as s:
        owner = s.query(models.User).filter_by(username="mom").one()
        b = models.Bundle(owner_id=owner.id, bundle_no="261101-1", status="applied", asap_request_no=GR1,
                          applied_at=datetime(2026, 11, 1))
        s.add(b)
        s.flush()
        now = datetime(2026, 11, 20)
        assert status.apply_read(s, b, status.clean_read({"found": True, "state_text": "출고완료"}), now) == "shipped"
        assert b.shipped_at is None  # 출고일을 못 읽으면 비워 둔다
        assert status.receive_check_since(b) == datetime(2026, 11, 1)  # 앱에서 올린 묶음은 신청한 시각
        status.apply_read(s, b, status.clean_read({"found": True, "state_text": "출고완료", "ship_date": "2026-11-09"}), now)
        assert b.shipped_at == datetime(2026, 11, 9)
        status.apply_read(s, b, status.clean_read({"found": True, "state_text": "출고완료", "ship_date": "11/09"}), now)
        assert b.shipped_at == datetime(2026, 11, 9)  # 모양이 다르면 무시


# ---------------------------------------------------------------- 항구(2026-11-29 실제 확인: 수취인 칸에 항구가 나온다)


def test_found_bundle_port_becomes_basis_for_next_box(ready):
    client = ready
    setup_settings(client)
    a = make_order(pdd_order_no="A", tracking_no="SF0000000000001")
    job_id, _ = start(client)
    send(client, job_id, result([found([a], GR1, ship_date="2026-11-09", ship_method=31)]))
    [found_bundle] = bundle_rows()
    assert found_bundle.ship_method == 31
    # 새 상자의 자동 항구는 실제로 신청된 가장 최근 상자(찾은 상자 포함)의 반대
    box = new_bundle(client)
    detail = client.get(f"/api/bundles/{box['id']}").json()
    assert detail["effective_ship_method"] == 29 and detail["previous_ship_method_name"] == "평택해운"


def test_status_read_sets_port(ready):
    with SessionLocal() as s:
        owner = s.query(models.User).filter_by(username="mom").one()
        b = models.Bundle(owner_id=owner.id, bundle_no="261101-1", status="applied", asap_request_no=GR1)
        s.add(b)
        s.flush()
        status.apply_read(s, b, status.clean_read({"found": True, "state_text": "입고완료", "ship_method": 29}), datetime(2026, 11, 20))
        assert b.ship_method == 29
        status.apply_read(s, b, status.clean_read({"found": True, "state_text": "입고완료", "ship_method": 99}), datetime(2026, 11, 20))
        assert b.ship_method == 29  # 모르는 값은 무시
