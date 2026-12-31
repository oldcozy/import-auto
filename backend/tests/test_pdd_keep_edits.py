"""#46: 고치기 화면을 열어 둔 사이 채워진 값, 버린 주문 알림, 늦음 표시의 시계, 전체 가져오기 상태 조회."""

import json
from datetime import datetime, timedelta, timezone

from app import models, notify
from app.agent import jobs
from app.db import SessionLocal
from app.pdd import imports
from tests.conftest import make_user
from tests.orders_helper import make_order
from tests.test_pdd_import import orders, pdd_order, ready, send_orders, start_and_claim  # noqa: F401

NO = "261127-000000000000001"
OLD_ITEM = {"title": "a", "name_en": "", "unit_price_cny": "80", "qty": 1}


def form_body(order: dict, order_changed=(), item_changed=(), item=None, **kw) -> dict:
    """화면이 보내는 모양: 열 때의 값(+ 사람이 바꾼 값)과 바꾼 칸 이름."""
    keys = ("purpose", "pdd_order_no", "carrier", "tracking_no", "local_shipping_cny", "service_fee_cny",
            "paid_total_cny", "note")
    items = [{k: v for k, v in i.items() if k not in ("ai_filled", "line_total_cny")} for i in order["items"]]
    items[0] = {**items[0], **(item or {}), "changed": list(item_changed)}
    return {**{k: order[k] for k in keys}, "items": items, "changed": list(order_changed), **kw}


def finish_import(client, job, **kw):
    send_orders(client, job, [pdd_order(**kw)])


def blank_order(client) -> dict:
    return make_order(client, {"pdd_order_no": NO, "items": [OLD_ITEM]})


def saved(order_id: int):
    with SessionLocal() as s:
        o = s.get(models.Order, order_id)
        return json.loads(o.edited_fields), [json.loads(i.edited_fields) for i in o.items]


def test_values_filled_while_form_open_survive_save(ready):  # noqa: F811
    opened = blank_order(ready)
    finish_import(ready, start_and_claim(ready))  # 화면을 열어 둔 사이 가져오기
    r = ready.put(f"/api/orders/{opened['id']}", json=form_body(opened, ["note"], note="메모만"))
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["tracking_no"] == "SF5140972469632" and got["carrier"] == "顺丰" and got["note"] == "메모만"
    item = got["items"][0]
    assert item["name_en"] == "golf bag" and item["hs_no"] == 4202 and item["hs_name"] == "가방"
    assert item["id"] == opened["items"][0]["id"] and set(item["ai_filled"]) == {"name_en", "hs_no"}
    assert saved(opened["id"]) == (["note"], [[]])


def test_person_wins_and_cleared_stays_cleared(ready):  # noqa: F811
    opened = blank_order(ready)
    finish_import(ready, start_and_claim(ready))
    body = form_body(opened, ["tracking_no"], ["name_en", "hs_no"], {"name_en": "my cap", "hs_no": 6505},
                     tracking_no="YT12345678")
    got = ready.put(f"/api/orders/{opened['id']}", json=body).json()
    assert got["tracking_no"] == "YT12345678" and got["items"][0]["name_en"] == "my cap"
    assert got["items"][0]["hs_no"] == 6505 and got["items"][0]["hs_name"] == ""
    assert saved(opened["id"]) == (["tracking_no"], [["hs_no", "name_en"]])

    # 채워진 것을 보고 일부러 비운다 → 다음 가져오기도 비운 채
    body = form_body(got, ["tracking_no"], ["name_en"], {"name_en": ""}, tracking_no="")
    assert ready.put(f"/api/orders/{opened['id']}", json=body).status_code == 200
    finish_import(ready, start_and_claim_again(ready))
    again = ready.get(f"/api/orders/{opened['id']}").json()
    assert again["tracking_no"] == "" and again["items"][0]["name_en"] == ""


def start_and_claim_again(client):
    """앞 작업을 끝내고 다음 가져오기를 연다."""
    with SessionLocal() as s:
        for job in s.query(models.Job).all():
            job.status = "done"
        s.commit()
    return start_and_claim(client)


def test_removed_and_added_lines(logged_in):
    two = [OLD_ITEM, {**OLD_ITEM, "title": "b"}]
    opened = make_order(logged_in, {"pdd_order_no": NO, "items": two})
    body = form_body(opened)
    body["items"] = [{**body["items"][1], "changed": []}, {**OLD_ITEM, "title": "c", "changed": []}]
    got = logged_in.put(f"/api/orders/{opened['id']}", json=body).json()
    assert [i["title"] for i in got["items"]] == ["b", "c"]
    assert got["items"][0]["id"] == opened["items"][1]["id"]
    assert saved(opened["id"])[1] == [[], ["qty", "title", "unit_price_cny"]]


def test_dropped_orders_tell_admin_once_a_day(ready):  # noqa: F811
    make_user("boss", is_admin=True)
    notify._sent_for_tests.clear()
    bad = pdd_order()
    bad["items"][0]["unit_price_cny"] = "0"
    many = pdd_order(no="261127-000000000000002")
    many["items"][0]["qty"] = 1000
    job = start_and_claim(ready)
    assert send_orders(ready, job, [bad, many])["invalid"] == 2
    send_orders(ready, job, [bad, many])  # 연결기가 다시 보내도 건수·알림은 그대로
    told = [m for m in notify._sent_for_tests if "빠졌어요" in m["title"]]
    assert len(told) == 1 and "2건" in told[0]["title"] and "단가" in told[0]["body"] and "수량" in told[0]["body"]
    with SessionLocal() as s:
        admin = s.query(models.User).filter_by(username="boss").one()
        assert told[0]["user_id"] == admin.id  # 어머니에게는 알리지 않는다
        lines = imports.import_state(s, admin)["dropped"]
        owner = s.query(models.User).filter(models.User.id == job_owner(s)).one()
        assert "dropped" not in imports.import_state(s, owner)
    assert len(lines) == 1 and "2건" in lines[0] and NO in lines[0]

    finish_import(ready, start_and_claim_again(ready))  # 뒤에 제대로 들어온 주문은 뺀다
    with SessionLocal() as s:
        lines = imports.import_state(s, s.query(models.User).filter_by(username="boss").one())["dropped"]
    assert "1건" in lines[0] and NO not in lines[0]


def job_owner(session) -> int:
    return session.query(models.Job).filter_by(kind=imports.KIND).first().owner_id


def test_tracking_late_uses_db_clock(logged_in, monkeypatch):
    utc = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
    monkeypatch.setattr(jobs, "now", lambda: utc + timedelta(hours=9))  # 서울 서버
    o = make_order(logged_in, {"pdd_order_no": NO, "items": [OLD_ITEM]})
    for age, late in ((timedelta(days=4, hours=16), False), (timedelta(days=5, hours=1), True)):
        with SessionLocal() as s:
            s.get(models.Order, o["id"]).created_at = utc - age
            s.commit()
        assert logged_in.get(f"/api/orders/{o['id']}").json()["tracking_late"] is late


def test_full_state_reads_only_full_imports(logged_in):
    with SessionLocal() as s:
        user = s.query(models.User).first()
        for payload, result in (({"mode": "full", "after": ""}, {"last_order_no": NO}),
                                ({"mode": "update"}, {"reached_end": True})):
            job = jobs.enqueue(s, user, imports.KIND, payload, dedupe=False)
            job.status, job.result = "done", json.dumps(result)
        s.commit()
        assert imports.full_state(s, user) == {"done": False, "after": NO}
        job = jobs.enqueue(s, user, imports.KIND, {"mode": "full", "after": NO}, dedupe=False)
        job.status, job.result = "done", json.dumps({"reached_end": True})
        s.commit()
        assert imports.full_state(s, user) == {"done": True, "after": ""}
