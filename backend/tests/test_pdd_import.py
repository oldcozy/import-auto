"""핀둬둬에서 가져오기(pdd_import): 작업 만들기, 형식 검사, 합치기, 사람이 고친 칸 지키기, AI 칸 확인."""

import json
from decimal import Decimal

import pytest

from app import models
from app.agent import routes as agent_routes
from app.db import SessionLocal
from tests.conftest import login, make_user
from tests.test_pdd_pick import AGENT, set_profile


@pytest.fixture
def ready(logged_in):
    set_profile()
    logged_in.get("/api/agent/ping", headers=AGENT)
    yield logged_in
    agent_routes._last_seen.clear()


def pdd_order(no="261127-000000000000001", **kw):
    o = {
        "order_no": no,
        "state": "paid",
        "items": [
            {
                "title": "高尔夫球包 시험",
                "option": "黑色 / 大号",
                "qty": 1,
                "unit_price_cny": "88.5",
                "url": "https://mobile.yangkeduo.com/goods.html?goods_id=2001&x=1",
                "image_url": "https://img.example.com/a.jpg",
                "name_en": "golf bag",
                "hs_no": 4202,
                "hs_name": "가방",
            }
        ],
        "paid_total_cny": "88.5",
        "service_fee_cny": "2.6",
        "carrier": "顺丰",
        "tracking_no": "SF 5140 9724 69632",
        "delivery_status": "运输中",
    }
    o.update(kw)
    return o


def start_and_claim(client) -> dict:
    r = client.post("/api/pdd/import")
    assert r.status_code == 200, r.text
    job = client.post("/api/agent/jobs/claim", json={"kinds": ["pdd_import"]}, headers=AGENT).json()["job"]
    assert job is not None
    return job


def send_orders(client, job, orders, skipped=None):
    r = client.post(f"/api/agent/pdd/import/{job['id']}", json={"orders": orders, "skipped": skipped or {}},
                    headers=AGENT)
    assert r.status_code == 200, r.text
    return r.json()


def orders(client):
    return {o["pdd_order_no"]: o for o in client.get("/api/orders").json()}


# ---------------------------------------------------------------- 작업


def test_start_blocked_and_returns_running_job(logged_in):
    agent_routes._last_seen.clear()
    r = logged_in.post("/api/pdd/import")
    assert r.status_code == 400 and "준비가 아직 안 됐어요" in r.json()["detail"]  # 프로필 없음
    set_profile()
    state = logged_in.get("/api/pdd/import").json()
    assert state["block"] == "" and state["agent_notice"].startswith("PC가 꺼져 있어요")  # PC가 꺼져도 막지 않음
    first = logged_in.post("/api/pdd/import").json()["job"]
    again = logged_in.post("/api/pdd/import").json()["job"]
    assert first["id"] == again["id"] and first["status"] == "queued"
    agent_routes._last_seen.clear()


def test_payload_known_orders(ready):
    ready.post("/api/orders", json={"pdd_order_no": "A00000001", "tracking_no": "",
                                    "items": [{"title": "a", "unit_price_cny": "1", "qty": 1}]})
    ready.post("/api/orders", json={"pdd_order_no": "A00000002", "tracking_no": "SF00000002",
                                    "items": [{"title": "b", "unit_price_cny": "1", "qty": 1}]})
    with SessionLocal() as s:
        s.query(models.Order).filter_by(pdd_order_no="A00000002").one().delivery_status = "已签收"
        s.commit()
    job = start_and_claim(ready)
    # 전체 가져오기를 아직 안 했으면 처음 한 번은 전체(mode=full)를 맨 위부터 읽는다
    p = job["payload"]
    assert (p["mode"], p["after"], p["page"], p["page_size"]) == ("full", "", 1, 20)
    assert sorted(job["payload"]["known"], key=lambda k: k["order_no"]) == [
        {"order_no": "A00000001", "track": True},
        {"order_no": "A00000002", "track": False},
    ]


def test_receive_needs_agent_token_and_running_job(ready):
    job = start_and_claim(ready)
    assert ready.post(f"/api/agent/pdd/import/{job['id']}", json={"orders": []}).status_code == 401
    send_orders(ready, job, [])
    ready.post(f"/api/agent/jobs/{job['id']}/result", json={"status": "done", "result": {}}, headers=AGENT)
    r = ready.post(f"/api/agent/pdd/import/{job['id']}", json={"orders": [pdd_order()]}, headers=AGENT)
    assert r.status_code == 409
    assert orders(ready) == {}


# ---------------------------------------------------------------- 합치기


def test_new_order_created(ready):
    job = start_and_claim(ready)
    summary = send_orders(ready, job, [pdd_order()])
    assert summary == {"created": 1, "filled": 0, "tracking_new": 1, "tracking_diff": [],
                       "skipped": {"pending": 0, "cancelled": 0}, "invalid": 0}
    o = orders(ready)["261127-000000000000001"]
    assert (o["source"], o["status"], o["purpose"]) == ("import", "paid", "personal")
    assert o["tracking_no"] == "SF5140972469632"
    assert o["carrier"] == "顺丰" and o["delivery_status"] == "运输中" and o["synced_at"]
    assert o["service_fee_cny"] == "2.60" and o["paid_total_cny"] == "88.50"
    item = o["items"][0]
    assert item["url"] == "https://mobile.yangkeduo.com/goods.html?goods_id=2001"
    assert (item["color"], item["size"]) == ("黑色", "大号")
    assert (item["name_en"], item["hs_no"]) == ("golf bag", 4202)
    assert item["ai_filled"] == ["hs_no", "name_en"]
    assert o["needs_review"] is True


def test_skips_pending_cancelled_and_invalid(ready):
    job = start_and_claim(ready)
    bad_item = pdd_order("261127-000000000000009")
    bad_item["items"][0]["unit_price_cny"] = "0"
    summary = send_orders(ready, job, [
        pdd_order("261127-000000000000002", state="pending"),
        pdd_order("261127-000000000000003", state="cancelled"),
        pdd_order("bad no!"),
        pdd_order("261127-000000000000004", state="?"),
        pdd_order("261127-000000000000005", items=[]),
        bad_item,
        "문자열",
        pdd_order(),
    ], skipped={"pending": 2, "cancelled": "x"})
    assert summary["created"] == 1
    assert summary["skipped"] == {"pending": 3, "cancelled": 1}
    assert summary["invalid"] == 5
    assert list(orders(ready)) == ["261127-000000000000001"]


def test_format_checks(ready):
    job = start_and_claim(ready)
    o = pdd_order(tracking_no="SF12(已验)", paid_total_cny="-3", service_fee_cny="abc")
    o["items"][0].update(url="https://evil.example.com/goods.html?goods_id=1", image_url="http://x/a.jpg",
                         name_en="골프 가방", hs_no="12a", option="한 덩어리 옵션")
    send_orders(ready, job, [o])
    got = orders(ready)["261127-000000000000001"]
    assert got["tracking_no"] == "" and got["tracking_missing"] is True
    assert got["paid_total_cny"] is None and got["service_fee_cny"] == "0.00"
    item = got["items"][0]
    assert item["url"] == "" and item["image_url"] == ""
    assert item["name_en"] == "" and item["hs_no"] is None and item["ai_filled"] == []
    assert (item["color"], item["size"]) == ("한 덩어리 옵션", "")


def test_same_order_fills_blanks_only(ready):
    r = ready.post("/api/orders", json={"pdd_order_no": "261127-000000000000001", "carrier": "",
                                        "items": [{"title": "내가 적은 이름", "unit_price_cny": "80", "qty": 1}]})
    order_id = r.json()["id"]
    job = start_and_claim(ready)
    summary = send_orders(ready, job, [pdd_order()])
    assert summary["created"] == 0 and summary["filled"] == 1 and summary["tracking_new"] == 1
    got = ready.get(f"/api/orders/{order_id}").json()
    assert got["tracking_no"] == "SF5140972469632" and got["carrier"] == "顺丰"
    assert got["paid_total_cny"] == "88.50"
    item = got["items"][0]
    assert item["title"] == "내가 적은 이름" and item["unit_price_cny"] == "80.00"  # 있는 값은 그대로
    assert item["name_en"] == "golf bag" and item["ai_filled"] == ["hs_no", "name_en"]
    assert len(orders(ready)) == 1


def test_edited_fields_never_overwritten(ready):
    order_id = ready.post("/api/orders", json={
        "pdd_order_no": "261127-000000000000001",
        "items": [{"title": "a", "name_en": "cap", "unit_price_cny": "80", "qty": 1}],
    }).json()["id"]
    # 사람이 영문상품명을 지우고 트래킹도 비운 채 저장 → 고친 칸
    body = {"pdd_order_no": "261127-000000000000001", "carrier": "내 택배",
            "items": [{"title": "a", "name_en": "", "unit_price_cny": "80", "qty": 1}]}
    assert ready.put(f"/api/orders/{order_id}", json=body).status_code == 200
    with SessionLocal() as s:
        o = s.get(models.Order, order_id)
        assert json.loads(o.edited_fields) == ["carrier"]
        assert json.loads(o.items[0].edited_fields) == ["name_en"]
    job = start_and_claim(ready)
    send_orders(ready, job, [pdd_order()])
    got = ready.get(f"/api/orders/{order_id}").json()
    assert got["carrier"] == "내 택배"
    assert got["items"][0]["name_en"] == ""  # 사람이 비운 칸은 채우지 않음
    assert got["items"][0]["hs_no"] == 4202 and got["items"][0]["ai_filled"] == ["hs_no"]


def test_tracking_diff_alert(ready):
    order_id = ready.post("/api/orders", json={"pdd_order_no": "261127-000000000000001", "tracking_no": "YT0000000001",
                                               "items": [{"title": "a", "unit_price_cny": "1", "qty": 1}]}).json()["id"]
    job = start_and_claim(ready)
    summary = send_orders(ready, job, [pdd_order()])
    assert summary["tracking_diff"] == ["261127-000000000000001"] and summary["tracking_new"] == 0
    got = ready.get(f"/api/orders/{order_id}").json()
    assert got["tracking_no"] == "YT0000000001"
    assert "트래킹 넘버가 달라요: 핀둬둬 SF5140972469632" in got["note"]
    # 다시 가져와도 알림 글은 한 번만
    ready.post(f"/api/agent/jobs/{job['id']}/result", json={"status": "done", "result": {}}, headers=AGENT)
    send_orders(ready, start_and_claim(ready), [pdd_order()])
    assert ready.get(f"/api/orders/{order_id}").json()["note"].count("트래킹 넘버가 달라요") == 1


def test_pick_order_gets_tracking(ready):
    with SessionLocal() as s:
        owner = s.query(models.User).filter_by(username="mom").one()
        o = models.Order(owner_id=owner.id, source="pick", status="paid", pdd_order_no="261127-000000000000001",
                         approved_total_cny=Decimal("88.5"))
        o.items.append(models.OrderItem(title="골프 가방", unit_price_cny=Decimal("88.5"), qty=1,
                                        url="https://mobile.yangkeduo.com/goods.html?goods_id=2001"))
        s.add(o)
        s.commit()
        order_id = o.id
    job = start_and_claim(ready)
    summary = send_orders(ready, job, [pdd_order()])
    assert summary["filled"] == 1 and summary["tracking_new"] == 1
    got = ready.get(f"/api/orders/{order_id}").json()
    assert got["source"] == "pick" and got["tracking_no"] == "SF5140972469632"
    assert got["delivery_status"] == "运输中" and got["items"][0]["name_en"] == "golf bag"


def test_other_account_orders_untouched(ready, client):
    make_user("me")
    with SessionLocal() as s:
        me = s.query(models.User).filter_by(username="me").one()
        o = models.Order(owner_id=me.id, pdd_order_no="261127-000000000000001")
        o.items.append(models.OrderItem(title="남의 것", unit_price_cny=Decimal("1"), qty=1))
        s.add(o)
        s.commit()
    job = start_and_claim(ready)
    summary = send_orders(ready, job, [pdd_order()])
    assert summary["created"] == 1  # mom 계정에 새로 만든다
    with SessionLocal() as s:
        theirs = s.query(models.Order).filter_by(owner_id=me.id).one()
        assert theirs.tracking_no == ""


# ---------------------------------------------------------------- 사람이 고치기·확인


def test_editing_ai_field_confirms_it(ready):
    job = start_and_claim(ready)
    send_orders(ready, job, [pdd_order()])
    o = orders(ready)["261127-000000000000001"]
    item = {k: o["items"][0][k] for k in ("title", "name_en", "hs_no", "unit_price_cny", "qty", "url", "color", "size")}
    item["name_en"] = "golf bag cover"
    body = {"purpose": "personal", "pdd_order_no": o["pdd_order_no"], "tracking_no": o["tracking_no"],
            "carrier": o["carrier"], "service_fee_cny": o["service_fee_cny"], "paid_total_cny": o["paid_total_cny"],
            "items": [item]}
    got = ready.put(f"/api/orders/{o['id']}", json=body).json()
    assert got["items"][0]["ai_filled"] == ["hs_no"]  # 고친 칸만 빠짐
    assert got["needs_review"] is True
    with SessionLocal() as s:
        it = s.get(models.Order, o["id"]).items[0]
        assert "name_en" in json.loads(it.edited_fields)
        assert "hs_no" not in json.loads(it.edited_fields)


def test_confirm_ai_api_still_works(ready):
    # 화면의 [확인했어요]는 없앴다(2026-11-29 사용자: 자동으로 채운 칸은 따로 확인하지 않음). API는 남아 있다.
    job = start_and_claim(ready)
    send_orders(ready, job, [pdd_order()])
    order_id = orders(ready)["261127-000000000000001"]["id"]
    got = ready.post(f"/api/orders/{order_id}/confirm-ai").json()
    assert got["needs_review"] is False and got["items"][0]["ai_filled"] == []
    with SessionLocal() as s:
        assert json.loads(s.get(models.Order, order_id).items[0].edited_fields) == ["hs_no", "name_en"]


def test_confirm_ai_other_account_404(ready, client):
    job = start_and_claim(ready)
    send_orders(ready, job, [pdd_order()])
    order_id = orders(ready)["261127-000000000000001"]["id"]
    make_user("me")
    client.cookies.clear()
    login(client, "me")
    assert client.post(f"/api/orders/{order_id}/confirm-ai").status_code == 404


def test_manual_order_source(ready):
    o = ready.post("/api/orders", json={"items": [{"title": "a", "unit_price_cny": "1", "qty": 1}]}).json()
    assert o["source"] == "manual" and o["needs_review"] is False


def test_group_buy_waiting_is_paid_refunded_skipped(ready):
    """拼单中(모이는 중)은 연결기가 state=paid로 보낸다. 트래킹은 없어도 만든다. 환불은 취소처럼 건너뛴다."""
    job = start_and_claim(ready)
    summary = send_orders(ready, job, [
        pdd_order("261127-000000000000011", tracking_no="", delivery_status="拼单中"),
        pdd_order("261127-000000000000012", state="refunded"),
    ])
    assert summary["created"] == 1 and summary["tracking_new"] == 0
    assert summary["skipped"] == {"pending": 0, "cancelled": 1}
    got = orders(ready)["261127-000000000000011"]
    assert got["status"] == "paid" and got["tracking_missing"] is True and got["delivery_status"] == "拼单中"


def test_same_body_twice_changes_nothing(ready):
    """연결기 재전송(2026-12-10): 대답만 끊겨 같은 본문이 두 번 와도 주문·물건·트래킹·메모가 늘지 않는다."""
    job = start_and_claim(ready)
    body = [pdd_order()]
    send_orders(ready, job, body)
    first = orders(ready)
    summary = send_orders(ready, job, body)
    assert summary["created"] == 0 and summary["tracking_new"] == 0 and summary["tracking_diff"] == []
    second = orders(ready)
    assert len(second) == 1 and len(second["261127-000000000000001"]["items"]) == 1
    assert second["261127-000000000000001"]["tracking_no"] == "SF5140972469632"
    assert second["261127-000000000000001"]["note"] == first["261127-000000000000001"]["note"]
    with SessionLocal() as s:
        assert s.query(models.Order).count() == 1 and s.query(models.OrderItem).count() == 1
