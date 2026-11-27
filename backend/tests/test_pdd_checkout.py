"""승인(checkout) → 주문서 → pdd_pay 작업, Pay Now 직전 허락(start), 결과 처리, 개인용 150달러 제한."""

from decimal import Decimal

import pytest

from app import models
from app.agent import routes as agent_routes
from app.db import SessionLocal
from app.pdd import checkout as checkout_mod
from tests.conftest import login, make_user
from tests.test_pdd_pick import AGENT, goods, set_profile

pytestmark = pytest.mark.usefixtures("rate_one")


@pytest.fixture
def rate_one(monkeypatch):
    """계산을 쉽게: 1위안 = 1달러."""
    monkeypatch.setattr(checkout_mod, "usd_per_cny", lambda: Decimal("1"))


@pytest.fixture
def ready(logged_in):
    set_profile()
    logged_in.get("/api/agent/ping", headers=AGENT)
    yield logged_in
    agent_routes._last_seen.clear()


def settings(client, auto_pay=False, order="1000", day="5000", month="20000"):
    body = {"auto_pay": auto_pay, "confirm_auto_pay": auto_pay, "limit_per_order_cny": order,
            "limit_per_day_cny": day, "limit_per_month_cny": month}
    r = client.put("/api/pdd/settings", json=body)
    assert r.status_code == 200, r.text


def picked(client, cands, purpose="personal") -> dict:
    r = client.post("/api/picks", json={"prompt": "티셔츠", "max_count": 10, "purpose": purpose})
    assert r.status_code == 201, r.text
    job = client.post("/api/agent/jobs/claim", json={"kinds": ["pdd_pick"]}, headers=AGENT).json()["job"]
    client.post(f"/api/agent/jobs/{job['id']}/result", json={"status": "done", "result": {"candidates": cands}},
                headers=AGENT)
    return client.get("/api/picks/current").json()["pick"]


def checkout(client, pick, ids=None, options=None, qtys=None):
    ids = ids if ids is not None else [c["id"] for c in pick["candidates"]]
    if options is None:
        options = {str(c["id"]): (c["options"][0] if c["options"] else "") for c in pick["candidates"]}
    return client.post(f"/api/picks/{pick['id']}/checkout",
                       json={"candidate_ids": ids, "options": options, "qtys": qtys or {}})


def counts():
    with SessionLocal() as s:
        return (s.query(models.Order).count(), s.query(models.Job).filter_by(kind="pdd_pay").count())


def pay_jobs():
    with SessionLocal() as s:
        return [checkout_mod.jobs.loads(j.payload) for j in s.query(models.Job).filter_by(kind="pdd_pay").order_by(models.Job.id)]


def claim_pay(client):
    return client.post("/api/agent/jobs/claim", json={"kinds": ["pdd_pay"]}, headers=AGENT).json()["job"]


def send(client, job_id, status, result=None, message=""):
    r = client.post(f"/api/agent/jobs/{job_id}/result",
                    json={"status": status, "result": result or {}, "message": message}, headers=AGENT)
    assert r.status_code == 200, r.text


def order_of(order_id):
    with SessionLocal() as s:
        return s.get(models.Order, order_id)


# ---------------------------------------------------------------- 승인


def test_checkout_creates_orders_and_pay_jobs(ready):
    settings(ready)
    pick = picked(ready, [goods(1, price_cny="12.5"), goods(2, price_cny="30", options=[])])
    c1, c2 = pick["candidates"]
    r = checkout(ready, pick, options={str(c1["id"]): "검정 / L", str(c2["id"]): ""}, qtys={str(c1["id"]): 2})
    assert r.status_code == 200, r.text
    state = r.json()
    orders = state["pick"]["orders"]
    assert [o["status"] for o in orders] == ["approved", "approved"]
    assert [o["approved_total_cny"] for o in orders] == ["25.00", "30.00"]
    assert all(c["status"] == "ordered" for c in state["pick"]["candidates"])
    assert state["spend"]["spent_today_cny"] == "55.00"

    o1 = order_of(orders[0]["order_id"])
    assert o1.approved_at is not None and o1.pay_attempted_at is None
    assert o1.purpose == "personal"

    payloads = pay_jobs()
    assert payloads[0] == {
        "url": "https://mobile.yangkeduo.com/goods.html?goods_id=1001", "goods_id": "1001", "title": "시험 상품 1",
        "option": "검정 / L", "qty": 2, "unit_price_cny": "12.50", "approved_total_cny": "25.00",
        "purpose": "personal", "usd_per_cny": "1", "duty_free_usd": "150",
        "order_id": orders[0]["order_id"], "pay": False,
    }
    assert payloads[1]["option"] == "" and payloads[1]["pay"] is False
    # 같은 후보로 다시 승인하면 409
    assert checkout(ready, pick).status_code == 409
    assert counts() == (2, 2)


def test_checkout_pay_flag_follows_auto_pay(ready):
    settings(ready, auto_pay=True)
    pick = picked(ready, [goods(1)])
    assert checkout(ready, pick).status_code == 200
    assert pay_jobs()[0]["pay"] is True


def test_checkout_blocks_missing_option_and_creates_nothing(ready):
    settings(ready)
    pick = picked(ready, [goods(1), goods(2)])
    c1, c2 = pick["candidates"]
    r = checkout(ready, pick, options={str(c1["id"]): "흰색 / L"})
    assert r.status_code == 400 and "옵션" in r.json()["detail"] and "시험 상품 2" in r.json()["detail"]
    r = checkout(ready, pick, options={str(c1["id"]): "흰색 / L", str(c2["id"]): "없는 옵션"})
    assert r.status_code == 400
    assert counts() == (0, 0)
    assert all(c["status"] == "new" for c in ready.get("/api/picks/current").json()["pick"]["candidates"])


def test_checkout_blocks_removed_or_bad_qty_or_no_price(ready):
    settings(ready)
    pick = picked(ready, [goods(1), goods(2, price_cny=None)])
    c1, c2 = pick["candidates"]
    assert c2["price_cny"] is None
    assert checkout(ready, pick, ids=[c1["id"]], qtys={str(c1["id"]): 0}).status_code == 400
    assert checkout(ready, pick, ids=[c1["id"]], qtys={str(c1["id"]): 100}).status_code == 400
    assert checkout(ready, pick, ids=[c2["id"]]).status_code == 400
    assert checkout(ready, pick, ids=[c1["id"], c1["id"]]).status_code == 400
    ready.patch(f"/api/picks/candidates/{c1['id']}", json={"status": "removed"})
    assert checkout(ready, pick, ids=[c1["id"]]).status_code == 409
    assert counts() == (0, 0)


def set_limits(order, day, month):
    """화면 규칙(한 건 ≤ 하루 ≤ 한 달)과 상관없이 한도를 바로 넣는다(서버가 각각 막는지 보려고)."""
    with SessionLocal() as s:
        owner = s.query(models.User).filter_by(username="mom").one()
        row = s.get(models.PddSettings, owner.id) or models.PddSettings(user_id=owner.id)
        row.limit_per_order_cny, row.limit_per_day_cny, row.limit_per_month_cny = map(Decimal, (order, day, month))
        s.add(row)
        s.commit()


@pytest.mark.parametrize(
    "limits, word",
    [
        (("20", "1000", "1000"), "한 건"),  # 12.5 × 2 = 25
        (("1000", "20", "1000"), "하루"),
        (("1000", "1000", "20"), "한 달"),
    ],
)
def test_checkout_limits_create_nothing(ready, limits, word):
    settings(ready)
    set_limits(*limits)
    pick = picked(ready, [goods(1)])
    r = checkout(ready, pick, qtys={str(pick["candidates"][0]["id"]): 2})
    assert r.status_code == 400 and word in r.json()["detail"], r.text
    assert counts() == (0, 0)


def test_day_limit_counts_earlier_approvals_but_not_failed(ready):
    settings(ready)
    set_limits("100", "40", "1000")
    pick = picked(ready, [goods(1, price_cny="20"), goods(2, price_cny="20"), goods(3, price_cny="20")])
    c1, c2, c3 = pick["candidates"]
    assert checkout(ready, pick, ids=[c1["id"]]).status_code == 200
    assert checkout(ready, pick, ids=[c2["id"]]).status_code == 200
    assert checkout(ready, pick, ids=[c3["id"]]).status_code == 400  # 오늘 40 + 20 > 40
    # 앞 주문서가 멈춤(failed, 돈 안 나감)이면 한도에서 뺀다
    job = claim_pay(ready)
    send(ready, job["id"], "failed", {"stage": "mismatch"}, "총액이 달라요")
    assert checkout(ready, pick, ids=[c3["id"]]).status_code == 200


def test_other_account_cannot_checkout(ready, client):
    settings(ready)
    pick = picked(ready, [goods(1)])
    make_user("me")
    client.cookies.clear()
    login(client, "me")
    assert checkout(client, pick).status_code == 404
    assert counts() == (0, 0)


# ---------------------------------------------------------------- 개인용 150달러(이번 결제 한 번 기준)


def test_personal_150_boundary(ready):
    settings(ready)
    pick = picked(ready, [goods(1, price_cny="149.99"), goods(2, price_cny="150"), goods(3, price_cny="75")])
    c1, c2, c3 = pick["candidates"]
    r = checkout(ready, pick, ids=[c2["id"]])
    assert r.status_code == 400 and "150달러 미만" in r.json()["detail"]
    # 75 × 2 = 150.00도 막힘
    assert checkout(ready, pick, ids=[c3["id"]], qtys={str(c3["id"]): 2}).status_code == 400
    # 여러 개를 합쳐 150 이상이어도 막힘
    assert checkout(ready, pick, ids=[c1["id"], c3["id"]]).status_code == 400
    assert counts() == (0, 0)
    assert checkout(ready, pick, ids=[c1["id"]]).status_code == 200


def test_personal_unsent_orders_only_notify(ready):
    settings(ready)
    # 이미 적어 둔 개인용 주문(에이셉에 아직 안 보냄): 140 + 배송비 5
    r = ready.post("/api/orders", json={"purpose": "personal", "local_shipping_cny": "5",
                                        "items": [{"title": "a", "unit_price_cny": "140", "qty": 1}]})
    assert r.status_code == 201
    pick = picked(ready, [goods(1, price_cny="100")])
    assert ready.get("/api/picks/current").json()["spend"]["unsent_personal_cny"] == "145.00"
    r = checkout(ready, pick)
    assert r.status_code == 200, r.text  # 합치면 245달러지만 막지 않는다
    assert r.json()["spend"]["unsent_personal_cny"] == "245.00"


def test_unsent_excludes_failed_business_and_applied_bundles(ready):
    settings(ready)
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


def test_business_has_no_150_limit(ready):
    settings(ready)
    pick = picked(ready, [goods(1, price_cny="500")], purpose="business")
    r = checkout(ready, pick)
    assert r.status_code == 200, r.text
    assert pay_jobs()[0]["purpose"] == "business"


def test_personal_blocked_without_rate(ready, monkeypatch):
    monkeypatch.setattr(checkout_mod, "usd_per_cny", lambda: Decimal("0"))
    settings(ready)
    pick = picked(ready, [goods(1, price_cny="1")])
    assert checkout(ready, pick).status_code == 400


# ---------------------------------------------------------------- 결제 한 번만


def test_enqueue_pay_refuses_second_try(ready):
    settings(ready)
    pick = picked(ready, [goods(1)])
    order_id = checkout(ready, pick).json()["pick"]["orders"][0]["order_id"]
    with SessionLocal() as s:
        user = s.query(models.User).filter_by(username="mom").one()
        order = s.get(models.Order, order_id)
        with pytest.raises(checkout_mod.HTTPException) as e:
            checkout_mod.enqueue_pay(s, user, order, True, {})
        assert e.value.status_code == 409  # 진행 중 작업이 있음
        order.pay_attempted_at = checkout_mod.jobs.now()
        with pytest.raises(checkout_mod.HTTPException):
            checkout_mod.enqueue_pay(s, user, order, True, {})


def start(client, job_id):
    return client.post(f"/api/agent/pdd/pay/{job_id}/start", headers=AGENT)


def test_start_only_once_and_only_when_pay_true(ready):
    settings(ready, auto_pay=True)
    pick = picked(ready, [goods(1), goods(2)])
    checkout(ready, pick)
    order_ids = [o["order_id"] for o in ready.get("/api/picks/current").json()["pick"]["orders"]]
    assert ready.post("/api/agent/pdd/pay/1/start").status_code == 401  # 연결기 토큰 없음
    job = claim_pay(ready)
    r = start(ready, job["id"])
    assert r.status_code == 200 and r.json() == {"ok": True}
    o = order_of(order_ids[0])
    assert o.pay_attempted_at is not None and o.status == "paying"
    assert start(ready, job["id"]).status_code == 409  # 두 번째는 허락하지 않음

    # 두 번째 주문서: 그사이 설정을 끄면 허락하지 않음
    settings(ready, auto_pay=False)
    job2 = claim_pay(ready)
    assert start(ready, job2["id"]).status_code == 409
    assert order_of(order_ids[1]).pay_attempted_at is None


def test_start_refused_for_pay_false_or_not_running(ready):
    settings(ready)
    pick = picked(ready, [goods(1)])
    checkout(ready, pick)
    with SessionLocal() as s:
        job_id = s.query(models.Job).filter_by(kind="pdd_pay").one().id
    assert start(ready, job_id).status_code == 409  # queued
    claim_pay(ready)
    assert start(ready, job_id).status_code == 409  # pay=false


# ---------------------------------------------------------------- 결과 처리


def approved_job(client, auto_pay=True, price="20"):
    settings(client, auto_pay=auto_pay)
    pick = picked(client, [goods(1, price_cny=price)])
    checkout(client, pick)
    job = claim_pay(client)
    return job, job["payload"]["order_id"]


def test_result_paid(ready):
    job, order_id = approved_job(ready)
    start(ready, job["id"])
    send(ready, job["id"], "done", {"stage": "paid", "order_no": "231127-000000000000001", "paid_total_cny": "19.80"})
    o = order_of(order_id)
    assert (o.status, o.pdd_order_no, o.paid_total_cny) == ("paid", "231127-000000000000001", Decimal("19.80"))
    orders = ready.get("/api/picks/current").json()["pick"]["orders"]
    assert orders[0]["pay_job"]["stage"] == "paid" and orders[0]["pdd_order_no"] == "231127-000000000000001"


def test_result_paid_more_than_approved_needs_check(ready):
    job, order_id = approved_job(ready)
    start(ready, job["id"])
    send(ready, job["id"], "done", {"stage": "paid", "order_no": "X1", "paid_total_cny": "20.01"})
    assert order_of(order_id).status == "needs_check"


def test_result_ready_keeps_approved(ready):
    job, order_id = approved_job(ready, auto_pay=False)
    send(ready, job["id"], "done", {"stage": "ready"}, "대조 맞음")
    assert order_of(order_id).status == "approved"
    o = ready.get("/api/picks/current").json()["pick"]["orders"][0]
    assert o["pay_job"] == {"id": job["id"], "status": "done", "stage": "ready", "message": "대조 맞음", "pay": False}


def test_result_mismatch_failed(ready):
    job, order_id = approved_job(ready, auto_pay=False)
    send(ready, job["id"], "failed", {"stage": "mismatch", "mismatches": ["total"]}, "총액이 승인보다 커요")
    o = order_of(order_id)
    assert o.status == "failed" and "총액이 승인보다 커요" in o.note


def test_result_after_start_failed_not_clicked_vs_unknown(ready):
    job, order_id = approved_job(ready)
    start(ready, job["id"])
    send(ready, job["id"], "failed", {"stage": "not_ready", "clicked": False}, "직전 재대조에서 멈춤")
    assert order_of(order_id).status == "failed"
    job2, order2 = approved_job(ready)
    start(ready, job2["id"])
    send(ready, job2["id"], "failed", {"stage": "?"}, "모름")
    assert order_of(order2).status == "needs_check"


def test_result_needs_check(ready):
    job, order_id = approved_job(ready)
    start(ready, job["id"])
    send(ready, job["id"], "needs_check", {"stage": "clicked"}, "결과를 못 읽었어요")
    o = order_of(order_id)
    assert o.status == "needs_check" and o.pay_attempted_at is not None


# ---------------------------------------------------------------- 결제 중·확인 필요 주문서는 /api/orders로 고치기·지우기 막음

LOCKED = "결제 진행 중이거나 결과 확인이 필요한 주문은 고칠 수 없어요"
EDIT_BODY = {"purpose": "personal", "items": [{"title": "바꿈", "unit_price_cny": "1", "qty": 1}]}


def assert_locked(client, order_id):
    r = client.put(f"/api/orders/{order_id}", json=EDIT_BODY)
    assert r.status_code == 409 and r.json()["detail"] == LOCKED
    r = client.delete(f"/api/orders/{order_id}")
    assert r.status_code == 409 and r.json()["detail"] == LOCKED
    assert client.get(f"/api/orders/{order_id}").json()["locked_reason"] == LOCKED


def test_orders_api_locks_approved_paying_needs_check(ready):
    job, order_id = approved_job(ready)  # approved, 작업 running
    assert_locked(ready, order_id)
    listed = {o["id"]: o for o in ready.get("/api/orders").json()}
    assert listed[order_id]["locked_reason"] == LOCKED
    start(ready, job["id"])  # paying
    assert_locked(ready, order_id)
    send(ready, job["id"], "needs_check", {"stage": "clicked"}, "모름")  # needs_check
    assert_locked(ready, order_id)
    with SessionLocal() as s:
        assert s.get(models.Order, order_id).items[0].title == "시험 상품 1"


def test_orders_api_locks_while_pay_job_active_even_if_status_changed(ready):
    job, order_id = approved_job(ready, auto_pay=False)
    with SessionLocal() as s:  # 상태가 바뀌었어도 작업이 running이면 막는다
        s.get(models.Order, order_id).status = "failed"
        s.commit()
    assert_locked(ready, order_id)
    send(ready, job["id"], "failed", {"stage": "mismatch"}, "총액이 달라요")
    assert ready.get(f"/api/orders/{order_id}").json()["locked_reason"] == ""
    assert ready.put(f"/api/orders/{order_id}", json=EDIT_BODY).status_code == 200
    assert ready.delete(f"/api/orders/{order_id}").status_code == 204


def test_paid_and_manual_orders_are_not_locked(ready):
    job, order_id = approved_job(ready)
    start(ready, job["id"])
    send(ready, job["id"], "done", {"stage": "paid", "order_no": "X1", "paid_total_cny": "20"})
    assert ready.get(f"/api/orders/{order_id}").json()["locked_reason"] == ""
    assert ready.put(f"/api/orders/{order_id}", json=EDIT_BODY).status_code == 200
    manual = ready.post("/api/orders", json=EDIT_BODY).json()
    assert manual["locked_reason"] == ""
    assert ready.delete(f"/api/orders/{manual['id']}").status_code == 204


def test_enqueue_pay_uses_shared_queue_one_job_per_order(ready):
    settings(ready)
    pick = picked(ready, [goods(1), goods(2), goods(3)])
    checkout(ready, pick)
    with SessionLocal() as s:
        rows = s.query(models.Job).filter_by(kind="pdd_pay").all()
        assert len(rows) == 3 and all(j.status == "queued" for j in rows)
        assert sorted(checkout_mod.jobs.loads(j.payload)["order_id"] for j in rows) == sorted(
            o["order_id"] for o in ready.get("/api/picks/current").json()["pick"]["orders"])
