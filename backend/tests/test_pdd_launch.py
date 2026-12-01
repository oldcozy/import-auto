"""출시 준비(docs/tasks/launch.md) pdd 몫: 장바구니 불러오기, 알림, 관리자 알림 표시, 처음 화면 할 일, 후보 사진 여러 장."""

import json
from datetime import datetime
from decimal import Decimal

import pytest

from app import models, notify
from app.agent import routes as agent_routes
from app.db import SessionLocal
from app.pdd import checkout as checkout_mod
from app.pdd import common, pick
from tests.conftest import login, make_user
from tests.test_pdd_pick import AGENT, goods, set_profile


@pytest.fixture
def sent(monkeypatch):
    """보낸 알림을 모은다(실제 푸시는 보내지 않음)."""
    out = []
    monkeypatch.setattr(notify, "notify", lambda session, user, title, body="", url="/": out.append(
        {"user": user, "title": title, "body": body, "url": url}) or 1)
    monkeypatch.setattr(notify, "notify_admins", lambda session, title, body="", url="/": out.append(
        {"user": "admins", "title": title, "body": body, "url": url}) or 1)
    monkeypatch.setattr(checkout_mod, "usd_per_cny", lambda: Decimal("0.14"))
    return out


@pytest.fixture
def ready(logged_in):
    set_profile()
    logged_in.get("/api/agent/ping", headers=AGENT)
    yield logged_in
    agent_routes._last_seen.clear()


def claim(client, kind):
    job = client.post("/api/agent/jobs/claim", json={"kinds": [kind]}, headers=AGENT).json()["job"]
    assert job is not None, kind
    return job


def finish(client, job, status, result=None, message=""):
    r = client.post(f"/api/agent/jobs/{job['id']}/result",
                    json={"status": status, "result": result or {}, "message": message}, headers=AGENT)
    assert r.status_code == 200 and r.json()["accepted"], r.text


def cart_item(n, option="白色 / L", qty=2, **kw):
    return {"url": f"https://mobile.yangkeduo.com/goods.html?goods_id={3000 + n}", "title": f"장바구니 {n}",
            "image_url": f"https://img.pddpic.com/c{n}.jpg", "price_cny": "20", "option": option, "qty": qty, **kw}


def titles(sent):
    return [s["title"] for s in sent if s["user"] != "admins"]


# ---------------------------------------------------------------- 장바구니 불러오기


def test_cart_import_fills_option_qty_and_skips_duplicates(ready, sent):
    # 앞 고르기에 이미 있는 후보(3001, 白色 / L) → 장바구니에 같은 것이 있어도 넣지 않는다
    ready.post("/api/picks", json={"prompt": "티셔츠"})
    finish(ready, claim(ready, "pdd_pick"), "done",
           {"candidates": [goods(0, url="https://mobile.yangkeduo.com/goods.html?goods_id=3001", options=["白色 / L"])]})
    first = ready.get("/api/picks/current").json()["pick"]["candidates"][0]
    ready.patch(f"/api/picks/candidates/{first['id']}", json={"chosen_option": "白色 / L"})

    r = ready.post("/api/picks/cart")
    assert r.status_code == 201, r.text
    assert r.json()["pick"]["prompt"] == "장바구니에서 불러옴"
    job = claim(ready, "pdd_cart_import")
    assert job["payload"] == {"pick_id": r.json()["pick"]["id"]}
    finish(ready, job, "done", {"items": [
        cart_item(1),  # 앞 목록에 이미 있음
        cart_item(2), cart_item(2),  # 장바구니 안 중복
        cart_item(2, option="黑色 / M", qty=1),  # 같은 상품 다른 옵션은 따로
        cart_item(3, qty=0),  # 수량이 이상하면 1
        {"url": "https://evil.example.com/goods.html?goods_id=1", "title": "x"},
    ]})
    state = ready.get("/api/picks/current").json()
    cands = state["pick"]["candidates"]
    got = sorted((c["goods_id"], c["chosen_option"], c["chosen_qty"]) for c in cands)
    assert got == [("3001", "白色 / L", 1), ("3002", "白色 / L", 2), ("3002", "黑色 / M", 1), ("3003", "白色 / L", 1)]
    c2 = next(c for c in cands if c["goods_id"] == "3002" and c["chosen_option"] == "白色 / L")
    assert c2["options"] == ["白色 / L"] and c2["price_cny"] == "20.00" and c2["images"] == ["https://img.pddpic.com/c2.jpg"]
    assert state["pick"]["job"]["result"] == {"stage": "cart_imported", "added": 3, "already": 1, "dropped": 2}
    assert titles(sent)[-1] == "장바구니를 불러왔어요" and "이미 있던 1개" in sent[-1]["body"]
    # 장바구니 후보도 옵션이 정해져 있어 바로 결제 승인할 수 있다
    ids = [c["id"] for c in cands if c["goods_id"] != "3001"]
    r = ready.post(f"/api/picks/{state['pick']['id']}/checkout",
                   json={"candidate_ids": ids, "options": {str(c["id"]): c["chosen_option"] for c in cands},
                         "qtys": {str(c["id"]): c["chosen_qty"] for c in cands}})
    assert r.status_code == 200, r.text


def test_cart_blocked_while_picking(ready, sent):
    ready.post("/api/picks", json={"prompt": "티셔츠"})
    assert ready.post("/api/picks/cart").status_code == 409
    finish(ready, claim(ready, "pdd_pick"), "done", {"candidates": []})
    assert ready.post("/api/picks/cart").status_code == 201
    assert ready.post("/api/picks", json={"prompt": "또"}).status_code == 409


# ---------------------------------------------------------------- 알림과 관리자 알림


def test_pick_notifications(ready, sent):
    ready.post("/api/picks", json={"prompt": "티셔츠"})
    finish(ready, claim(ready, "pdd_pick"), "done", {"candidates": [goods(1), goods(2)]})
    assert sent[-1]["title"] == "고르기가 끝났어요" and "후보 2개" in sent[-1]["body"] and sent[-1]["url"] == "/pick"

    ready.post("/api/picks", json={"prompt": "또"})
    finish(ready, claim(ready, "pdd_pick"), "failed", {"stage": "login", "need_admin": True},
           "핀둬둬 로그인이 필요해요. Aside 브라우저에서 사람이 로그인한 뒤 다시 해 주세요.")
    mine = [s for s in sent if s["user"] != "admins"]
    assert mine[-1]["title"] == "고르기가 멈췄어요" and mine[-1]["body"] == common.NEED_ADMIN
    assert any(s["user"] == "admins" for s in sent)  # 공용 jobs가 관리자에게
    job = ready.get("/api/picks/current").json()["pick"]["job"]
    assert job["message"] == common.NEED_ADMIN and "admin_detail" not in job and "Aside" not in job["message"]


def test_admin_sees_technical_detail(client, sent):
    make_user("son", is_admin=True)
    set_profile("son", "p-son")
    login(client, "son")
    client.get("/api/agent/ping", headers=AGENT)
    client.post("/api/picks", json={"prompt": "x"})
    finish(client, claim(client, "pdd_pick"), "failed", {"stage": "security", "need_admin": True}, "보안 확인(슬라이드)")
    state = client.get("/api/picks/current").json()
    assert state["pick"]["job"]["admin_detail"] == "보안 확인(슬라이드)"
    assert "admin_detail" in state and state["is_admin"] is True
    agent_routes._last_seen.clear()
    assert "연결기" in client.get("/api/picks/current").json()["admin_detail"]


def _pay_job(ready, auto_pay):
    ready.put("/api/pdd/settings", json={"auto_pay": auto_pay, "confirm_auto_pay": auto_pay})
    ready.post("/api/picks", json={"prompt": "티셔츠"})
    finish(ready, claim(ready, "pdd_pick"), "done", {"candidates": [goods(1, price_cny="20")]})
    p = ready.get("/api/picks/current").json()["pick"]
    c = p["candidates"][0]
    r = ready.post(f"/api/picks/{p['id']}/checkout",
                   json={"candidate_ids": [c["id"]], "options": {str(c["id"]): "흰색 / L"}, "qtys": {}})
    assert r.status_code == 200, r.text
    return claim(ready, "pdd_pay")


@pytest.mark.parametrize(
    "auto_pay, status, result, message, title",
    [
        (True, "done", {"stage": "paid", "order_no": "X1", "paid_total_cny": "20"}, "", "결제됐어요"),
        (False, "done", {"stage": "ready"}, "", "결제 준비됐어요"),
        (False, "failed", {"stage": "mismatch", "clicked": False}, "총액이 달라요", "결제를 멈췄어요"),
        (True, "needs_check", {"stage": "clicked"}, "결과를 못 읽었어요", "결제 확인이 필요해요"),
        (False, "failed", {"stage": "login", "need_admin": True, "clicked": False}, "로그인", "결제를 멈췄어요"),
    ],
)
def test_pay_notifications(ready, sent, auto_pay, status, result, message, title):
    job = _pay_job(ready, auto_pay)
    if auto_pay:
        ready.post(f"/api/agent/pdd/pay/{job['id']}/start", headers=AGENT)
    finish(ready, job, status, result, message)
    mine = [s for s in sent if s["user"] != "admins"]
    assert mine[-1]["title"] == title and mine[-1]["url"] == "/pick"
    if result.get("need_admin"):
        assert mine[-1]["body"] == common.NEED_ADMIN
    if message and not result.get("need_admin"):
        # 작업 원문은 어머니에게 보내지 않는다(관리자만)
        assert message not in mine[-1]["body"]


def test_import_notifications(ready, sent):
    ready.post("/api/pdd/import")
    job = claim(ready, "pdd_import")
    finish(ready, job, "done", {"stage": "imported", "created": 2, "tracking_new": 1})
    assert sent[-1]["title"] == "트래킹 넘버 1건이 들어왔어요" and sent[-1]["body"] == "새 주문 2건도 함께 가져왔어요."
    ready.post("/api/pdd/import")
    finish(ready, claim(ready, "pdd_import"), "failed", {"stage": "security", "need_admin": True}, "보안 확인")
    assert [s for s in sent if s["user"] != "admins"][-1]["body"] == common.NEED_ADMIN
    assert ready.get("/api/pdd/import").json()["job"]["message"] == common.NEED_ADMIN


# ---------------------------------------------------------------- 처음 화면 할 일


def todo(client):
    items = client.get("/api/pdd/todo").json()["items"]
    home = [i for i in client.get("/api/home").json()["items"] if i["source"] == "pdd"]
    assert sorted(i["title"] for i in home) == sorted(i["title"] for i in items)  # 모듈을 불러올 때 등록됨
    return items


def test_todo_items(ready, sent):
    assert todo(ready) == []
    ready.post("/api/picks", json={"prompt": "티셔츠"})
    assert [(i["level"], i["url"]) for i in todo(ready)] == [("wait", "/pick")]
    finish(ready, claim(ready, "pdd_pick"), "done", {"candidates": [goods(1), goods(2)]})
    items = todo(ready)
    assert items[0]["title"] == "고른 물건 2개" and items[0]["level"] == "action"

    # 다시 고르면 홈 수는 가장 최근 고르기의 목록만 센다(예전 고르기에 남은 후보는 빼고, 2026-12-01 사용자)
    with SessionLocal() as s:
        owner = s.query(models.User).filter_by(username="mom").one()
        s.add(models.PickRequest(owner_id=owner.id, prompt="예전", max_count=5, purpose="personal"))
        s.commit()
    assert not any(i["title"].startswith("고른 물건") for i in todo(ready))
    with SessionLocal() as s:
        s.delete(s.query(models.PickRequest).filter_by(prompt="예전").one())
        s.commit()

    # 결제 중·확인 필요·영문 이름·품목·운송장 없음
    with SessionLocal() as s:
        owner = s.query(models.User).filter_by(username="mom").one()
        for status, ai in (("needs_check", "[]"), ("paid", '["name_en"]'), ("paid", "[]")):
            o = models.Order(owner_id=owner.id, status=status, pdd_order_no="",
                             asap_checked_at=datetime(2026, 11, 29) if ai != "[]" else None)
            o.items.append(models.OrderItem(title="x", unit_price_cny=Decimal("1"), qty=1, ai_filled=ai))
            s.add(o)
        s.commit()
    ready.post("/api/pdd/import")
    levels = {i["title"]: (i["level"], i["url"]) for i in todo(ready)}
    assert levels["결제됐는지 확인할 물건 1개"] == ("warn", "/orders")
    assert levels["영문 이름·품목이 빈 물건 1개"] == ("action", "/orders?filter=missing")
    assert levels["핀둬둬에서 산 물건을 확인하는 중이에요"] == ("wait", "/orders")
    assert not any("트래킹 넘버" in t for t in levels)  # 가져오는 중이면 트래킹 넘버 할 일은 숨김
    finish(ready, claim(ready, "pdd_import"), "done", {"created": 0})
    levels = {i["title"]: i for i in todo(ready)}
    waiting = levels["트래킹 넘버를 기다리는 물건 2개"]
    assert (waiting["url"], waiting["level"]) == ("/orders?filter=tracking", "wait")  # 저절로 채워져 할 일이 아님
    # 홈 순서·카드 단추(push_routes): 고른 물건 30
    assert (levels["고른 물건 2개"]["priority"], levels["고른 물건 2개"]["button"]) == (30, "고른 물건 보기")
    # 가져오기 뒤 영문 이름·품목 채우기(pdd_fill)가 줄 서 있으면 '빈 물건' 할 일은 숨긴다(채우는 중)
    assert not any(t.startswith("영문 이름·품목이 빈") for t in levels)
    finish(ready, claim(ready, "pdd_fill"), "done", {"items": []})
    assert {i["title"]: i for i in todo(ready)}["영문 이름·품목이 빈 물건 1개"]["button"] == "채우러 가기"
    for item in todo(ready):
        assert set(item) <= {"title", "detail", "url", "level", "priority", "button"}
        assert item["level"] in ("action", "warn", "wait")


def test_todo_other_account_empty(ready, client, sent):
    ready.post("/api/picks", json={"prompt": "티셔츠"})
    make_user("me")
    client.cookies.clear()
    login(client, "me")
    assert client.get("/api/pdd/todo").json()["items"] == []


# ---------------------------------------------------------------- 후보 사진 여러 장


def test_clean_images_rules():
    imgs = [f"https://img.pddpic.com/{i}.jpg" for i in range(12)]
    got = pick.clean_images(imgs[0], imgs + [imgs[1], "http://img.pddpic.com/x.jpg", "https://evil.com/a.jpg",
                                             "https://pddpic.com.evil.com/a.jpg", "https://u@img.pddpic.com/a.jpg", 3])
    assert got == imgs[:10]
    assert pick.clean_images("", ["https://t00img.yangkeduo.com/a.jpg", "https://img.pinduoduo.com/b.jpg",
                                  "https://x.pddugc.com/c.jpg"]) == [
        "https://t00img.yangkeduo.com/a.jpg", "https://img.pinduoduo.com/b.jpg", "https://x.pddugc.com/c.jpg"]
    assert pick.clean_images(None, "not a list") == []


def test_pick_saves_images(ready, sent):
    ready.post("/api/picks", json={"prompt": "티셔츠"})
    images = [f"https://img.pddpic.com/g{i}.jpg" for i in range(1, 13)]
    finish(ready, claim(ready, "pdd_pick"), "done", {"candidates": [
        goods(1, image_url="https://evil.com/x.jpg", images=images + images[:2]),
        goods(2, image_url="", images=[]),
    ]})
    c1, c2 = ready.get("/api/picks/current").json()["pick"]["candidates"]
    assert c1["images"] == images[:10] and c1["image_url"] == images[0]
    assert c2["images"] == [] and c2["image_url"] == ""
    with SessionLocal() as s:
        assert json.loads(s.get(models.Candidate, c1["id"]).images_json) == images[:10]
