"""알림 구독·관리자 알림·연결기 꺼짐 알림·처음 화면 할 일(공용) 테스트. 실제 푸시는 보내지 않는다(키 없음)."""

import time

import pytest

from app import models, notify, push_routes, told
from app.agent import jobs
from app.agent import routes as agent_routes
from tests.conftest import login, make_user

SUB = {"endpoint": "https://push.example.com/abc", "keys": {"p256dh": "k" * 20, "auth": "a" * 10}}


@pytest.fixture(autouse=True)
def clear_sent(monkeypatch):
    notify._sent_for_tests.clear()
    agent_routes._last_seen.clear()
    told.reset_for_tests()
    monkeypatch.setattr(agent_routes, "_started_at", time.time() - 3600)  # 켜진 지 오래된 서버
    yield


def test_subscribe_and_unsubscribe(logged_in, db):
    assert logged_in.get("/api/push/key").json() == {"enabled": False, "public_key": ""}
    assert logged_in.post("/api/push/subscribe", json={**SUB, "endpoint": "http://x"}).status_code == 400
    assert logged_in.post("/api/push/subscribe", json=SUB).json() == {"ok": True}
    assert logged_in.post("/api/push/subscribe", json=SUB).json() == {"ok": True}  # 같은 기기는 하나
    assert db.query(models.PushSubscription).count() == 1
    logged_in.post("/api/push/unsubscribe", json={"endpoint": SUB["endpoint"]})
    assert db.query(models.PushSubscription).count() == 0
    assert logged_in.post("/api/push/test").status_code == 503  # 키 없음


def test_notify_admins_only_admins(db):
    make_user("mom")
    son = make_user("son", is_admin=True)
    notify.notify_admins(db, "제목", "내용", "/x")
    assert [n["user_id"] for n in notify._sent_for_tests] == [son.id]
    assert notify._sent_for_tests[0]["url"] == "/x"


def test_need_admin_or_needs_check_alerts_admin(db):
    mom = make_user("mom")
    son = make_user("son", is_admin=True)
    row = db.get(models.User, mom.id)
    row.aside_profile = "p"
    db.commit()
    a = jobs.enqueue(db, row, "k1", {})
    jobs.claim(db, ["k1"])
    jobs.finish(db, a, "failed", {"need_admin": True}, "핀둬둬 로그인이 풀렸어요")
    assert notify._sent_for_tests[-1]["user_id"] == son.id
    notify._sent_for_tests.clear()
    b = jobs.enqueue(db, row, "k2", {})
    jobs.claim(db, ["k2"])
    jobs.finish(db, b, "failed", {}, "그냥 실패")
    assert notify._sent_for_tests == []


def test_offline_alert_once_when_jobs_wait(db):
    mom = make_user("mom")
    make_user("son", is_admin=True)
    assert agent_routes.check_offline(db) is False  # 기다리는 작업 없음
    jobs.enqueue(db, db.get(models.User, mom.id), "k", {})
    db.commit()
    assert agent_routes.check_offline(db) is True
    assert agent_routes.check_offline(db) is False  # 한 번만
    agent_routes._last_seen["agent"] = time.time()
    assert agent_routes.check_offline(db) is False  # 돌아오면 풀림
    agent_routes._last_seen["agent"] = time.time() - 3600
    assert agent_routes.check_offline(db) is True


def test_home_collects_todos(client, db):
    make_user("mom")
    push_routes.register_todo("test_a", lambda s, u: [{"title": "기다림", "level": "wait", "url": "/a"}])
    push_routes.register_todo("test_b", lambda s, u: [{"title": "할 일", "level": "action", "url": "/b"}])
    push_routes.register_todo("test_c", lambda s, u: 1 / 0)
    try:
        login(client, "mom")
        body = client.get("/api/home").json()
        titles = [i["title"] for i in body["items"] if i["source"].startswith("test_")]
        assert titles[0] == "할 일"
        assert "기다림" in titles and "일부 정보를 불러오지 못했어요" in titles
        assert body["user"]["display_name"] == "mom" and "online" in body["agent"]
    finally:
        for k in ("test_a", "test_b", "test_c"):
            push_routes._todo_sources.pop(k, None)


def test_home_orders_by_priority_and_counts_shipping(client, db):
    mom = make_user("mom")
    push_routes.register_todo(
        "test_p",
        lambda s, u: [
            {"title": "받았나요", "level": "action", "priority": 50},
            {"title": "배송비", "level": "action", "priority": 10},
            {"title": "번호 없음", "level": "action"},
        ],
    )
    for i, status in enumerate(["applied", "payment_wait", "shipped", "received", "draft"]):
        db.add(models.Bundle(owner_id=mom.id, bundle_no=f"B{i}", status=status))
    db.commit()
    try:
        login(client, "mom")
        body = client.get("/api/home").json()
        titles = [i["title"] for i in body["items"] if i["source"] == "test_p"]
        assert titles == ["배송비", "받았나요", "번호 없음"]
        assert {k: body["shipping"][k] for k in ("waiting", "in_warehouse", "to_korea")} == {"waiting": 1, "in_warehouse": 1, "to_korea": 1}
        assert len(body["shipping"]["boxes"]) == 3 and all(b["name"] and b["text"] for b in body["shipping"]["boxes"])
    finally:
        push_routes._todo_sources.pop("test_p", None)


def test_cf_ip_used_only_when_trusted(client, monkeypatch):
    from app import auth
    from app.config import get_settings

    make_user("mom")
    for _ in range(5):
        client.post("/api/login", json={"username": "mom", "password": "wrong-pass"}, headers={"cf-connecting-ip": "1.1.1.1"})
    # 믿지 않으면 모두 같은 접속자 → 다른 cf 주소여도 막힘
    r = client.post("/api/login", json={"username": "mom", "password": "wrong-pass"}, headers={"cf-connecting-ip": "2.2.2.2"})
    assert r.status_code == 429
    auth.reset_failures()
    monkeypatch.setattr(get_settings(), "trust_cf_connecting_ip", True)
    for _ in range(5):
        client.post("/api/login", json={"username": "mom", "password": "wrong-pass"}, headers={"cf-connecting-ip": "1.1.1.1"})
    r = client.post("/api/login", json={"username": "mom", "password": "wrong-pass"}, headers={"cf-connecting-ip": "2.2.2.2"})
    assert r.status_code == 401


def test_agent_counts_as_online_while_working(client, db):
    from tests.test_agent_jobs import AUTH

    mom = make_user("mom")
    row = db.get(models.User, mom.id)
    row.aside_profile = "p"
    db.commit()
    job = jobs.enqueue(db, row, "k_work", {})
    db.commit()
    got = client.post("/api/agent/jobs/claim", json={"kinds": ["k_work"]}, headers=AUTH).json()["job"]
    assert got["id"] == job.id
    agent_routes._last_seen["agent"] = time.time() - 600  # 작업하느라 10분 동안 신호 없음
    state = agent_routes.agent_state()
    assert state["online"] is True and state["working"] is True
    assert agent_routes.check_offline(db) is False
    client.post(f"/api/agent/jobs/{job.id}/result", json={"status": "done"}, headers=AUTH)
    agent_routes._last_seen["agent"] = time.time() - 600
    assert agent_routes.agent_state()["online"] is False
