"""구매 목록(주문서) API: 만들기, 고치기, 지우기, 검사, 다른 계정 막기, 묶음에 든 주문 막기."""

from datetime import datetime

from app import models
from app.db import SessionLocal

from tests.conftest import login, make_user


def order_body(**overrides) -> dict:
    body = {
        "purpose": "personal",
        "pdd_order_no": "TEST-ORDER-0001",
        "carrier": "테스트택배",
        "tracking_no": "TEST000000001",
        "local_shipping_cny": "3",
        "note": "시험 주문",
        "items": [
            {
                "title": "면 티셔츠 시험 상품",
                "name_en": "Cotton T-shirt",
                "hs_no": 1,
                "unit_price_cny": "12.5",
                "qty": 2,
                "color": "흰색",
                "size": "L",
                "url": "https://example.com/item/1",
            }
        ],
    }
    body.update(overrides)
    return body


def put_in_bundle(order_id: int, purpose: str = "personal", bundle_no: str = "B-TEST-1") -> int:
    """asap 담당이 묶음에 넣은 상황을 DB로 바로 만든다."""
    with SessionLocal() as session:
        order = session.get(models.Order, order_id)
        bundle = models.Bundle(owner_id=order.owner_id, bundle_no=bundle_no, purpose=purpose)
        session.add(bundle)
        session.flush()
        order.bundle_id = bundle.id
        session.commit()
        return bundle.id


def test_needs_login(client, user):
    assert client.get("/api/orders").status_code == 401
    assert client.post("/api/orders", json=order_body()).status_code == 401


def test_create_and_get(logged_in):
    r = logged_in.post("/api/orders", json=order_body())
    assert r.status_code == 201, r.text
    order = r.json()
    assert order["purpose"] == "personal"
    assert order["status"] == "paid"
    assert order["bundle_id"] is None and order["bundle_no"] is None
    assert order["items_total_cny"] == "25.00"
    assert order["total_cny"] == "28.00"
    assert order["items"][0]["unit_price_cny"] == "12.50"
    assert order["items"][0]["line_total_cny"] == "25.00"
    assert order["excel_missing"] == []

    got = logged_in.get(f"/api/orders/{order['id']}").json()
    assert got == order


def test_blank_excel_fields_are_saved_and_flagged(logged_in):
    body = order_body(items=[{"title": "이름만 적은 물건", "unit_price_cny": "5", "qty": 1}])
    r = logged_in.post("/api/orders", json=body)
    assert r.status_code == 201, r.text
    assert r.json()["excel_missing"] == ["영문상품명", "품목번호"]


def test_list_newest_first_and_filters(logged_in):
    first = logged_in.post("/api/orders", json=order_body()).json()
    second = logged_in.post("/api/orders", json=order_body(purpose="business")).json()
    third = logged_in.post("/api/orders", json=order_body()).json()
    put_in_bundle(third["id"], bundle_no="B-7")

    ids = [o["id"] for o in logged_in.get("/api/orders").json()]
    assert ids == [third["id"], second["id"], first["id"]]

    listed = logged_in.get("/api/orders").json()
    assert listed[0]["bundle_no"] == "B-7"
    assert len(listed[0]["items"]) == 1

    business = logged_in.get("/api/orders", params={"purpose": "business"}).json()
    assert [o["id"] for o in business] == [second["id"]]

    unbundled = logged_in.get("/api/orders", params={"unbundled": "true"}).json()
    assert [o["id"] for o in unbundled] == [second["id"], first["id"]]

    paid = logged_in.get("/api/orders", params={"status": "paid"}).json()
    assert len(paid) == 3
    assert logged_in.get("/api/orders", params={"status": "draft"}).json() == []


def test_update_replaces_items(logged_in):
    order = logged_in.post("/api/orders", json=order_body()).json()
    new_items = [
        {"title": "바지", "name_en": "Pants", "hs_no": 2, "unit_price_cny": "30", "qty": 1},
        {"title": "양말", "name_en": "Socks", "hs_no": 3, "unit_price_cny": "2.2", "qty": 5},
    ]
    r = logged_in.put(
        f"/api/orders/{order['id']}",
        json=order_body(purpose="business", tracking_no="TEST000000002", items=new_items),
    )
    assert r.status_code == 200, r.text
    updated = r.json()
    assert updated["purpose"] == "business"
    assert updated["tracking_no"] == "TEST000000002"
    assert [i["title"] for i in updated["items"]] == ["바지", "양말"]
    assert updated["items_total_cny"] == "41.00"
    with SessionLocal() as session:
        assert session.query(models.OrderItem).count() == 2


def test_put_does_not_touch_bundle_or_status(logged_in):
    order = logged_in.post("/api/orders", json=order_body()).json()
    bundle_id = put_in_bundle(order["id"])
    body = order_body(note="고침")
    body["bundle_id"] = None
    body["status"] = "draft"
    r = logged_in.put(f"/api/orders/{order['id']}", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["bundle_id"] == bundle_id
    assert r.json()["status"] == "paid"
    assert r.json()["note"] == "고침"


def test_delete(logged_in):
    order = logged_in.post("/api/orders", json=order_body()).json()
    assert logged_in.delete(f"/api/orders/{order['id']}").status_code == 204
    assert logged_in.get(f"/api/orders/{order['id']}").status_code == 404
    with SessionLocal() as session:
        assert session.query(models.OrderItem).count() == 0


def test_validation(logged_in):
    def item(**kw):
        return {"title": "물건", "unit_price_cny": "1", "qty": 1, **kw}

    bad_bodies = [
        order_body(items=[item(unit_price_cny="0")]),
        order_body(items=[item(unit_price_cny="-1")]),
        order_body(items=[item(qty=0)]),
        order_body(items=[]),
        order_body(purpose="shop"),
        order_body(local_shipping_cny="-1"),
        order_body(items=[item(unit_price_cny="1.234")]),
    ]
    for body in bad_bodies:
        assert logged_in.post("/api/orders", json=body).status_code == 422, body
    with SessionLocal() as session:
        assert session.query(models.Order).count() == 0

    order = logged_in.post("/api/orders", json=order_body()).json()
    r = logged_in.put(f"/api/orders/{order['id']}", json=order_body(items=[item(qty=0)]))
    assert r.status_code == 422


def test_other_account_is_404(client, user):
    make_user("me")
    login(client, "mom")
    order = client.post("/api/orders", json=order_body()).json()
    client.post("/api/logout")
    client.cookies.clear()

    login(client, "me")
    assert client.get(f"/api/orders/{order['id']}").status_code == 404
    assert client.put(f"/api/orders/{order['id']}", json=order_body()).status_code == 404
    assert client.delete(f"/api/orders/{order['id']}").status_code == 404
    assert client.get("/api/orders").json() == []
    with SessionLocal() as session:
        assert session.get(models.Order, order["id"]) is not None


def test_bundled_order_purpose_and_delete_locked(logged_in):
    order = logged_in.post("/api/orders", json=order_body()).json()
    put_in_bundle(order["id"])

    r = logged_in.put(f"/api/orders/{order['id']}", json=order_body(purpose="business"))
    assert r.status_code == 409
    assert "용도" in r.json()["detail"]

    # 용도를 그대로 두면 다른 칸은 고칠 수 있다.
    r = logged_in.put(f"/api/orders/{order['id']}", json=order_body(tracking_no="TEST000000009"))
    assert r.status_code == 200
    assert r.json()["purpose"] == "personal"

    r = logged_in.delete(f"/api/orders/{order['id']}")
    assert r.status_code == 409
    assert logged_in.get(f"/api/orders/{order['id']}").status_code == 200

    # 묶음에서 빼면(asap 담당) 지울 수 있다.
    with SessionLocal() as session:
        session.get(models.Order, order["id"]).bundle_id = None
        session.commit()
    assert logged_in.delete(f"/api/orders/{order['id']}").status_code == 204


def test_tracking_spaces_removed(logged_in):
    r = logged_in.post("/api/orders", json=order_body(tracking_no="  SF 5140 9724 69632 \n"))
    assert r.status_code == 201, r.text
    assert r.json()["tracking_no"] == "SF5140972469632"
    assert r.json()["tracking_missing"] is False


def test_tracking_valid_shapes(logged_in):
    for no in ["JT0026810619261", "YT0724132004262", "DPK212722390763", "ab-12345678"]:
        r = logged_in.post("/api/orders", json=order_body(tracking_no=no))
        assert r.status_code == 201, (no, r.text)


def test_tracking_invalid_is_400(logged_in):
    bad = ["SF123", "SF5140972469632(已验11.8大件2)", "운송장12345678", "A" * 41, "SF_12345678"]
    for no in bad:
        r = logged_in.post("/api/orders", json=order_body(tracking_no=no))
        assert r.status_code == 400, (no, r.text)
        assert r.json()["detail"] == "트래킹 넘버는 영문과 숫자로 적어요(예: SF1234567890)"
    with SessionLocal() as session:
        assert session.query(models.Order).count() == 0

    order = logged_in.post("/api/orders", json=order_body()).json()
    r = logged_in.put(f"/api/orders/{order['id']}", json=order_body(tracking_no="SF12", note="안 바뀜"))
    assert r.status_code == 400
    got = logged_in.get(f"/api/orders/{order['id']}").json()
    assert got["tracking_no"] == "TEST000000001"
    assert got["note"] == "시험 주문"


def test_tracking_blank_saved_and_filter(logged_in):
    has = logged_in.post("/api/orders", json=order_body()).json()
    blank = logged_in.post("/api/orders", json=order_body(tracking_no="   ")).json()
    assert blank["tracking_no"] == ""
    assert blank["tracking_missing"] is True
    assert has["tracking_missing"] is False

    missing = logged_in.get("/api/orders", params={"tracking": "missing"}).json()
    assert [o["id"] for o in missing] == [blank["id"]]
    assert len(logged_in.get("/api/orders").json()) == 2
    assert logged_in.get("/api/orders", params={"tracking": "other"}).status_code == 422


# ---------------------------------------------------------------- 거르기 단추 건수, 운송장 기다림·5일 지남


def test_order_counts(logged_in):
    from app.db import SessionLocal as SL

    assert logged_in.get("/api/orders/counts").json() == {"all": 0, "tracking": 0, "missing": 0, "unbundled": 0, "applied": 0, "received": 0}
    a = logged_in.post("/api/orders", json=order_body()).json()
    b = logged_in.post("/api/orders", json=order_body(tracking_no="")).json()
    logged_in.post("/api/orders", json=order_body(tracking_no=""))
    put_in_bundle(a["id"])
    with SL() as s:
        order = s.get(models.Order, b["id"])
        order.items[0].name_en = ""  # 에이셉에서 못 찾았고 영문 이름이 빔
        order.asap_checked_at = datetime(2026, 11, 29)
        s.commit()
    counts = logged_in.get("/api/orders/counts").json()
    assert counts == {"all": 3, "tracking": 2, "missing": 1, "unbundled": 2, "applied": 0, "received": 0}
    # 거르기 목록과 같은 기준
    assert len(logged_in.get("/api/orders", params={"tracking": "missing"}).json()) == counts["tracking"]
    assert len(logged_in.get("/api/orders", params={"missing": "fields"}).json()) == counts["missing"]
    assert len(logged_in.get("/api/orders", params={"unbundled": "true"}).json()) == counts["unbundled"]


def test_sent_filters(logged_in):
    """'신청함'(에이셉 신청 뒤, 받기 전)과 '받음' 거르기·건수."""
    ids = [logged_in.post("/api/orders", json=order_body()).json()["id"] for _ in range(4)]
    for order_id, (no, status) in zip(ids, [("B1", "applied"), ("B2", "shipped"), ("B3", "received"), ("B4", "draft")]):
        bundle_id = put_in_bundle(order_id, bundle_no=no)
        with SessionLocal() as s:
            s.get(models.Bundle, bundle_id).status = status
            s.commit()
    counts = logged_in.get("/api/orders/counts").json()
    assert (counts["applied"], counts["received"]) == (2, 1)
    applied = {o["id"] for o in logged_in.get("/api/orders", params={"sent": "applied"}).json()}
    received = {o["id"] for o in logged_in.get("/api/orders", params={"sent": "received"}).json()}
    assert applied == {ids[0], ids[1]}
    assert received == {ids[2]}


def test_order_counts_only_mine(client, user):
    make_user("me")
    login(client, "mom")
    client.post("/api/orders", json=order_body())
    client.post("/api/logout")
    client.cookies.clear()
    login(client, "me")
    assert client.get("/api/orders/counts").json()["all"] == 0


def test_tracking_late_after_5_days(logged_in):
    from datetime import timedelta

    from app.agent import jobs as jobs_mod
    from app.db import SessionLocal as SL

    o = logged_in.post("/api/orders", json=order_body(tracking_no="")).json()
    assert o["tracking_missing"] is True and o["tracking_late"] is False  # 기다림(정상)
    with SL() as s:
        s.get(models.Order, o["id"]).created_at = jobs_mod.now() - timedelta(days=6)
        s.commit()
    assert logged_in.get(f"/api/orders/{o['id']}").json()["tracking_late"] is True
    with SL() as s:  # 결제 전(승인)은 늦음으로 보지 않는다
        s.get(models.Order, o["id"]).status = "approved"
        s.commit()
    assert logged_in.get(f"/api/orders/{o['id']}").json()["tracking_late"] is False
