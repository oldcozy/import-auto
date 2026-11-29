"""운송장 자동 가져오기(docs/tasks/delivery-tracking.md pdd 몫): 정해진 시각에 대상 계정만 줄 세우기, 중복 없음, 알림."""

from datetime import datetime
from decimal import Decimal

import pytest

from app import models, notify, schedule
from app.agent import jobs
from app.agent import routes as agent_routes
from app.db import SessionLocal
from app.pdd import imports
from tests.conftest import make_user
from tests.test_pdd_pick import AGENT, set_profile


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(notify, "notify", lambda session, user, title, body="", url="/": out.append(
        {"user": user, "title": title, "body": body, "url": url}) or 1)
    monkeypatch.setattr(notify, "notify_admins", lambda *a, **k: 0)
    return out


def add_order(username, status="paid", tracking="", bundle=False):
    with SessionLocal() as s:
        owner = s.query(models.User).filter_by(username=username).one()
        o = models.Order(owner_id=owner.id, status=status, tracking_no=tracking)
        o.items.append(models.OrderItem(title="x", unit_price_cny=Decimal("1"), qty=1))
        if bundle:
            b = models.Bundle(owner_id=owner.id, bundle_no=f"B-{owner.id}-{tracking or 'x'}")
            s.add(b)
            s.flush()
            o.bundle_id = b.id
        s.add(o)
        s.commit()
        return o.id


def import_jobs():
    with SessionLocal() as s:
        return [(j.owner_id, j.status, jobs.loads(j.payload).get("auto")) for j in
                s.query(models.Job).filter_by(kind="pdd_import").order_by(models.Job.id)]


def uid(username):
    with SessionLocal() as s:
        return s.query(models.User).filter_by(username=username).one().id


def test_registered_with_three_times():
    times, fn = schedule._tasks[imports.AUTO_NAME]
    assert times == ["08:00", "12:30", "19:00"] and fn is imports.auto_import


def test_queues_only_accounts_with_undelivered_paid_orders(user):
    for name in ("a", "b", "c", "d", "e"):
        make_user(name)
    set_profile("mom")
    set_profile("a", "p-a")
    set_profile("b", "p-b")
    set_profile("c", "p-c")
    set_profile("e", "p-e")
    add_order("mom")  # 대상
    add_order("a", tracking="SF0000000001")  # 운송장 있고 배송 중 → 대상(배송 상태를 갱신)
    add_order("b", status="approved")  # 결제 전
    add_order("c", status="needs_check")  # 결제 확인 필요
    add_order("d")  # 프로필 없음 → 건너뜀
    add_order("e")  # 대상
    add_order("e")  # 같은 계정 두 건이어도 작업 하나
    with SessionLocal() as s:
        queued = imports.auto_import(s)
        s.commit()
    assert queued == sorted([uid("mom"), uid("a"), uid("e")])
    assert import_jobs() == [(uid("mom"), "queued", True), (uid("a"), "queued", True), (uid("e"), "queued", True)]


def test_no_duplicate_when_running_and_runs_via_schedule(user):
    set_profile("mom")
    add_order("mom")
    with SessionLocal() as s:
        imports.auto_import(s)
        s.commit()
        assert imports.auto_import(s) == []  # 진행 중이면 새로 만들지 않음
        s.commit()
    assert len(import_jobs()) == 1
    # 공용 schedule.tick이 정해진 시각에 부른다(같은 시각은 한 번)
    schedule.reset_for_tests()
    with SessionLocal() as s:
        s.query(models.Job).delete()
        s.commit()
        assert imports.AUTO_NAME in schedule.tick(s, datetime(2026, 11, 28, 12, 31))
        assert imports.AUTO_NAME not in schedule.tick(s, datetime(2026, 11, 28, 12, 40))
    assert len(import_jobs()) == 1
    schedule.reset_for_tests()


def test_next_auto_at():
    assert imports.next_auto_at(datetime(2026, 11, 28, 7, 0)) == "2026-11-28T08:00:00"
    assert imports.next_auto_at(datetime(2026, 11, 28, 8, 0)) == "2026-11-28T12:30:00"
    assert imports.next_auto_at(datetime(2026, 11, 28, 19, 5)) == "2026-11-29T08:00:00"


def run_import_job(client, result):
    job = client.post("/api/agent/jobs/claim", json={"kinds": ["pdd_import"]}, headers=AGENT).json()["job"]
    r = client.post(f"/api/agent/jobs/{job['id']}/result", json={"status": "done", "result": result}, headers=AGENT)
    assert r.status_code == 200
    return job


def test_notifications_new_tracking_and_bundle_suggestion(logged_in, sent):
    set_profile("mom")
    order_id = add_order("mom")
    with SessionLocal() as s:
        imports.auto_import(s)
        s.commit()
    # 연결기가 운송장을 채웠다고 치고(합치기는 receive_import에서), 결과를 보낸다.
    # 에이셉 신청 내역에서 이미 찾아본 주문이어야 '상자에 넣어 보낼까요?'를 보낸다(test_pdd_asap_match.py)
    with SessionLocal() as s:
        o = s.get(models.Order, order_id)
        o.tracking_no = "SF0000000009"
        o.asap_checked_at = datetime(2026, 11, 29, 9, 0)
        s.commit()
    run_import_job(logged_in, {"stage": "imported", "created": 0, "tracking_new": 1})
    titles = [x["title"] for x in sent]
    assert titles == ["트래킹 넘버 1건이 들어왔어요", "상자에 넣어 보낼까요?"]
    assert sent[1]["url"] == "/bundles"


def test_no_bundle_suggestion_when_some_still_missing(logged_in, sent):
    set_profile("mom")
    add_order("mom", tracking="SF0000000009")
    add_order("mom")  # 아직 운송장 없음
    with SessionLocal() as s:
        imports.auto_import(s)
        s.commit()
    run_import_job(logged_in, {"stage": "imported", "created": 0, "tracking_new": 1})
    assert [x["title"] for x in sent] == ["트래킹 넘버 1건이 들어왔어요"]


def test_auto_import_with_nothing_new_is_quiet(logged_in, sent):
    set_profile("mom")
    add_order("mom")
    with SessionLocal() as s:
        imports.auto_import(s)
        s.commit()
    run_import_job(logged_in, {"stage": "imported", "created": 0, "tracking_new": 0})
    assert sent == []
    # 사람이 누른 가져오기는 새것이 없어도 끝났다고 알린다
    logged_in.get("/api/agent/ping", headers=AGENT)
    logged_in.post("/api/pdd/import")
    run_import_job(logged_in, {"stage": "imported", "created": 0, "tracking_new": 0})
    assert [x["title"] for x in sent] == ["가져오기가 끝났어요"]
    agent_routes._last_seen.clear()


def test_state_shows_last_and_next(logged_in, sent):
    set_profile("mom")
    state = logged_in.get("/api/pdd/import").json()
    assert state["last_synced_at"] is None and state["next_auto_at"] and state["auto_times"] == imports.AUTO_TIMES
    add_order("mom")
    with SessionLocal() as s:
        imports.auto_import(s)
        s.commit()
    run_import_job(logged_in, {"stage": "imported", "created": 0, "tracking_new": 0})
    assert logged_in.get("/api/pdd/import").json()["last_synced_at"]
