"""고르기 화면의 산 물건·금액 알림(spend)·고르기로 되돌리기, 그리고 '결제 작업을 만들 길이 없다'(docs/REVIEW.md 1-1).

결제는 사람이 핀둬둬 앱에서 한다(2026-11-30 사용자). 루다가 Aside로 Pay Now를 누르던 옛 [결제하기]는 2026-12-02에 지웠다.
옛 흐름이 DB에 남긴 주문서(approved·paying·needs_check·failed)와 pdd_pay 작업이 있어도 화면이 깨지지 않아야 한다.
"""

from decimal import Decimal

import pytest

from app import models
from app.agent import jobs
from app.agent import routes as agent_routes
from app.db import SessionLocal
from app.main import app
from app.pdd import common
from tests.conftest import login, make_user
from tests.test_pdd_pick import AGENT, goods, set_profile


@pytest.fixture
def ready(logged_in, monkeypatch):
    monkeypatch.setattr(common, "usd_per_cny", lambda: Decimal("1"))  # 계산을 쉽게: 1위안 = 1달러
    set_profile()
    logged_in.get("/api/agent/ping", headers=AGENT)
    yield logged_in
    agent_routes._last_seen.clear()


def picked(client, cands) -> dict:
    r = client.post("/api/picks", json={"prompt": "티셔츠", "max_count": 10})
    assert r.status_code == 201, r.text
    job = client.post("/api/agent/jobs/claim", json={"kinds": ["pdd_pick"]}, headers=AGENT).json()["job"]
    client.post(f"/api/agent/jobs/{job['id']}/result", json={"status": "done", "result": {"candidates": cands}},
                headers=AGENT)
    return client.get("/api/picks/current").json()["pick"]


def old_order(client, status="failed", pay_job_status=None) -> tuple[dict, int]:
    """옛 [결제하기]가 남긴 주문서 하나(고르기 후보와 이어짐). pay_job_status를 주면 옛 pdd_pay 작업도 남긴다."""
    pick = picked(client, [goods(1, price_cny="12.5")])
    with SessionLocal() as s:
        cand = s.get(models.Candidate, pick["candidates"][0]["id"])
        order = models.Order(owner_id=cand.owner_id, purpose="personal", source="pick", status=status,
                             approved_total_cny=Decimal("12.5"), approved_at=jobs.now(), note="고르기에서 승인")
        order.items.append(models.OrderItem(title=cand.title, unit_price_cny=Decimal("12.5"), qty=1, url=cand.url))
        s.add(order)
        s.flush()
        cand.status, cand.order_id, cand.chosen_option = "ordered", order.id, "흰색 / L"
        if pay_job_status:
            s.add(models.Job(owner_id=cand.owner_id, kind="pdd_pay", status=pay_job_status,
                             payload=f'{{"order_id": {order.id}, "pay": true, "url": "{cand.url}"}}'))
        s.commit()
        return pick, order.id


def order_of(order_id):
    with SessionLocal() as s:
        return s.get(models.Order, order_id)


# ---------------------------------------------------------------- 결제 작업을 만들 길이 없다


def test_no_pay_routes():
    paths = set(app.openapi()["paths"])
    assert not [p for p in paths if "checkout" in p or "retry-pay" in p or "/pay/" in p or p.endswith("/pay")]
    assert "/api/orders/{order_id}/back-to-pick" in paths


def test_old_pay_endpoints_are_gone(ready):
    pick, order_id = old_order(ready, "failed")
    c = pick["candidates"][0]
    r = ready.post(f"/api/picks/{pick['id']}/checkout",
                   json={"candidate_ids": [c["id"]], "options": {str(c["id"]): "흰색 / L"}, "qtys": {}})
    assert r.status_code == 404
    assert ready.post(f"/api/orders/{order_id}/retry-pay").status_code == 404
    assert ready.post("/api/agent/pdd/pay/1/start", headers=AGENT).status_code == 404
    with SessionLocal() as s:
        assert s.query(models.Job).filter_by(kind="pdd_pay").count() == 0
    assert order_of(order_id).status == "failed" and order_of(order_id).pay_attempted_at is None


def test_no_pay_kind_on_server():
    assert "pdd_pay" not in jobs.known_kinds()
    from app.pdd import pick

    assert not hasattr(pick, "PAY_KIND")


def test_old_pay_job_result_changes_nothing(ready):
    """줄에 남은 옛 pdd_pay 작업을 옛 연결기가 가져가 결과를 보내도 주문서는 바뀌지 않는다(받는 쪽이 없다)."""
    _, order_id = old_order(ready, "approved", pay_job_status="queued")
    job = ready.post("/api/agent/jobs/claim", json={"kinds": ["pdd_pay"]}, headers=AGENT).json()["job"]
    assert job is not None
    r = ready.post(f"/api/agent/jobs/{job['id']}/result", headers=AGENT,
                   json={"status": "done", "result": {"stage": "paid", "order_no": "X1", "paid_total_cny": "12.5"}})
    assert r.status_code == 200
    o = order_of(order_id)
    assert o.status == "approved" and o.pdd_order_no == "" and o.paid_total_cny is None and o.pay_attempted_at is None


# ---------------------------------------------------------------- 옛 주문서가 남아 있어도 화면이 깨지지 않는다


@pytest.mark.parametrize("status", ["approved", "paying", "needs_check", "failed", "paid"])
def test_old_orders_still_show(ready, status):
    _, order_id = old_order(ready, status, pay_job_status="queued" if status == "approved" else "failed")
    state = ready.get("/api/picks/current").json()
    card = state["pick"]["orders"][0]
    assert card["order_id"] == order_id and card["status"] == status and card["approved_total_cny"] == "12.50"
    assert "pay_job" not in card and "can_retry" not in card
    assert card["can_back_to_pick"] is (status == "failed")
    assert "auto_pay" not in state["settings"]
    detail = ready.get(f"/api/orders/{order_id}").json()
    assert detail["can_back_to_pick"] is (status == "failed") and "can_retry_pay" not in detail
    assert ready.get("/api/orders").status_code == 200 and ready.get("/api/orders/counts").status_code == 200
    titles = [i["title"] for i in ready.get("/api/home").json()["items"]]
    assert not any("결제하는 중" in t for t in titles)
    assert ("결제됐는지 확인할 물건 1개" in titles) is (status == "needs_check")


LOCKED = "결제 진행 중이거나 결과 확인이 필요한 주문은 고칠 수 없어요"
EDIT_BODY = {"purpose": "personal", "items": [{"title": "바꿈", "unit_price_cny": "1", "qty": 1}]}


@pytest.mark.parametrize("status", ["approved", "paying", "needs_check"])
def test_old_unfinished_orders_stay_locked(ready, status):
    _, order_id = old_order(ready, status)
    r = ready.put(f"/api/orders/{order_id}", json=EDIT_BODY)
    assert r.status_code == 409 and r.json()["detail"] == LOCKED
    assert ready.delete(f"/api/orders/{order_id}").status_code == 409
    assert ready.get(f"/api/orders/{order_id}").json()["locked_reason"] == LOCKED
    assert {o["id"]: o for o in ready.get("/api/orders").json()}[order_id]["locked_reason"] == LOCKED
    assert ready.post(f"/api/orders/{order_id}/back-to-pick").status_code == 409  # 눌렀을 수 있는 주문은 되돌리지 않는다


def test_paid_failed_and_manual_orders_are_not_locked(ready):
    _, order_id = old_order(ready, "failed", pay_job_status="queued")  # 옛 작업이 줄에 남아 있어도 막지 않는다
    assert ready.get(f"/api/orders/{order_id}").json()["locked_reason"] == ""
    assert ready.put(f"/api/orders/{order_id}", json=EDIT_BODY).status_code == 200
    manual = ready.post("/api/orders", json=EDIT_BODY).json()
    assert manual["locked_reason"] == "" and manual["can_back_to_pick"] is False
    assert ready.delete(f"/api/orders/{manual['id']}").status_code == 204


# ---------------------------------------------------------------- 고르기로 되돌리기


def test_back_to_pick_returns_candidate_and_cancels_order(ready):
    _, order_id = old_order(ready, "failed")
    r = ready.post(f"/api/orders/{order_id}/back-to-pick")
    assert r.status_code == 200, r.text
    state = ready.get("/api/picks/current").json()["pick"]
    assert [c["status"] for c in state["candidates"]] == ["new"] and state["orders"] == []
    assert order_of(order_id).status == "cancelled"
    # 취소한 주문서는 구매 목록·건수에서 빠진다
    assert all(o["id"] != order_id for o in ready.get("/api/orders").json())
    assert ready.get("/api/orders/counts").json()["all"] == 0
    assert ready.post(f"/api/orders/{order_id}/back-to-pick").status_code == 409  # 두 번은 안 된다
    with SessionLocal() as s:
        assert s.query(models.Job).filter_by(kind="pdd_pay").count() == 0


def test_back_to_pick_only_own_failed_pick_orders(ready, client):
    _, order_id = old_order(ready, "failed")
    manual = ready.post("/api/orders", json=EDIT_BODY).json()
    assert ready.post(f"/api/orders/{manual['id']}/back-to-pick").status_code == 409
    with SessionLocal() as s:
        s.get(models.Order, order_id).status = "paid"
        s.commit()
    assert ready.post(f"/api/orders/{order_id}/back-to-pick").status_code == 409
    with SessionLocal() as s:
        s.get(models.Order, order_id).status = "failed"
        s.commit()
    make_user("me")
    client.cookies.clear()
    login(client, "me")
    assert client.post(f"/api/orders/{order_id}/back-to-pick").status_code == 404
    assert order_of(order_id).status == "failed"


# ---------------------------------------------------------------- 금액 알림(spend): 알리기만 하고 막지 않는다


def test_spend_counts_unsent_personal_orders(ready):
    r = ready.post("/api/orders", json={"purpose": "personal", "local_shipping_cny": "5",
                                        "items": [{"title": "a", "unit_price_cny": "140", "qty": 1}]})
    assert r.status_code == 201
    spend = ready.get("/api/picks/current").json()["spend"]
    assert spend == {"unsent_personal_cny": "145.00", "usd_per_cny": "1", "duty_free_usd": "150",
                     "krw_per_cny": str(common.krw_per_cny())}


def test_unsent_excludes_failed_business_and_applied_bundles(ready):
    made = []
    for purpose in ("personal", "personal", "personal", "business"):
        r = ready.post("/api/orders", json={"purpose": purpose, "items": [{"title": "a", "unit_price_cny": "10", "qty": 1}]})
        made.append(r.json()["id"])
    with SessionLocal() as s:
        owner = s.query(models.User).filter_by(username="mom").one()
        applied = models.Bundle(owner_id=owner.id, bundle_no="B-1", status="applied")
        draft = models.Bundle(owner_id=owner.id, bundle_no="B-2", status="draft")
        s.add_all([applied, draft])
        s.flush()
        s.get(models.Order, made[0]).bundle_id = applied.id  # 이미 신청함 → 뺌
        s.get(models.Order, made[1]).status = "failed"  # 멈춤 → 뺌
        s.get(models.Order, made[2]).bundle_id = draft.id  # 아직 → 넣음
        s.commit()
    spend = ready.get("/api/picks/current").json()["spend"]
    assert spend["unsent_personal_cny"] == "10.00"
    assert spend["duty_free_usd"] == "150"


def test_rates_fall_back_to_zero(monkeypatch):
    class Bad:
        usd_per_cny = "x"
        krw_per_cny = "y"

    monkeypatch.setattr(common, "app_settings", lambda: Bad())
    assert common.usd_per_cny() == 0 and common.krw_per_cny() == 0
