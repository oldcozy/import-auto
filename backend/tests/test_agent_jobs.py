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
