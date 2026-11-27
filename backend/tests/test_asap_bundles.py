"""묶음·신청 정보·엑셀 받기 API 테스트. 통관번호·수취인은 모두 가짜 값이다.

주문서는 /api/orders(pdd 담당)에 기대지 않고 DB에 직접 만든다.
"""

from datetime import datetime
from decimal import Decimal

import xlrd

from app import models
from app.asap.excel import col
from app.db import SessionLocal
from tests.conftest import login, make_user

FAKE_CUSTOMS_NO = "P000000000123"

RECIPIENT = {
    "recipient_name": "홍길동",
    "recipient_name_en": "HONG GILDONG",
    "zipcode": "01234",
    "address": "서울시 어딘가",
    "address_detail": "1층",
    "phone": "010-0000-0000",
}


def user_id(username: str = "mom") -> int:
    with SessionLocal() as s:
        return s.query(models.User).filter_by(username=username).one().id


def make_order(owner: str = "mom", purpose: str = "personal", items: int = 1, **kw) -> int:
    with SessionLocal() as s:
        order = models.Order(
            owner_id=s.query(models.User).filter_by(username=owner).one().id,
            purpose=purpose,
            pdd_order_no=kw.pop("pdd_order_no", "000000-000000001"),
            tracking_no=kw.pop("tracking_no", "SF0000000001"),
            local_shipping_cny=kw.pop("local_shipping_cny", Decimal("5")),
            **kw,
        )
        for n in range(items):
            order.items.append(
                models.OrderItem(
                    title="棉T恤",
                    name_en=f"Cotton T-shirt {n + 1}",
                    hs_no=1234,
                    hs_name="티셔츠",
                    unit_price_cny=Decimal("25.5"),
                    qty=1,
                    url=f"https://example.com/goods/{n + 1}",
                    color="黑色",
                    size="M",
                )
            )
        s.add(order)
        s.commit()
        return order.id


def setup_settings(client, **extra):
    r = client.put("/api/asap/settings", json={**RECIPIENT, "personal_customs_no": FAKE_CUSTOMS_NO, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def new_bundle(client, purpose: str = "personal") -> dict:
    r = client.post("/api/bundles", json={"purpose": purpose})
    assert r.status_code == 201, r.text
    return r.json()


def add(client, bundle_id: int, *order_ids: int):
    return client.post(f"/api/bundles/{bundle_id}/orders", json={"order_ids": list(order_ids)})


def sheet_of(content: bytes):
    return xlrd.open_workbook(file_contents=content, formatting_info=True).sheet_by_index(0)


def cell(sheet, row: int, letters: str):
    return sheet.cell_value(row, col(letters))


# ---------------------------------------------------------------- 신청 정보


def test_settings_need_login(client):
    assert client.get("/api/asap/settings").status_code in (401, 503)


def test_settings_empty(logged_in):
    data = logged_in.get("/api/asap/settings").json()
    assert data["has_personal_customs_no"] is False
    assert data["personal_customs_no_masked"] == ""
    assert data["recipient_name"] == ""


def test_settings_masks_customs_no(logged_in):
    data = setup_settings(logged_in)
    assert data["personal_customs_no_masked"] == "P*********123"
    assert data["has_personal_customs_no"] is True
    assert data["recipient_name"] == "홍길동"
    for r in (logged_in.get("/api/asap/settings"), logged_in.put("/api/asap/settings", json={})):
        assert FAKE_CUSTOMS_NO not in r.text
        assert "personal_customs_no" not in r.json()


def test_settings_bad_customs_no(logged_in):
    setup_settings(logged_in)
    for bad in ("P12345", "X000000000999", "P00000000099A", 1234):
        r = logged_in.put("/api/asap/settings", json={"personal_customs_no": bad})
        assert r.status_code == 400, bad
        assert str(bad) not in r.text
    # 그대로 남아 있다
    assert logged_in.get("/api/asap/settings").json()["personal_customs_no_masked"] == "P*********123"


def test_settings_validation_error_does_not_echo(logged_in):
    r = logged_in.put("/api/asap/settings", json={"recipient_name": ["P000000000456"]})
    assert r.status_code == 422
    assert "P000000000456" not in r.text


def test_settings_blank_customs_no_keeps_value(logged_in):
    setup_settings(logged_in)
    r = logged_in.put("/api/asap/settings", json={"personal_customs_no": "", "phone": "010-1111-1111"})
    assert r.status_code == 200
    data = r.json()
    assert data["personal_customs_no_masked"] == "P*********123"
    assert data["phone"] == "010-1111-1111"
    assert data["recipient_name"] == "홍길동"  # 안 보낸 칸은 그대로
    with SessionLocal() as s:
        assert s.get(models.AsapSettings, user_id()).personal_customs_no == FAKE_CUSTOMS_NO


def test_settings_lowercase_and_spaces(logged_in):
    r = logged_in.put("/api/asap/settings", json={"personal_customs_no": " p0000-0000-0789 "})
    assert r.status_code == 200
    assert r.json()["personal_customs_no_masked"] == "P*********789"


def test_settings_per_user(client, user):
    make_user("me")
    login(client, "mom")
    setup_settings(client)
    login(client, "me")
    assert client.get("/api/asap/settings").json()["has_personal_customs_no"] is False


# ---------------------------------------------------------------- 묶음 만들기와 번호


def test_create_bundle_numbers(logged_in):
    today = datetime.now().strftime("%y%m%d")
    a = new_bundle(logged_in)
    b = new_bundle(logged_in)
    assert a["bundle_no"] == f"{today}-1"
    assert b["bundle_no"] == f"{today}-2"
    assert a["status"] == "draft" and a["purpose"] == "personal"
    listed = logged_in.get("/api/bundles").json()
    assert [x["bundle_no"] for x in listed] == [b["bundle_no"], a["bundle_no"]]


def test_create_bundle_bad_purpose(logged_in):
    assert logged_in.post("/api/bundles", json={"purpose": "other"}).status_code == 400


def test_bundles_need_login(client):
    assert client.get("/api/bundles").status_code in (401, 503)


def test_other_users_bundle_hidden(client, user):
    make_user("me")
    login(client, "mom")
    b = new_bundle(client)
    login(client, "me")
    assert client.get(f"/api/bundles/{b['id']}").status_code == 404
    assert client.get("/api/bundles").json() == []
    assert client.post(f"/api/bundles/{b['id']}/excel").status_code == 404


# ---------------------------------------------------------------- 주문 넣고 빼기


def test_add_and_remove_orders(logged_in):
    b = new_bundle(logged_in)
    o1 = make_order(items=2)
    o2 = make_order(pdd_order_no="000000-000000002")

    detail = logged_in.get(f"/api/bundles/{b['id']}").json()
    assert {o["id"] for o in detail["available_orders"]} == {o1, o2}
    assert detail["orders"] == []

    r = add(logged_in, b["id"], o1, o2)
    assert r.status_code == 200, r.text
    detail = r.json()
    assert [o["id"] for o in detail["orders"]] == [o1, o2]
    assert detail["available_orders"] == []
    assert detail["order_count"] == 2
    # 25.5*2 + 5 + 25.5 + 5 = 86.5
    assert detail["total_cny"] == "86.50"
    assert detail["approx_usd"] == "12"

    r = logged_in.delete(f"/api/bundles/{b['id']}/orders/{o1}")
    assert r.status_code == 200
    assert [o["id"] for o in r.json()["orders"]] == [o2]
    with SessionLocal() as s:
        assert s.get(models.Order, o1).bundle_id is None


def test_add_mixed_purpose_blocked(logged_in):
    b = new_bundle(logged_in)
    business = make_order(purpose="business")
    r = add(logged_in, b["id"], business)
    assert r.status_code == 400
    assert "용도" in r.json()["detail"]
    # 같은 용도 목록에도 안 보인다
    assert logged_in.get(f"/api/bundles/{b['id']}").json()["available_orders"] == []


def test_add_other_users_order_blocked(client, user):
    make_user("me")
    other = make_order(owner="me")
    login(client, "mom")
    b = new_bundle(client)
    assert add(client, b["id"], other).status_code == 404
    with SessionLocal() as s:
        assert s.get(models.Order, other).bundle_id is None


def test_add_order_in_other_bundle_blocked(logged_in):
    a = new_bundle(logged_in)
    b = new_bundle(logged_in)
    o = make_order()
    assert add(logged_in, a["id"], o).status_code == 200
    r = add(logged_in, b["id"], o)
    assert r.status_code == 400
    assert "다른 묶음" in r.json()["detail"]
    # 이미 들어 있는 묶음에 다시 넣는 건 괜찮다
    assert add(logged_in, a["id"], o).status_code == 200


def test_add_unpaid_order_blocked(logged_in):
    b = new_bundle(logged_in)
    o = make_order(status="draft")
    assert add(logged_in, b["id"], o).status_code == 400


def test_change_after_excel_goes_back_to_draft(logged_in):
    setup_settings(logged_in)
    b = new_bundle(logged_in)
    o1, o2 = make_order(), make_order(pdd_order_no="000000-000000002")
    add(logged_in, b["id"], o1)
    assert logged_in.post(f"/api/bundles/{b['id']}/excel").status_code == 200
    assert logged_in.get(f"/api/bundles/{b['id']}").json()["status"] == "excel_made"
    assert add(logged_in, b["id"], o2).json()["status"] == "draft"


def test_applied_bundle_is_locked(logged_in):
    setup_settings(logged_in)
    b = new_bundle(logged_in)
    o1, o2 = make_order(), make_order(pdd_order_no="000000-000000002")
    add(logged_in, b["id"], o1)
    # 엑셀 전에는 '올렸어요'를 못 누른다
    assert logged_in.put(f"/api/bundles/{b['id']}", json={"status": "applied"}).status_code == 400
    logged_in.post(f"/api/bundles/{b['id']}/excel")
    r = logged_in.put(f"/api/bundles/{b['id']}", json={"status": "applied"})
    assert r.status_code == 200 and r.json()["status"] == "applied"
    assert add(logged_in, b["id"], o2).status_code == 400
    assert logged_in.delete(f"/api/bundles/{b['id']}/orders/{o1}").status_code == 400
    assert logged_in.put(f"/api/bundles/{b['id']}", json={"ship_method": 31}).status_code == 400
    assert logged_in.post(f"/api/bundles/{b['id']}/excel").status_code == 400
    assert logged_in.delete(f"/api/bundles/{b['id']}").status_code == 400
    # 상태 마음대로 못 바꾼다
    assert logged_in.put(f"/api/bundles/{b['id']}", json={"status": "shipping_paid"}).status_code == 400


def test_delete_draft_bundle_releases_orders(logged_in):
    b = new_bundle(logged_in)
    o = make_order()
    add(logged_in, b["id"], o)
    assert logged_in.delete(f"/api/bundles/{b['id']}").status_code == 200
    with SessionLocal() as s:
        assert s.get(models.Order, o).bundle_id is None
        assert s.get(models.Bundle, b["id"]) is None


def test_update_note_and_ship_method(logged_in):
    b = new_bundle(logged_in)
    r = logged_in.put(f"/api/bundles/{b['id']}", json={"note": " 엄마 겨울옷 ", "ship_method": 31})
    assert r.status_code == 200
    data = r.json()
    assert data["note"] == "엄마 겨울옷"
    assert data["effective_ship_method"] == 31 and data["ship_method_auto"] is False
    assert logged_in.put(f"/api/bundles/{b['id']}", json={"ship_method": 28}).status_code == 400
    data = logged_in.put(f"/api/bundles/{b['id']}", json={"ship_method": None}).json()
    assert data["ship_method_auto"] is True and data["effective_ship_method"] == 29


# ---------------------------------------------------------------- 검사


def test_detail_check_shows_missing_and_warnings(logged_in):
    b = new_bundle(logged_in)
    o = make_order()
    with SessionLocal() as s:
        s.get(models.Order, o).items[0].unit_price_cny = Decimal("2000")  # 약 280달러
        s.commit()
    detail = add(logged_in, b["id"], o).json()
    check = detail["check"]
    assert check["can_download"] is False
    assert any("개인통관고유부호" in m for m in check["missing"])
    assert not any("수취인" in m for m in check["missing"])  # 기본은 에이셉에 저장된 배송지
    assert any("150달러" in w for w in check["warnings"])
    assert check["errors"] == []

    setup_settings(logged_in)
    check = logged_in.get(f"/api/bundles/{b['id']}").json()["check"]
    assert check["missing"] == [] and check["can_download"] is True  # 알림은 막지 않는다


def test_missing_tracking_can_be_added_but_blocks_excel(logged_in):
    setup_settings(logged_in)
    b = new_bundle(logged_in)
    ok = make_order(pdd_order_no="SAMPLE-0001")
    missing = make_order(pdd_order_no="SAMPLE-0002", tracking_no="", items=2)
    bad = make_order(pdd_order_no="", tracking_no="SF12")

    available = logged_in.get(f"/api/bundles/{b['id']}").json()["available_orders"]
    by_id = {o["id"]: o for o in available}
    assert by_id[ok]["tracking_problem"] is None
    assert by_id[missing]["tracking_problem"] == "missing"
    assert by_id[bad]["tracking_problem"] == "invalid"

    r = add(logged_in, b["id"], ok, missing, bad)
    assert r.status_code == 200  # 넣을 수는 있다
    detail = r.json()
    assert detail["tracking_problem_count"] == 2
    errors = detail["check"]["errors"]
    no = b["bundle_no"]
    # 한 주문의 물건 두 줄이어도 한 번만
    assert sum(e.startswith(f"묶음 {no} 주문 SAMPLE-0002: 운송장 번호가 없어요") for e in errors) == 1
    # 주문번호가 없으면 첫 물건 이름으로
    assert any(e.startswith(f"묶음 {no} 주문 Cotton T-shirt 1: 운송장 번호 형식") for e in errors)
    assert detail["check"]["can_download"] is False
    assert logged_in.get("/api/bundles").json()[0]["tracking_problem_count"] == 2

    r = logged_in.post(f"/api/bundles/{b['id']}/excel")
    assert r.status_code == 400
    assert any("미트레킹 입고대기" in p for p in r.json()["problems"])

    logged_in.delete(f"/api/bundles/{b['id']}/orders/{missing}")
    logged_in.delete(f"/api/bundles/{b['id']}/orders/{bad}")
    assert logged_in.post(f"/api/bundles/{b['id']}/excel").status_code == 200


def test_detail_check_item_errors(logged_in):
    setup_settings(logged_in)
    b = new_bundle(logged_in)
    o = make_order()
    with SessionLocal() as s:
        s.get(models.Order, o).items[0].hs_no = None
        s.commit()
    detail = add(logged_in, b["id"], o).json()
    assert any("품목번호" in e for e in detail["check"]["errors"])
    assert detail["check"]["can_download"] is False
    r = logged_in.post(f"/api/bundles/{b['id']}/excel")
    assert r.status_code == 400
    assert any("품목번호" in p for p in r.json()["problems"])


def test_empty_bundle_cannot_download(logged_in):
    setup_settings(logged_in)
    b = new_bundle(logged_in)
    assert logged_in.get(f"/api/bundles/{b['id']}").json()["check"]["can_download"] is False
    assert logged_in.post(f"/api/bundles/{b['id']}/excel").status_code == 400


# ---------------------------------------------------------------- 엑셀 받기


def test_excel_success(logged_in):
    setup_settings(logged_in)
    b = new_bundle(logged_in)
    o1 = make_order(items=2, local_shipping_cny=Decimal("5"))
    o2 = make_order(pdd_order_no="000000-000000002", tracking_no="YT0000000002", local_shipping_cny=Decimal("0"))
    add(logged_in, b["id"], o1, o2)

    r = logged_in.post(f"/api/bundles/{b['id']}/excel")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/vnd.ms-excel")
    assert f'filename="asap_{b["bundle_no"]}.xls"' in r.headers["content-disposition"]

    sheet = sheet_of(r.content)
    rows = range(2, 5)
    assert sheet.nrows == 5
    for row in rows:
        assert cell(sheet, row, "B") == b["bundle_no"]
        assert cell(sheet, row, "H") == 29
        assert cell(sheet, row, "AN") == FAKE_CUSTOMS_NO
        assert cell(sheet, row, "AF") == "홍길동"
        assert cell(sheet, row, "AH") == "01234"
    # 운송장·주문번호는 그 주문의 모든 물건 줄에
    assert [cell(sheet, row, "U") for row in rows] == ["SF0000000001", "SF0000000001", "YT0000000002"]
    assert [cell(sheet, row, "V") for row in rows] == ["000000-000000001", "000000-000000001", "000000-000000002"]
    # 중국 내 배송비는 첫 물건 줄에만
    assert [cell(sheet, row, "AB") for row in rows] == [5, 0, 0]
    assert [cell(sheet, row, "O") for row in rows] == ["Cotton T-shirt 1", "Cotton T-shirt 2", "Cotton T-shirt 1"]
    assert cell(sheet, 2, "R") == 25.5

    detail = logged_in.get(f"/api/bundles/{b['id']}").json()
    assert detail["status"] == "excel_made"
    assert detail["effective_ship_method"] == 29
    assert logged_in.get("/api/asap/settings").json()["last_ship_method"] == 29
    # 엑셀 받은 뒤 상세 응답에도 통관번호 원문은 없다
    assert FAKE_CUSTOMS_NO not in logged_in.get(f"/api/bundles/{b['id']}").text


def test_excel_with_saved_address_leaves_recipient_blank(logged_in):
    # 기본: 에이셉에 저장된 배송지를 쓴다. 수취인 칸(AF~AM)은 비우고 통관번호(AN)만 적는다.
    data = logged_in.put("/api/asap/settings", json={"personal_customs_no": FAKE_CUSTOMS_NO}).json()
    assert data["use_saved_address"] is True
    b = new_bundle(logged_in)
    add(logged_in, b["id"], make_order())
    check = logged_in.get(f"/api/bundles/{b['id']}").json()["check"]
    assert check["missing"] == [] and check["can_download"] is True
    r = logged_in.post(f"/api/bundles/{b['id']}/excel")
    assert r.status_code == 200, r.text
    sheet = sheet_of(r.content)
    for letters in ("AF", "AG", "AH", "AI", "AJ", "AK", "AL", "AM"):
        assert cell(sheet, 2, letters) == ""
    assert cell(sheet, 2, "AN") == FAKE_CUSTOMS_NO
    assert cell(sheet, 2, "U") == "SF0000000001"


def test_direct_recipient_must_be_complete(logged_in):
    # 직접 적기(한 칸이라도 적음)를 고르면 지금처럼 모든 칸이 있어야 한다
    data = logged_in.put(
        "/api/asap/settings", json={"personal_customs_no": FAKE_CUSTOMS_NO, "recipient_name": "홍길동"}
    ).json()
    assert data["use_saved_address"] is False
    b = new_bundle(logged_in)
    add(logged_in, b["id"], make_order())
    r = logged_in.post(f"/api/bundles/{b['id']}/excel")
    assert r.status_code == 400
    assert any("수취인" in p or "주소" in p for p in r.json()["problems"])
    assert FAKE_CUSTOMS_NO not in r.text
    assert logged_in.get(f"/api/bundles/{b['id']}").json()["status"] == "draft"


def test_switch_back_to_saved_address(logged_in):
    setup_settings(logged_in)
    assert logged_in.get("/api/asap/settings").json()["use_saved_address"] is False
    data = logged_in.put("/api/asap/settings", json={"use_saved_address": True}).json()
    assert data["use_saved_address"] is True
    assert data["recipient_name"] == "" and data["phone"] == ""
    assert data["personal_customs_no_masked"] == "P*********123"  # 통관번호는 그대로


def test_excel_fails_without_customs_no(logged_in):
    logged_in.put("/api/asap/settings", json=RECIPIENT)
    b = new_bundle(logged_in)
    add(logged_in, b["id"], make_order())
    r = logged_in.post(f"/api/bundles/{b['id']}/excel")
    assert r.status_code == 400
    assert any("개인통관고유부호" in p for p in r.json()["problems"])


def test_excel_business_blocked(logged_in):
    setup_settings(logged_in)
    b = new_bundle(logged_in, purpose="business")
    o = make_order(purpose="business")
    assert add(logged_in, b["id"], o).status_code == 200
    detail = logged_in.get(f"/api/bundles/{b['id']}").json()
    assert detail["check"]["can_download"] is False
    assert any("판매용" in e for e in detail["check"]["errors"])
    r = logged_in.post(f"/api/bundles/{b['id']}/excel")
    assert r.status_code == 400
    assert any("판매용" in p for p in r.json()["problems"])
    assert FAKE_CUSTOMS_NO not in r.text
    assert logged_in.get(f"/api/bundles/{b['id']}").json()["status"] == "draft"


def test_ports_alternate(logged_in):
    setup_settings(logged_in)
    a = new_bundle(logged_in)
    b = new_bundle(logged_in)
    add(logged_in, a["id"], make_order())
    add(logged_in, b["id"], make_order(pdd_order_no="000000-000000002"))

    assert logged_in.get(f"/api/bundles/{a['id']}").json()["effective_ship_method"] == 29
    ra = logged_in.post(f"/api/bundles/{a['id']}/excel")
    assert cell(sheet_of(ra.content), 2, "H") == 29

    assert logged_in.get(f"/api/bundles/{b['id']}").json()["effective_ship_method"] == 31
    rb = logged_in.post(f"/api/bundles/{b['id']}/excel")
    assert cell(sheet_of(rb.content), 2, "H") == 31
    assert logged_in.get("/api/asap/settings").json()["last_ship_method"] == 31

    # 같은 묶음을 다시 받아도 항구는 그대로다
    ra2 = logged_in.post(f"/api/bundles/{a['id']}/excel")
    assert cell(sheet_of(ra2.content), 2, "H") == 29


def test_chosen_port_is_used(logged_in):
    setup_settings(logged_in)
    b = new_bundle(logged_in)
    add(logged_in, b["id"], make_order())
    logged_in.put(f"/api/bundles/{b['id']}", json={"ship_method": 31})
    r = logged_in.post(f"/api/bundles/{b['id']}/excel")
    assert cell(sheet_of(r.content), 2, "H") == 31
