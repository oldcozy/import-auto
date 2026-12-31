"""Aside 작업 줄(공용) 테스트: 연결기 인증, 가져가기, 결과, 중복 방지, 오래된 작업."""

from datetime import timedelta

import pytest

from app import models
from app.agent import jobs
from tests.conftest import login, make_user

AUTH = {"Authorization": "Bearer test-agent-token"}


@pytest.fixture
def handler_calls():
    calls = []
    jobs.on_result("test_kind", lambda session, job, status, result: calls.append((job.id, status, result)))
    yield calls
    jobs._handlers.pop("test_kind", None)


def _user_with_profile(db, username="mom", profile="profile-1"):
    user = make_user(username)
    row = db.get(models.User, user.id)
    row.aside_profile = profile
    db.commit()
    return row


def test_agent_auth(client):
    assert client.get("/api/agent/ping").status_code == 401
    assert client.get("/api/agent/ping", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/api/agent/ping", headers=AUTH).json()["ok"] is True


def test_claim_and_result(client, db, handler_calls):
    user = _user_with_profile(db)
    job = jobs.enqueue(db, user, "test_kind", {"x": 1}, bundle_id=None)
    db.commit()

    assert client.post("/api/agent/jobs/claim", json={"kinds": ["other"]}, headers=AUTH).json()["job"] is None
    got = client.post("/api/agent/jobs/claim", json={"kinds": ["test_kind"]}, headers=AUTH).json()["job"]
    assert got == {"id": job.id, "kind": "test_kind", "bundle_id": None, "payload": {"x": 1}, "aside_profile": "profile-1"}
    # 이미 running이면 다시 주지 않는다
    assert client.post("/api/agent/jobs/claim", json={"kinds": ["test_kind"]}, headers=AUTH).json()["job"] is None

    r = client.post(f"/api/agent/jobs/{job.id}/result", json={"status": "done", "result": {"ok": 1}}, headers=AUTH)
    assert r.json() == {"accepted": True, "status": "done"}
    assert handler_calls == [(job.id, "done", {"ok": 1})]
    # 같은 결과를 다시 보내도 바뀌지 않는다
    r = client.post(f"/api/agent/jobs/{job.id}/result", json={"status": "failed"}, headers=AUTH)
    assert r.json() == {"accepted": False, "status": "done"}
    assert len(handler_calls) == 1
    assert client.post(f"/api/agent/jobs/{job.id}/result", json={"status": "weird"}, headers=AUTH).status_code == 400


def test_claim_again_with_same_token_gets_same_job(client, db, handler_calls):
    """대답이 끊겨 연결기가 같은 표로 다시 물으면 이미 준 작업을 다시 준다. 다른 표면 주지 않는다(2026-12-03 작업 82)."""
    user = _user_with_profile(db)
    job = jobs.enqueue(db, user, "test_kind_token", {"x": 1}, bundle_id=None)
    db.commit()
    ask = lambda token: client.post(  # noqa: E731
        "/api/agent/jobs/claim", json={"kinds": ["test_kind_token"], "claim_token": token}, headers=AUTH
    ).json()["job"]
    assert ask("t-1")["id"] == job.id
    assert ask("t-1")["id"] == job.id  # 첫 대답을 잃은 경우
    assert ask("t-2") is None
    assert ask("") is None
    client.post(f"/api/agent/jobs/{job.id}/result", json={"status": "done"}, headers=AUTH)
    assert ask("t-1") is None  # 끝난 작업은 다시 주지 않는다


def test_enqueue_dedupes_active_job(db):
    user = _user_with_profile(db)
    a = jobs.enqueue(db, user, "test_kind", {}, bundle_id=None)
    b = jobs.enqueue(db, user, "test_kind", {}, bundle_id=None)
    assert a.id == b.id
    a.status = "done"
    db.flush()
    assert jobs.enqueue(db, user, "test_kind", {}, bundle_id=None).id != a.id


def test_no_profile_fails_without_running(client, db, handler_calls):
    user = make_user("son")
    job = jobs.enqueue(db, db.get(models.User, user.id), "test_kind", {})
    db.commit()
    assert client.post("/api/agent/jobs/claim", json={"kinds": ["test_kind"]}, headers=AUTH).json()["job"] is None
    db.refresh(job)
    assert job.status == "failed" and "프로필" in job.message


def test_stale_running_becomes_needs_check(db, handler_calls):
    user = _user_with_profile(db)
    job = jobs.enqueue(db, user, "test_kind", {})
    jobs.claim(db, ["test_kind"])
    job.claimed_at = jobs.now() - timedelta(minutes=jobs.STALE_MINUTES + 1)
    db.flush()
    assert jobs.mark_stale(db) == 1
    assert job.status == "needs_check"
    # needs_check 작업은 다시 queued가 되지 않는다
    assert jobs.claim(db, ["test_kind"]) is None


def test_alive_signal_keeps_long_job_running(client, db, handler_calls):
    """연결기가 '아직 하는 중'을 보내면 가져간 지 오래돼도 '확인 필요'로 바꾸지 않는다. 신호가 끊기면 바꾼다(2026-12-03)."""
    user = _user_with_profile(db)
    job = jobs.enqueue(db, user, "test_kind_alive", {})
    db.commit()
    client.post("/api/agent/jobs/claim", json={"kinds": ["test_kind_alive"]}, headers=AUTH)
    assert client.post(f"/api/agent/jobs/{job.id}/alive").status_code == 401
    db.refresh(job)
    job.claimed_at = jobs.now() - timedelta(minutes=90)  # 고르기가 1시간 반째
    db.commit()
    assert client.post(f"/api/agent/jobs/{job.id}/alive", headers=AUTH).json() == {"ok": True, "status": "running"}
    assert jobs.mark_stale(db) == 0
    db.refresh(job)
    job.alive_at = jobs.now() - timedelta(minutes=jobs.STALE_MINUTES + 1)  # 신호가 끊김(연결기 꺼짐)
    db.commit()
    assert jobs.mark_stale(db) == 1 and job.status == "needs_check"
    db.commit()
    assert client.post(f"/api/agent/jobs/{job.id}/alive", headers=AUTH).json() == {"ok": False, "status": "needs_check"}


def test_list_and_cancel_own_jobs(client, db):
    user = _user_with_profile(db)
    other = _user_with_profile(db, "son", "profile-2")
    mine = jobs.enqueue(db, user, "test_kind", {})
    theirs = jobs.enqueue(db, other, "test_kind", {})
    db.commit()
    login(client, "mom")
    body = client.get("/api/jobs").json()
    assert [j["id"] for j in body["jobs"]] == [mine.id]
    assert body["has_profile"] is True and "online" in body["agent"]
    assert client.post(f"/api/jobs/{theirs.id}/cancel").status_code == 404
    assert client.post(f"/api/jobs/{mine.id}/cancel").json()["status"] == "cancelled"
    assert client.post(f"/api/jobs/{mine.id}/cancel").status_code == 409


def test_enqueue_without_dedupe_always_creates(db):
    user = _user_with_profile(db)
    a = jobs.enqueue(db, user, "test_kind", {"order": 1}, dedupe=False)
    b = jobs.enqueue(db, user, "test_kind", {"order": 2}, dedupe=False)
    assert a.id != b.id


def test_waiting_keeps_job_running_and_notifies_admins_once(client, db, monkeypatch):
    """작업 중 사람을 기다림(핀둬둬 QR 인증 등): running 그대로, 관리자 알림은 한 번, 그 뒤 결과는 그대로 받는다."""
    from app import notify

    told = []
    monkeypatch.setattr(notify, "notify_admins", lambda session, title, body, url: told.append(body))
    user = _user_with_profile(db)
    job = jobs.enqueue(db, user, "test_kind_wait", {}, bundle_id=None)
    db.commit()
    assert client.post(f"/api/agent/jobs/{job.id}/waiting", json={"message": "QR"}).status_code == 401
    assert client.post(f"/api/agent/jobs/{job.id}/waiting", json={"message": "QR"}, headers=AUTH).json() == {"ok": False, "status": "queued"}
    client.post("/api/agent/jobs/claim", json={"kinds": ["test_kind_wait"]}, headers=AUTH)
    for _ in range(2):
        r = client.post(f"/api/agent/jobs/{job.id}/waiting", json={"message": "QR을 찍어 주세요"}, headers=AUTH)
        assert r.json() == {"ok": True, "status": "running"}
    assert told == ["QR을 찍어 주세요"]
    db.expire_all()
    assert db.get(models.Job, job.id).message == "QR을 찍어 주세요"
    r = client.post(f"/api/agent/jobs/{job.id}/result", json={"status": "done", "message": "끝"}, headers=AUTH)
    assert r.json() == {"accepted": True, "status": "done"}
    assert client.post("/api/agent/jobs/999999/waiting", json={}, headers=AUTH).status_code == 404


def test_each_new_waiting_notifies_once(client, db, monkeypatch):
    """풀린 뒤 또 막혀 새로 기다리면 다시 알린다. 대답을 잃어 같은 기다림을 다시 보내면 알리지 않는다(2026-12-31)."""
    from app import notify

    told = []
    monkeypatch.setattr(notify, "notify_admins", lambda session, title, body, url: told.append((body, url)))
    user = _user_with_profile(db)
    for _ in range(2):  # 다음 작업도 처음부터 똑같이 센다
        told.clear()
        job = jobs.enqueue(db, user, "pdd_pick", {}, bundle_id=None)
        db.commit()
        client.post("/api/agent/jobs/claim", json={"kinds": ["pdd_pick"]}, headers=AUTH)
        for n in (1, 1, 2, 2, 2, 3, 3):
            body = {"message": f"확인 {n}", "round": n}
            assert client.post(f"/api/agent/jobs/{job.id}/waiting", json=body, headers=AUTH).json() == {"ok": True, "status": "running"}
        assert told == [(f"확인 {n}", "/pdd-login") for n in (1, 2, 3)]
        client.post(f"/api/agent/jobs/{job.id}/result", json={"status": "failed", "message": "끝"}, headers=AUTH)


def test_status_txt_is_open_and_numbers_only(client, db):
    """infra watchdog용: 로그인·토큰 없이 숫자 다섯 한 줄(붙음 연결기수 마지막응답뒤초 진행중작업수 로그인풀린수)."""
    from app.agent import routes

    routes._last_seen.clear()
    r = client.get("/api/agent/status.txt")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    assert r.text == "0 0 999999 0 0\n"
    client.get("/api/agent/ping", headers=AUTH)
    online, count, seconds, running, _out = client.get("/api/agent/status.txt").text.split()
    assert (online, count, running) == ("1", "1", "0") and 0 <= int(seconds) <= 5
    user = _user_with_profile(db)
    jobs.enqueue(db, user, "test_kind_status", {}, bundle_id=None)
    db.commit()
    client.post("/api/agent/jobs/claim", json={"kinds": ["test_kind_status"]}, headers=AUTH)
    assert client.get("/api/agent/status.txt").text.split()[3] == "1"
    # 소식이 오래 끊겨도 작업 중이면 붙은 것으로 본다. 작업이 없으면 0
    routes._last_seen["agent"] -= 600
    assert client.get("/api/agent/status.txt").text.split()[0] == "1"
    routes._last_seen.pop("working")
    line = client.get("/api/agent/status.txt").text.split()
    assert line[0] == "0" and int(line[2]) >= 600
    routes._last_seen.clear()


# ---------------------------------------------------------------- 다시 붙으면 로그인 확인(이슈 #9, app/agent/login_check.py)


@pytest.fixture
def seen(monkeypatch):
    """연결기 소식 기록을 서버가 막 켜진 때처럼 비우고, 저절로 로그인 설정을 켠다."""
    from app.agent import routes
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "asap_auto_login", True)
    routes._last_seen.clear()
    yield routes._last_seen
    routes._last_seen.clear()
    routes._reconnected["check"] = False


def _poll(client, kinds=("none",)):
    return client.post("/api/agent/jobs/claim", json={"kinds": list(kinds)}, headers=AUTH).json()["job"]


def _checks(db) -> int:
    """줄 선 에이셉 로그인 확인 수를 세고, 다음을 볼 수 있게 끝난 것으로 둔다."""
    db.expire_all()
    rows = db.query(models.Job).filter_by(kind="asap_login_check", status="queued").all()
    for row in db.query(models.Job).filter(models.Job.kind.like("%_login_check")):
        row.status = "cancelled"
    db.commit()
    return len(rows)


def test_reconnect_queues_one_login_check(client, db, seen):
    _user_with_profile(db)
    _poll(client)  # 서버가 막 켜짐
    assert _checks(db) == 1
    _poll(client)
    seen["agent"] -= 60  # 짧은 끊김
    _poll(client)
    assert _checks(db) == 0
    seen["agent"] -= 200  # 노트북을 다시 켬
    client.get("/api/agent/ping", headers=AUTH)
    _poll(client)
    assert _checks(db) == 1
    _poll(client)
    assert _checks(db) == 0


def test_reconnect_check_waits_for_running_job(client, db, seen):
    user = _user_with_profile(db)
    job = jobs.enqueue(db, user, "test_kind_long", {})
    db.commit()
    assert _poll(client, ["test_kind_long"])["id"] == job.id
    assert _checks(db) == 0
    client.post(f"/api/agent/jobs/{job.id}/result", json={"status": "done"}, headers=AUTH)
    _poll(client)
    assert _checks(db) == 1


@pytest.mark.parametrize("ends", ["result", "stale"])
def test_reconnect_check_waits_for_check_started_before(client, db, seen, ends):
    """붙기 전에 시작한 로그인 확인이 남아 있으면, 그것이 끝나거나 멈춘 것으로 바뀐 뒤 한 번 확인한다."""
    user = _user_with_profile(db)
    old = jobs.enqueue(db, user, "asap_login_check", {})
    old.status = "running"
    old.claimed_at = jobs.now()
    db.commit()
    count = lambda: db.query(models.Job).filter_by(kind="asap_login_check").count()  # noqa: E731
    for _ in range(2):
        _poll(client)
        assert count() == 1
    if ends == "result":
        client.post(f"/api/agent/jobs/{old.id}/result", json={"status": "done"}, headers=AUTH)
    else:
        old.claimed_at = jobs.now() - timedelta(minutes=jobs.STALE_MINUTES + 1)
        db.commit()
        _poll(client)  # 멈춘 것으로 바뀜
    for _ in range(2):
        _poll(client)
        assert count() == 2


def test_reconnect_does_nothing_when_setting_is_off(client, db, seen, monkeypatch):
    from app.config import get_settings

    _user_with_profile(db)
    monkeypatch.setattr(get_settings(), "asap_auto_login", False)
    _poll(client)
    assert _checks(db) == 0
