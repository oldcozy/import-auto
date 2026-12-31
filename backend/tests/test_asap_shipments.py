"""배송 상태 읽기(서버)와 배송내역 API·할 일 테스트. 실제 Aside·에이셉에는 접속하지 않는다.

알림 키가 없으므로 notify는 notify._sent_for_tests에 남는다.
"""

import json
from datetime import datetime, timedelta

import pytest

from app import models, notify, schedule, told
from app.asap import status
from app.db import SessionLocal
from tests.conftest import login, make_user
from tests.test_asap_bundles import FAKE_CUSTOMS_NO, RECIPIENT, add, make_order, new_bundle, setup_settings
from tests.test_asap_jobs import fake  # noqa: F401  (fake는 fixture)
from tests.test_asap_upload import AGENT, set_profile

GR = "GR0000000001"


@pytest.fixture(autouse=True)
def clear_sent():
    notify._sent_for_tests.clear()
    told.reset_for_tests()  # '한 번만' 기록이 다음 시험으로 넘어가지 않게(상자 id가 다시 1부터다)
    yield


def applied_bundle(client, pdd_order_no="SAMPLE-0001") -> dict:
    """에이셉에 신청한(applied) 묶음 하나."""
    b = new_bundle(client)
    add(client, b["id"], make_order(pdd_order_no=pdd_order_no, tracking_no="SF0000000000001"))
    assert client.post(f"/api/bundles/{b['id']}/excel").status_code == 200
    r = client.put(f"/api/bundles/{b['id']}", json={"status": "applied"})
    assert r.json()["status"] == "applied"
    return b


@pytest.fixture
def shipping(logged_in):
    set_profile()
    setup_settings(logged_in)
    return logged_in, applied_bundle(logged_in)


def claim_status(client) -> dict:
    r = client.post("/api/agent/jobs/claim", json={"kinds": ["asap_status"]}, headers=AGENT)
    job = r.json()["job"]
    assert job is not None and job["kind"] == "asap_status"
    return job


def send(client, job_id: int, result: dict, status_: str = "done", message: str = ""):
    r = client.post(
        f"/api/agent/jobs/{job_id}/result",
        json={"status": status_, "result": result, "message": message},
        headers=AGENT,
    )
    assert r.status_code == 200, r.text


def read(bundle_id: int, **kw) -> dict:
    base = {"bundle_id": bundle_id, "found": True, "state_text": "입고대기"}
    base.update(kw)
    return {"stage": "read", "bundles": [base]}


def bundle_row(bundle_id: int) -> models.Bundle:
    with SessionLocal() as s:
        return s.get(models.Bundle, bundle_id)


def sent_titles() -> list[str]:
    return [n["title"] for n in notify._sent_for_tests]


# ---------------------------------------------------------------- 작업 만들기


def test_applied_at_recorded_and_cleared(shipping):
    client, b = shipping
    assert bundle_row(b["id"]).applied_at is not None
    client.put(f"/api/bundles/{b['id']}", json={"status": "excel_made"})
    assert bundle_row(b["id"]).applied_at is None


def test_schedule_registered_three_times_a_day():
    assert "asap_status" in schedule._tasks
    assert schedule._tasks["asap_status"][0] == ["09:00", "13:00", "18:00"]


def test_scheduled_run_enqueues_once_per_user_with_profile(shipping):
    client, b = shipping
    make_user("me")  # 프로필·묶음 없음 → 건너뜀
    with SessionLocal() as s:
        status.run_scheduled(s)
        status.run_scheduled(s)  # 진행 중이면 새로 만들지 않는다
        s.commit()
        jobs = s.query(models.Job).filter_by(kind="asap_status").all()
    assert len(jobs) == 1
    payload = json.loads(jobs[0].payload)
    assert payload["bundles"][0]["bundle_id"] == b["id"]
    assert payload["bundles"][0]["tracking_nos"] == ["SF0000000000001"]
    for secret in [FAKE_CUSTOMS_NO, *RECIPIENT.values()]:
        assert secret not in jobs[0].payload


def test_refresh_now(shipping):
    client, b = shipping
    r = client.post("/api/shipments/refresh")
    assert r.status_code == 200
    assert r.json()["status_job"]["status"] == "queued"
    assert client.post("/api/shipments/refresh").status_code == 200  # 같은 작업
    with SessionLocal() as s:
        assert s.query(models.Job).filter_by(kind="asap_status").count() == 1


def test_refresh_needs_profile_and_bundles(logged_in):
    assert logged_in.post("/api/shipments/refresh").status_code == 400  # 프로필 없음
    set_profile()
    r = logged_in.post("/api/shipments/refresh")
    assert r.status_code == 400 and "신청한 상자" in r.json()["detail"]


# ---------------------------------------------------------------- 결과 반영·알림


def test_arrival_then_payment_then_shipped(shipping):
    client, b = shipping
    client.post("/api/shipments/refresh")
    send(
        client,
        claim_status(client)["id"],
        read(b["id"], state_text="입고완료", arrived_count=1, photos=["https://asap-china.com/data/p1.jpg"], weight_text="3.2kg"),
    )
    row = bundle_row(b["id"])
    assert row.status == "arrived" and row.arrived_at is not None and row.asap_state == "입고완료"
    assert json.loads(row.photos_json) == ["https://asap-china.com/data/p1.jpg"]
    assert sent_titles() == ["중국 창고에 도착했어요"]
    assert notify._sent_for_tests[0]["url"] == f"/shipments#box-{b['id']}"

    client.post("/api/shipments/refresh")
    send(client, claim_status(client)["id"], read(b["id"], state_text="결제대기", fee_text="27,450KRW"))
    assert bundle_row(b["id"]).status == "payment_wait"
    note = notify._sent_for_tests[-1]
    assert note["title"] == "배송비를 결제해 주세요"
    assert "27,450KRW" in note["body"] and "보관료" in note["body"] and "에이셉에서" in note["body"]

    client.post("/api/shipments/refresh")
    send(
        client,
        claim_status(client)["id"],
        read(b["id"], state_text="출고완료", kr_carrier="CJ대한통운", kr_tracking_nos=["000000000001", "000000000002"]),
    )
    row = bundle_row(b["id"])
    assert row.status == "shipped" and row.shipped_at is None  # 출고일을 못 읽으면 비워 둔다
    assert row.kr_tracking_no == "000000000001,000000000002"
    assert notify._sent_for_tests[-1]["title"] == "한국으로 출발했어요"
    assert "CJ대한통운 000000000001" in notify._sent_for_tests[-1]["body"]


def test_no_notice_without_change_and_never_backwards(shipping):
    client, b = shipping
    client.post("/api/shipments/refresh")
    send(client, claim_status(client)["id"], read(b["id"], state_text="출고완료"))
    count = len(notify._sent_for_tests)
    client.post("/api/shipments/refresh")
    send(client, claim_status(client)["id"], read(b["id"], state_text="입고완료"))  # 뒤로 가지 않는다
    assert bundle_row(b["id"]).status == "shipped"
    assert len(notify._sent_for_tests) == count


def test_kr_tracking_alone_does_not_mean_shipped(shipping):
    """단계 글을 못 읽었으면 한국 운송장이 있어도 상태를 바꾸지 않는다(에이셉은 입고대기 때부터 번호를 붙여 둔다)."""
    client, b = shipping
    client.post("/api/shipments/refresh")
    send(client, claim_status(client)["id"], read(b["id"], state_text="", kr_tracking_nos=["000000000003"]))
    row = bundle_row(b["id"])
    assert row.status == "applied" and row.kr_tracking_no == "000000000003"
    assert sent_titles() == [] or "한국으로 출발했어요" not in sent_titles()


def test_read_values_are_filtered(shipping):
    client, b = shipping
    client.post("/api/shipments/refresh")
    send(
        client,
        claim_status(client)["id"],
        read(
            b["id"],
            photos=["javascript:alert(1)", "https://asap-china.com/data/ok.jpg", 5],
            kr_tracking_nos=["010-1234", "abc"],  # 전화번호 같은 짧은 숫자·글자는 버린다
            state_text="입고대기" + "x" * 100,
            secret_name="홍길동",
        ),
    )
    row = bundle_row(b["id"])
    assert json.loads(row.photos_json) == ["https://asap-china.com/data/ok.jpg"]
    assert row.kr_tracking_no == "" and row.status == "applied"
    assert len(row.asap_state) == 50


def test_not_found_and_foreign_bundles_ignored(shipping):
    client, b = shipping
    other = new_bundle(client)  # draft, 작업에 없음
    client.post("/api/shipments/refresh")
    job = claim_status(client)
    send(
        client,
        job["id"],
        {"stage": "read", "bundles": [{"bundle_id": b["id"], "found": False}, {"bundle_id": other["id"], "found": True, "state_text": "출고완료"}]},
    )
    assert bundle_row(b["id"]).status == "applied" and bundle_row(b["id"]).asap_synced_at is None  # 마지막으로 보인 시각
    assert bundle_row(other["id"]).status == "draft"


def test_failed_job_changes_nothing(shipping):
    client, b = shipping
    client.post("/api/shipments/refresh")
    send(client, claim_status(client)["id"], {"stage": "login", "need_admin": True}, status_="failed", message="로그인")
    assert bundle_row(b["id"]).status == "applied"


# ---------------------------------------------------------------- 배송내역 화면 API


def _ship(client, b):
    client.post("/api/shipments/refresh")
    send(
        client,
        claim_status(client)["id"],
        read(b["id"], state_text="출고완료", kr_carrier="CJ대한통운", kr_tracking_nos=["000000000001"]),
    )


def test_shipments_list_and_received(shipping):
    client, b = shipping
    data = client.get("/api/shipments").json()
    assert [x["id"] for x in data["active"]] == [b["id"]] and data["received"] == []
    assert data["check_times"] == ["09:00", "13:00", "18:00"]
    # 출고 전에는 [받았어요] 못 누름
    assert client.post(f"/api/shipments/{b['id']}/received").status_code == 400

    _ship(client, b)
    item = client.get("/api/shipments").json()["active"][0]
    assert item["kr_tracking"][0]["number"] == "000000000001"
    assert item["kr_tracking"][0]["url"].startswith("https://trace.cjlogistics.com/")

    data = client.post(f"/api/shipments/{b['id']}/received").json()
    assert data["active"] == [] and data["received"][0]["id"] == b["id"]
    assert data["received"][0]["received_at"]
    # 상태 읽기가 와도 받은 것은 그대로
    data = client.delete(f"/api/shipments/{b['id']}/received").json()
    assert data["active"][0]["status"] == "shipped" and data["active"][0]["received_at"] is None


def test_shipments_other_user(client, user):
    make_user("me")
    login(client, "mom")
    setup_settings(client)
    b = applied_bundle(client)
    login(client, "me")
    assert client.get("/api/shipments").json()["active"] == []
    assert client.post(f"/api/shipments/{b['id']}/received").status_code == 404


def test_draft_bundle_is_not_a_shipment(logged_in):
    b = new_bundle(logged_in)
    assert logged_in.post(f"/api/shipments/{b['id']}/received").status_code == 400


# ---------------------------------------------------------------- 처음 화면 할 일


def todo(client) -> list[dict]:
    return client.get("/api/asap/todo").json()["items"]


def test_todo_photos_fee_and_receive(shipping):
    client, b = shipping
    client.post("/api/shipments/refresh")
    send(client, claim_status(client)["id"], read(b["id"], state_text="입고완료"))
    [photo] = [i for i in todo(client) if "사진" in i["title"]]
    assert photo["level"] == "action" and photo["url"] == f"/shipments#box-{b['id']}"

    client.post("/api/shipments/refresh")
    send(client, claim_status(client)["id"], read(b["id"], state_text="결제대기", fee_text="27,450KRW"))
    [fee] = [i for i in todo(client) if "배송비" in i["title"]]
    assert fee["level"] == "action" and "27,450KRW" in fee["detail"]
    assert fee["url"] == f"/shipments#box-{b['id']}"

    _ship(client, b)
    [coming] = [i for i in todo(client) if "오는 중인 상자 1개" in i["title"]]
    assert coming["level"] == "wait"
    with SessionLocal() as s:
        s.get(models.Bundle, b["id"]).shipped_at = datetime.now() - timedelta(days=8)
        s.commit()
    [ask] = [i for i in todo(client) if "받았는지 확인할 상자 1개" in i["title"]]
    assert ask["level"] == "action" and ask["url"] == "/shipments"
    client.post(f"/api/shipments/{b['id']}/received")
    assert not any(i["url"].startswith("/shipments") for i in todo(client))


def test_status_rules():
    assert status.status_for("미트레킹 입고대기") == "applied"
    assert status.status_for("입고완료") == "arrived"
    assert status.status_for("무게측정") == "arrived"
    assert status.status_for("결제대기") == "payment_wait"
    assert status.status_for("결제확인중") == "shipping_paid"
    assert status.status_for("출고준비") == "shipping_paid"
    assert status.status_for("출고완료") == "shipped"
    assert status.status_for("모르는 글") is None


def test_shipment_card_title_and_item_images(shipping):
    client, b = shipping
    with SessionLocal() as s:
        bundle = s.get(models.Bundle, b["id"])
        order = bundle.orders[0]
        order.items[0].name_en = "Golf handbag"
        order.items[0].image_url = "https://img.example.com/a.jpg"
        order.items.append(models.OrderItem(title="棉T恤 很长的名字" * 5, unit_price_cny=1, qty=1,
                                            image_url="https://img.example.com/b.jpg"))
        order.items.append(models.OrderItem(title="帽子", unit_price_cny=1, qty=1, image_url="https://img.example.com/a.jpg"))
        order.items.append(models.OrderItem(title="袜子", unit_price_cny=1, qty=1, image_url="javascript:alert(1)"))
        s.commit()
    card = client.get("/api/shipments").json()["active"][0]
    assert card["title"] == "Golf handbag 외 3개"
    assert card["item_images"] == ["https://img.example.com/a.jpg", "https://img.example.com/b.jpg"]
    assert card["item_image_count"] == 2
    with SessionLocal() as s:
        items = s.get(models.Bundle, b["id"]).orders[0].items
        assert status.item_name(items[1]).endswith("…") and len(status.item_name(items[1])) == status.NAME_LIMIT


def test_shipment_order_days(shipping):
    """카드 머리 주문일: 핀둬둬 주문번호 앞 6자리, 모양이 다르면 앱에 적힌 날."""
    client, b = shipping
    with SessionLocal() as s:
        bundle = s.get(models.Bundle, b["id"])
        bundle.orders[0].pdd_order_no = "261125-123456789"
        s.commit()
        assert status.order_day(bundle.orders[0]).isoformat() == "2026-11-25"
        other = models.Order(owner_id=bundle.owner_id, pdd_order_no="모양다름")
        other.created_at = datetime(2026, 11, 28, 10, 0)
        assert status.order_day(other).isoformat() == "2026-11-28"
    card = client.get("/api/shipments").json()["active"][0]
    assert card["ordered_from"] == "2026-11-25"
    assert card["ordered_to"] >= card["ordered_from"]


def test_shipment_title_without_items():
    bundle = models.Bundle(bundle_no="GR0000000009", orders=[])
    assert status.shipment_title(bundle).endswith("상자 · 물건 0개")
    assert status.shipment_images(bundle) == []


def test_shipments_box_name_items_and_is_admin(shipping):
    client, b = shipping
    data = client.get("/api/shipments").json()
    assert data["is_admin"] is False
    card = data["active"][0]
    assert card["box_name"].endswith("상자 · 물건 1개") and b["bundle_no"] not in card["box_name"]
    item = card["items"][0]
    assert len(card["items"]) == 1 and item["name"] == "Cotton T-shirt 1" and item["image_url"] == ""
    assert item["arrived"] is False and item["photos"] == [] and item["arrived_at"] is None


def test_todo_priority_and_buttons(shipping):
    client, b = shipping
    with SessionLocal() as s:
        user = s.query(models.User).filter_by(username="mom").one()
        bundle = s.get(models.Bundle, b["id"])
        found = {}
        for st in ("arrived", "payment_wait", "shipped"):
            bundle.status = st
            bundle.shipped_at = datetime.now() - timedelta(days=8)
            s.flush()
            [item] = status.shipment_todo(s, user)
            found[st] = (item["priority"], item["button"])
        s.rollback()
    assert found == {"arrived": (20, "사진 보기"), "payment_wait": (10, "결제 안내 보기"), "shipped": (50, "배송내역 보기")}


def test_available_count(logged_in):
    from tests.test_asap_bundles import make_order

    make_order(pdd_order_no="A", items=2)
    make_order(pdd_order_no="B", purpose="business")
    r = logged_in.get("/api/asap/available")
    assert r.status_code == 200
    assert r.json() == {"order_count": 1, "item_count": 2, "is_admin": False, "settings_missing": True}


def test_new_box_name_uses_today(logged_in):
    b = logged_in.post("/api/bundles", json={"purpose": "personal"}).json()
    now = datetime.now()
    assert b["box_name"] == f"{now.month}월 {now.day}일 상자 · 물건 0개"


def test_names_prefer_korean_and_money_in_won(shipping):
    client, b = shipping
    with SessionLocal() as s:
        item = s.get(models.Bundle, b["id"]).orders[0].items[0]
        item.name_ko = "면 티셔츠"
        s.commit()
    card = client.get("/api/shipments").json()["active"][0]
    assert card["title"] == "면 티셔츠" and card["items"][0]["name"] == "면 티셔츠"
    assert card["approx_krw"].replace(",", "").isdigit()
    detail = client.get(f"/api/bundles/{b['id']}").json()
    assert detail["orders"][0]["items"][0]["name_ko"] == "면 티셔츠"
    assert detail["approx_krw"] and detail["orders"][0]["approx_krw"] and detail["orders"][0]["items"][0]["unit_price_krw"]


def test_receive_check_is_one_card(shipping):
    client, b = shipping
    with SessionLocal() as s:
        user = s.query(models.User).filter_by(username="mom").one()
        first = s.get(models.Bundle, b["id"])
        first.status = "shipped"
        first.shipped_at = datetime.now() - timedelta(days=9)
        s.add(models.Bundle(owner_id=user.id, bundle_no="GR0000000002", status="shipped",
                            shipped_at=datetime.now() - timedelta(days=10)))
        s.flush()
        items = status.shipment_todo(s, user)
        s.rollback()
    assert [i["title"] for i in items] == ["받았는지 확인할 상자 2개"]


# ---------------------------------------------------------------- 물건(운송장)별 입고와 입고 사진(2026-11-30)

PHOTO = "https://asap-china.com/data/member/xx/fake0000"
NINE = [f"SF00000000000{i:02d}" for i in range(1, 10)]


def nine_order_bundle(client) -> dict:
    """주문 9개(운송장 9개)를 넣고 신청한 묶음."""
    b = new_bundle(client)
    ids = [make_order(pdd_order_no=f"SAMPLE-{i:04d}", tracking_no=t) for i, t in enumerate(NINE)]
    add(client, b["id"], *ids)
    assert client.post(f"/api/bundles/{b['id']}/excel").status_code == 200
    assert client.put(f"/api/bundles/{b['id']}", json={"status": "applied"}).json()["status"] == "applied"
    return b


def item(t: str, code: str, arrived: bool, photos=()) -> dict:
    return {"it_code": code, "tracking": t, "arrived": arrived, "photos": list(photos)}


def test_nine_orders_two_arrived_photos_on_orders(logged_in):
    client = logged_in
    set_profile()
    setup_settings(client)
    b = nine_order_bundle(client)
    items = [item(t, f"IT00000000{i:02d}", False) for i, t in enumerate(NINE)]
    items[4] = item(NINE[4], "IT0000000004", True, [f"{PHOTO}_IT0000000004_{n}.jpg" for n in (1, 2, 3)])
    # 다른 물건 번호가 든 사진·국기·핀둬둬 사진은 서버도 버린다
    items[5] = item(NINE[5], "IT0000000005", True, [f"{PHOTO}_IT0000000005_1.png", f"{PHOTO}_IT0000000004_1.jpg",
                                                    "https://asap-china.com/img/cn_co.gif"])
    client.post("/api/shipments/refresh")
    send(client, claim_status(client)["id"], read(
        b["id"], state_text="입고대기", arrived_count=1, items=items,
        photos=[f"{PHOTO}_box_1.jpg", "https://img.pddpic.com/mms-goods-image/x.jpeg"]))
    row = bundle_row(b["id"])
    assert row.arrived_count == 2  # 입고된 주문 수(연결기가 보낸 1이 아니라)
    assert row.status == "arrived"  # 단계 글이 입고대기여도 물건이 들어왔으면 창고 도착
    assert json.loads(row.photos_json) == [f"{PHOTO}_box_1.jpg"]
    with SessionLocal() as s:
        orders = {o.tracking_no: o for o in s.query(models.Order).filter_by(bundle_id=b["id"])}
        assert [t for t in NINE if orders[t].asap_arrived_at] == [NINE[4], NINE[5]]
        assert json.loads(orders[NINE[4]].asap_photos_json) == [f"{PHOTO}_IT0000000004_{n}.jpg" for n in (1, 2, 3)]
        assert json.loads(orders[NINE[5]].asap_photos_json) == [f"{PHOTO}_IT0000000005_1.png"]
        assert json.loads(orders[NINE[0]].asap_photos_json) == []

    card = client.get("/api/shipments").json()["active"][0]
    assert card["order_count"] == 9 and card["arrived_count"] == 2
    assert [i["arrived"] for i in card["items"]] == [n in (4, 5) for n in range(9)]
    assert card["items"][4]["photos"] == [f"{PHOTO}_IT0000000004_{n}.jpg" for n in (1, 2, 3)]
    assert card["photos"] == [f"{PHOTO}_box_1.jpg"]

    # 일부만 왔으면 알림·홈 할 일·홈 상자 줄에 '9개 중 2개'(다 온 것처럼 보이지 않게, 2026-12-01 사용자)
    assert sent_titles()[-1] == "중국 창고에 9개 중 2개 도착했어요"
    home = client.get("/api/home").json()
    assert any(i["title"] == "중국 창고에 9개 중 2개 도착했어요" for i in home["items"])
    assert home["shipping"]["boxes"][0]["text"] == "9개 중 2개 창고 도착"

    detail = client.get(f"/api/bundles/{b['id']}").json()
    assert detail["arrival"]["arrived_count"] == 2 and detail["arrival"]["order_count"] == 9
    assert detail["arrival"]["items"] == card["items"]

    # 다음 읽기에서 '아직'으로 보여도 입고는 되돌리지 않는다
    items[4] = item(NINE[4], "IT0000000004", False)
    client.post("/api/shipments/refresh")
    send(client, claim_status(client)["id"], read(b["id"], items=items))
    assert bundle_row(b["id"]).arrived_count == 2


def test_weighing_means_all_items_arrived(logged_in):
    """무게측정부터는 물건 줄에 '입고완료' 글이 없다. 사진 없이 늦게 온 물건도 도착으로(2026-12-01 실제: 모자)."""
    client = logged_in
    set_profile()
    setup_settings(client)
    b = nine_order_bundle(client)
    items = [item(t, f"IT00000000{i:02d}", i != 7) for i, t in enumerate(NINE)]
    client.post("/api/shipments/refresh")
    send(client, claim_status(client)["id"], read(b["id"], state_text="부분입고", items=items))
    assert bundle_row(b["id"]).arrived_count == 8
    client.post("/api/shipments/refresh")
    send(client, claim_status(client)["id"], read(b["id"], state_text="무게측정", items=[item(t, f"IT00000000{i:02d}", False) for i, t in enumerate(NINE)]))
    assert bundle_row(b["id"]).arrived_count == 9
    card = client.get("/api/shipments").json()["active"][0]
    assert all(i["arrived"] for i in card["items"])


def test_nothing_arrived_and_old_junk_photos_hidden(shipping):
    client, b = shipping
    # 예전 연결기가 모은 국기·핀둬둬 사진이 묶음 사진에 남아 있어도 화면에는 안 보인다
    with SessionLocal() as s:
        s.get(models.Bundle, b["id"]).photos_json = json.dumps(
            ["https://asap-china.com/img/cn_co.gif", "https://img.pddpic.com/x.jpeg", f"{PHOTO}_old_1.jpg"])
        s.commit()
    client.post("/api/shipments/refresh")
    send(client, claim_status(client)["id"], read(b["id"], items=[item("SF0000000000001", "IT0000000001", False)]))
    row = bundle_row(b["id"])
    assert row.arrived_count == 0 and row.status == "applied"
    assert json.loads(row.photos_json) == []  # 물건별로 읽었으면 남은 사진으로 정리
    card = client.get("/api/shipments").json()["active"][0]
    assert card["items"][0]["arrived"] is False and card["photos"] == []


def test_old_junk_photos_filtered_on_display(shipping):
    client, b = shipping
    with SessionLocal() as s:
        s.get(models.Bundle, b["id"]).photos_json = json.dumps(
            ["https://asap-china.com/img/cn_co.gif", f"{PHOTO}_old_1.jpg"])
        s.commit()
    assert client.get("/api/shipments").json()["active"][0]["photos"] == [f"{PHOTO}_old_1.jpg"]
    assert client.get(f"/api/bundles/{b['id']}").json()["arrival"]["photos"] == [f"{PHOTO}_old_1.jpg"]


def test_draft_bundle_has_no_arrival(logged_in):
    b = new_bundle(logged_in)
    assert logged_in.get(f"/api/bundles/{b['id']}").json()["arrival"] is None


# ---------------------------------------------------------------- 미리 붙은 한국 운송장(2026-11-30 실제: 입고대기 때부터 머리에 CJ 번호)


def test_waiting_with_kr_tracking_stays_applied_and_hidden(shipping):
    client, b = shipping
    client.post("/api/shipments/refresh")
    send(client, claim_status(client)["id"], read(b["id"], state_text="입고대기", kr_carrier="CJ대한통운",
                                                  kr_tracking_nos=["000000000021"]))
    row = bundle_row(b["id"])
    assert row.status == "applied" and "한국으로 출발했어요" not in sent_titles()
    card = client.get("/api/shipments").json()["active"][0]
    assert card["kr_tracking"] == [] and card["kr_carrier"] == ""  # 출고 전에는 안 보인다

    # 단계 글이 있으면 모르는 글이어도 한국 번호로 출고라고 하지 않는다
    client.post("/api/shipments/refresh")
    send(client, claim_status(client)["id"], read(b["id"], state_text="처리중", kr_tracking_nos=["000000000021"]))
    assert bundle_row(b["id"]).status == "applied"


def test_arrived_with_kr_tracking_is_not_shipped(shipping):
    client, b = shipping
    client.post("/api/shipments/refresh")
    send(client, claim_status(client)["id"], read(b["id"], state_text="입고완료", kr_tracking_nos=["000000000022"]))
    assert bundle_row(b["id"]).status == "arrived"


def test_shipped_with_kr_tracking_shows_number(shipping):
    client, b = shipping
    client.post("/api/shipments/refresh")
    send(client, claim_status(client)["id"], read(b["id"], state_text="출고완료", kr_carrier="CJ대한통운",
                                                  kr_tracking_nos=["000000000023"]))
    assert bundle_row(b["id"]).status == "shipped"
    card = client.get("/api/shipments").json()["active"][0]
    assert card["kr_carrier"] == "CJ대한통운" and [t["number"] for t in card["kr_tracking"]] == ["000000000023"]


def test_stage_of_rules():
    assert status.stage_of("입고대기", ["000000000021"]) == "applied"
    assert status.stage_of("입고완료", ["000000000021"]) == "arrived"
    assert status.stage_of("출고완료", ["000000000021"]) == "shipped"
    assert status.stage_of("", ["000000000021"]) is None  # 운송장만으로는 출고로 보지 않는다
    assert status.stage_of("알 수 없는 글", ["000000000021"]) is None
    assert status.stage_of("", []) is None


def test_match_status_ignores_kr_tracking_when_stage_read():
    from datetime import date

    from app.asap import match

    today = date(2026, 11, 30)
    assert match.status_from("입고대기", ["000000000021"], None, today) == "applied"
    assert match.status_from("출고완료", ["000000000021"], None, today) == "shipped"
    assert match.status_from("", ["000000000021"], None, today) == "applied"  # 단계 글 없이 운송장만으로는 출고로 안 본다(2026-12-02)
    assert match.status_from("모르는 글", ["000000000021"], None, today) == "applied"


def test_weighing_flag_only_while_asap_weighs(shipping):
    """에이셉 '무게측정'이면 배송내역에 weighing=true(화면: '무게 재는 중 · 곧 배송비가 나와요'). 상태는 arrived 그대로(2026-12-02 사용자)."""
    client, b = shipping

    def card():
        return next(s for s in client.get("/api/shipments").json()["active"] if s["id"] == b["id"])

    client.post("/api/shipments/refresh")
    send(client, claim_status(client)["id"], read(b["id"], state_text="입고완료", arrived_count=1))
    assert card()["weighing"] is False
    client.post("/api/shipments/refresh")
    send(client, claim_status(client)["id"], read(b["id"], state_text="무게측정"))
    assert card()["status"] == "arrived" and card()["weighing"] is True
    client.post("/api/shipments/refresh")
    send(client, claim_status(client)["id"], read(b["id"], state_text="결제대기", fee_text="27,450KRW"))
    assert card()["status"] == "payment_wait" and card()["weighing"] is False


# ---------------------------------------------------------------- 못 찾은 상자(이슈 #39)


def set_bundle(bundle_id: int, **kw) -> None:
    with SessionLocal() as s:
        row = s.get(models.Bundle, bundle_id)
        for key, value in kw.items():
            setattr(row, key, value)
        s.commit()


def run_read(client, result: dict, status_: str = "done") -> None:
    assert client.post("/api/shipments/refresh").status_code == 200
    send(client, claim_status(client)["id"], result, status_)


def missing_alerts() -> list[str]:
    return [n["body"] for n in notify._sent_for_tests if n["title"] == "에이셉 신청 내역에서 안 보이는 상자가 있어요"]


@pytest.fixture
def admin_shipping(shipping):
    make_user("boss", is_admin=True)
    client, b = shipping
    set_bundle(b["id"], asap_request_no=GR, asap_synced_at=datetime.now() - timedelta(days=3))
    notify._sent_for_tests.clear()
    return client, b


def test_payload_expects_listed_only_for_recent_request_no(admin_shipping):
    client, b = admin_shipping
    with SessionLocal() as s:
        row = s.get(models.Bundle, b["id"])
        today = datetime.now().date()
        assert status.expect_listed(row, today)
        assert not status.should_be_listed(row, today + timedelta(days=400))  # 검색 기간 밖일 수 있다
        row.orders[0].pdd_order_no = "200101-000000000000001"  # 주문일이 오래됨: 신청일도 오래됐을 수 있다
        assert not status.expect_listed(row, today)
        row.orders[0].pdd_order_no = "SAMPLE-0001"
        row.asap_request_no = ""
        assert not status.expect_listed(row, today)
    client.post("/api/shipments/refresh")
    assert claim_status(client)["payload"]["bundles"][0]["expect_listed"] is True


def refresh_and_read(client, fake, bundle_id: int) -> dict:
    """서버가 만든 작업을 가짜 연결기가 '못 찾음'으로 읽고 결과를 서버에 돌려준다."""
    assert client.post("/api/shipments/refresh").status_code == 200
    job = claim_status(client)
    body = fake.run({"status": [read(bundle_id, found=False)]}, job={**job, "id": 9})
    send(client, job["id"], body["result"], body["status"], body["message"])
    return client.get("/api/shipments").json()["status_job"]


@pytest.mark.parametrize("days, wanted", [(0, "failed"), (1, "failed"), (7, "failed"), (8, "done")])
def test_only_box_missing_fails_for_a_week_then_done(admin_shipping, fake, days, wanted):
    client, b = admin_shipping
    set_bundle(b["id"], asap_synced_at=datetime.now() - timedelta(days=days))
    assert refresh_and_read(client, fake, b["id"])["status"] == wanted


@pytest.mark.parametrize("days, told", [
    (0, False), (1, True), (2, True), (3, True), (4, False), (7, False), (8, False),
    (9, False), (10, True), (11, False), (17, True), (24, True),
])
def test_missing_box_alert_days(admin_shipping, days, told):
    client, b = admin_shipping
    set_bundle(b["id"], asap_synced_at=datetime.now() - timedelta(days=days))
    run_read(client, read(b["id"], found=False))
    assert bool(missing_alerts()) is told


def test_missing_box_alert_counts_each_box(admin_shipping):
    client, b = admin_shipping
    run_read(client, read(b["id"], found=False))
    other = applied_bundle(client, pdd_order_no="SAMPLE-0002")
    set_bundle(other["id"], asap_request_no="GR0000000002", asap_synced_at=datetime.now() - timedelta(days=2))
    both = {"stage": "read", "bundles": [{"bundle_id": i, "found": False} for i in (b["id"], other["id"])]}
    run_read(client, both)
    assert len(missing_alerts()) == 2  # 같은 날이라도 아직 안 알린 상자는 알린다
    assert bundle_row(other["id"]).bundle_no in missing_alerts()[1]
    assert bundle_row(b["id"]).bundle_no not in missing_alerts()[1]


def test_gr_missing_still_tells_about_given_up_box(admin_shipping):
    client, b = admin_shipping
    set_bundle(b["id"], asap_synced_at=datetime.now() - timedelta(days=10))
    run_read(client, {"stage": "gr_missing", "bundles": [{"bundle_id": b["id"], "found": False}]}, "failed")
    assert len(missing_alerts()) == 1 and "10일째" in missing_alerts()[0]


def test_missing_box_tells_admin_once_a_day_with_days(admin_shipping):
    client, b = admin_shipping
    seen = bundle_row(b["id"]).asap_synced_at
    run_read(client, read(b["id"], found=False))
    run_read(client, read(b["id"], found=False))
    assert len(missing_alerts()) == 1
    row = bundle_row(b["id"])
    assert row.bundle_no in missing_alerts()[0] and "3일째" in missing_alerts()[0]
    assert row.asap_synced_at == seen and row.status == "applied"
    assert len(notify._sent_for_tests) == 1  # 어머니에게는 알리지 않는다


@pytest.mark.parametrize("change", [{"asap_request_no": ""}, {"asap_synced_at": None, "applied_at": datetime.now()}])
def test_missing_box_quiet_when_normal_or_just_applied(admin_shipping, change):
    client, b = admin_shipping
    set_bundle(b["id"], **change)
    run_read(client, read(b["id"], found=False))
    assert missing_alerts() == []


def test_gr_missing_failure_tells_admin_and_keeps_found_boxes(admin_shipping):
    client, b = admin_shipping
    other = applied_bundle(client, pdd_order_no="SAMPLE-0002")
    notify._sent_for_tests.clear()
    result = {"stage": "gr_missing", "bundles": [
        {"bundle_id": b["id"], "found": False},
        {"bundle_id": other["id"], "found": True, "state_text": "입고완료"},
    ]}
    seen = bundle_row(b["id"]).asap_synced_at
    run_read(client, result, "failed")
    assert bundle_row(other["id"]).status == "arrived"
    assert bundle_row(b["id"]).asap_synced_at == seen and bundle_row(b["id"]).status == "applied"
    assert sent_titles().count("배송 상태 확인에 실패했어요") == 1
    assert missing_alerts() == []


# ---------------------------------------------------------------- 모르는 단계 글(관리자에게만)


def test_unknown_stage_told_to_admins_once(shipping):
    client, b = shipping
    make_user("boss", is_admin=True)
    with SessionLocal() as s:
        boss = s.query(models.User).filter_by(username="boss").one().id

    def check(text: str) -> None:
        client.post("/api/shipments/refresh")
        send(client, claim_status(client)["id"], read(b["id"], state_text=text))

    check("")  # 빈 글은 알리지 않는다
    check("입고대기")  # 아는 글
    assert notify._sent_for_tests == []
    check("신청취소")
    [n] = notify._sent_for_tests
    assert n["user_id"] == boss and n["url"] == f"/shipments#box-{b['id']}"
    assert "상자 · 물건" in n["body"] and n["body"].endswith(": 신청취소")
    assert bundle_row(b["id"]).status == "applied"  # 상태는 그대로
    check("신청취소")  # 같은 글은 한 번만
    assert len(notify._sent_for_tests) == 1
    check("반송 P000000000000 010-0000-0000\n" + "가" * 100)  # 다른 글은 알리되 번호는 지우고 자른다
    body = notify._sent_for_tests[1]["body"]
    assert "0000" not in body and "\n" not in body and len(body) < 80
