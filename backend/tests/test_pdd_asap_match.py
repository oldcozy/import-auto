"""이미 에이셉에 신청한 주문 찾기(docs/tasks/asap-match.md pdd 몫).

- 가져오기 뒤 찾아볼 주문이 있으면 asap_match를 한 번만 줄 세운다(진행 중이면 그것을 쓴다).
- 에이셉에 신청한 묶음(applied 이후)에 든 주문은 '묶음 안 됨'·'영문 이름·품목 확인' 건수·거르기와 홈 할 일에서 빠진다.
- 카드에 '신청함(GR…)'·'받음'을 보일 값을 준다.
- 찾아보지 않은 주문이 있으면 '상자에 모아 보낼까요?'를 보내지 않는다.
"""

import json
from datetime import datetime
from decimal import Decimal

import pytest

from app import models, notify
from app.agent import routes as agent_routes
from app.db import SessionLocal
from app.pdd import common
from app.pdd.todo import pdd_todo
from tests.test_pdd_pick import AGENT, set_profile

CHECKED = datetime(2026, 11, 29, 9, 0)


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(notify, "notify", lambda session, user, title, body="", url="/": out.append(title) or 1)
    monkeypatch.setattr(notify, "notify_admins", lambda *a, **k: 0)
    return out


@pytest.fixture
def ready(logged_in):
    set_profile()
    logged_in.get("/api/agent/ping", headers=AGENT)
    yield logged_in
    agent_routes._last_seen.clear()


def owner_id() -> int:
    with SessionLocal() as s:
        return s.query(models.User).filter_by(username="mom").one().id


def add_order(tracking="", ai=False, bundle_status=None, request_no="", checked=None) -> int:
    """가짜 주문. bundle_status를 주면 그 상태의 묶음에 넣는다(asap 담당이 넣은 상황)."""
    with SessionLocal() as s:
        oid = s.query(models.User).filter_by(username="mom").one().id
        o = models.Order(owner_id=oid, status="paid", source="import", tracking_no=tracking, asap_checked_at=checked)
        o.items.append(models.OrderItem(title="시험 물건", unit_price_cny=Decimal("10"), qty=1,
                                        ai_filled=json.dumps(["name_en"]) if ai else "[]"))
        if bundle_status:
            b = models.Bundle(owner_id=oid, bundle_no=f"B-{bundle_status}-{tracking}", status=bundle_status,
                              asap_request_no=request_no, found_in_asap=bool(request_no))
            s.add(b)
            s.flush()
            o.bundle_id = b.id
        s.add(o)
        s.commit()
        return o.id


def match_jobs() -> list[tuple[int, str, dict]]:
    with SessionLocal() as s:
        return [(j.owner_id, j.status, json.loads(j.payload))
                for j in s.query(models.Job).filter_by(kind=common.ASAP_MATCH_KIND)]


def claim_import(client) -> dict:
    job = client.post("/api/agent/jobs/claim", json={"kinds": ["pdd_import"]}, headers=AGENT).json()["job"]
    assert job is not None
    return job


def finish_import(client, job, status="done", result=None):
    r = client.post(f"/api/agent/jobs/{job['id']}/result", json={"status": status, "result": result or {}},
                    headers=AGENT)
    assert r.status_code == 200, r.text


def pdd_order(no, tracking):
    return {"order_no": no, "state": "paid", "tracking_no": tracking, "delivery_status": "已签收",
            "items": [{"title": "包 시험", "qty": 1, "unit_price_cny": "50"}]}


# ---------------------------------------------------------------- 가져오기 뒤 줄 세우기


def test_import_with_new_orders_queues_asap_match_once(ready, sent):
    for n in range(2):
        ready.post("/api/pdd/import")
        job = claim_import(ready)
        r = ready.post(f"/api/agent/pdd/import/{job['id']}", headers=AGENT,
                       json={"orders": [pdd_order(f"261101-00000000000{n}", f"SF000000000{n}")]})
        assert r.json()["created"] == 1
        finish_import(ready, job, result={"stage": "imported", **r.json()})
    # 두 번 가져와도 진행 중인 찾기 하나
    assert match_jobs() == [(owner_id(), "queued", {})]
    assert "상자에 모아 보낼까요?" not in sent  # 이미 신청한 것일 수 있어 찾기 전에는 묻지 않는다


def test_asap_match_whenever_unchecked_left_even_if_nothing_new(ready, sent):
    # 새것이 없어도(created 0) 찾아보지 않은 주문이 남아 있으면 줄 세운다(2026-11-29 실제: 24건이 남았던 문제)
    add_order(tracking="SF0000000001")
    ready.post("/api/pdd/import")
    finish_import(ready, claim_import(ready), result={"stage": "imported", "created": 0, "tracking_new": 0})
    assert match_jobs() == [(owner_id(), "queued", {})]

    with SessionLocal() as s:
        for o in s.query(models.Order):
            o.asap_checked_at = CHECKED
        s.query(models.Job).filter(models.Job.status == "queued").delete()
        s.commit()
    ready.post("/api/pdd/import")
    finish_import(ready, claim_import(ready), result={"stage": "imported", "created": 1, "tracking_new": 1})
    assert match_jobs() == []  # 모두 찾아봤으면 줄 세우지 않는다
    assert "상자에 모아 보낼까요?" in sent


def test_failed_import_does_not_queue(ready, sent):
    add_order(tracking="SF0000000001")
    ready.post("/api/pdd/import")
    finish_import(ready, claim_import(ready), status="failed", result={"need_admin": True, "created": 1})
    assert match_jobs() == []


# ---------------------------------------------------------------- 구매 목록 건수·거르기·배지


def test_applied_orders_leave_counts_and_filters(logged_in):
    draft = add_order(tracking="SF0000000001", ai=True, bundle_status="draft")
    loose = add_order(tracking="SF0000000002", ai=True, checked=CHECKED)  # 에이셉에서 못 찾음
    applied = {st: add_order(tracking=f"SF00000001{i}", ai=True, bundle_status=st, request_no=f"GR00{i}")
               for i, st in enumerate(common.APPLIED_STATUSES)}

    counts = logged_in.get("/api/orders/counts").json()
    assert counts["all"] == 2 + len(applied)
    # 영문 이름·품목이 빈 주문: 신청한 묶음은 빠진다
    assert counts["missing"] == 2 and counts["unbundled"] == 1
    missing = {o["id"] for o in logged_in.get("/api/orders", params={"missing": "fields"}).json()}
    unbundled = {o["id"] for o in logged_in.get("/api/orders", params={"unbundled": "true"}).json()}
    assert missing == {draft, loose} and unbundled == {loose}

    cards = {o["id"]: o for o in logged_in.get("/api/orders").json()}
    assert (cards[draft]["applied"], cards[draft]["bundle_status"]) == (False, "draft")
    assert (cards[loose]["applied"], cards[loose]["bundle_status"], cards[loose]["asap_request_no"]) == (False, None, "")
    got = cards[applied["shipped"]]
    assert (got["applied"], got["bundle_status"], got["asap_request_no"]) == (True, "shipped", "GR004")
    assert cards[applied["received"]]["bundle_status"] == "received"


def test_home_todo_skips_applied_orders(user):
    add_order(tracking="SF0000000001", ai=True, bundle_status="applied", request_no="GR001")
    add_order(tracking="SF0000000002", ai=True, bundle_status="received", request_no="GR002")
    with SessionLocal() as s:
        assert pdd_todo(s, s.get(models.User, owner_id())) == []
    add_order(tracking="SF0000000003", ai=True)  # 아직 에이셉에서 찾기 전: 알리지 않는다
    with SessionLocal() as s:
        assert pdd_todo(s, s.get(models.User, owner_id())) == []
    add_order(tracking="SF0000000004", checked=CHECKED)
    with SessionLocal() as s:
        titles = [i["title"] for i in pdd_todo(s, s.get(models.User, owner_id()))]
    assert titles == ["영문 이름·품목이 빈 물건 1개"]
