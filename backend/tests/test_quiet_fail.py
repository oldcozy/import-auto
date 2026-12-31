"""실패는 볼 사람에게 알리고, 로그인이 풀린 동안의 저절로 도는 일은 조용히 건너뛰기(이슈 #35)."""

from datetime import timedelta

import pytest

from app import models, notify
from app.agent import hold, jobs
from app.asap import status
from app.db import SessionLocal
from app.pdd import imports
from tests.conftest import login, make_user
from tests.test_agent_hold import CHECK, add, agent, claim, get, rows, seen, send, told  # noqa: F401
from tests.test_asap_bundles import make_order
from tests.test_asap_upload import ready  # noqa: F401
from tests.test_pdd_import import pdd_order, send_orders
from tests.test_pdd_pick import AGENT


def order(no="261127-000000000000001", **kw):
    """배송이 안 끝난 결제 주문."""
    kw.setdefault("tracking_no", "")
    return make_order(pdd_order_no=no, **kw)


def tracked_bundle():
    with SessionLocal() as s:
        owner = s.query(models.User).filter_by(username="mom").one()
        s.add(models.Bundle(owner_id=owner.id, bundle_no="GR000001", purpose="personal", status="applied",
                            asap_request_no="GR000001"))
        s.commit()


def scheduled(fn):
    with SessionLocal() as s:
        fn(s)
        s.commit()


def auto(job_id: int) -> bool:
    with SessionLocal() as s:
        return hold.is_auto(s.get(models.Job, job_id))


AUTO_KINDS = ("pdd_import", "asap_status", "asap_match")


# ---------------------------------------------------------------- 1. 저절로 도는 일


def test_scheduled_runs_queue_nothing_while_logged_out(agent, told):
    order()
    tracked_bundle()
    order("261127-000000000000002", tracking_no="SF0000000000009")
    seen("pdd", "login")
    seen("asap", "login")
    checks = len(rows(*CHECK.values()))
    told.clear()
    scheduled(imports.auto_import)
    scheduled(status.run_scheduled)
    assert rows(*AUTO_KINDS) == []
    assert claim(agent) is None
    assert told == [] and len(rows(*CHECK.values())) == checks  # 알림도 늘린 확인도 없다


def test_queued_auto_jobs_end_quietly_when_logout_is_found(agent, told):
    order()
    tracked_bundle()
    order("261127-000000000000002", tracking_no="SF0000000000009")
    scheduled(imports.auto_import)
    scheduled(status.run_scheduled)
    assert [j.kind for j in rows(*AUTO_KINDS)] == list(AUTO_KINDS)
    seen("pdd", "login")
    seen("asap", "login")
    checks = len(rows(*CHECK.values()))
    told.clear()
    assert claim(agent) is None
    for job in rows(*AUTO_KINDS):
        assert job.status == "cancelled" and jobs.loads(job.result)["stage"] == hold.STAGE_SKIPPED
    assert told == [] and len(rows(*CHECK.values())) == checks
    assert agent.post("/api/login", json={"username": "mom", "password": "password-1234"}).status_code == 200
    assert agent.get("/api/shipments").json()["status_job"]["status"] == "cancelled"


@pytest.mark.parametrize("path,kind", [("/api/pdd/import", "pdd_import"), ("/api/shipments/refresh", "asap_status"),
                                       ("/api/asap/match/retry", "asap_match")])
def test_person_takes_over_queued_auto_job_and_it_waits(agent, path, kind):
    order()
    tracked_bundle()
    order("261127-000000000000002", tracking_no="SF0000000000009")
    scheduled(imports.auto_import)
    scheduled(status.run_scheduled)
    [job] = rows(kind)
    assert auto(job.id)
    login(agent, "mom")
    r = agent.post(path)
    assert r.status_code == 200, r.text
    [same] = rows(kind)
    assert same.id == job.id and not auto(job.id)
    seen(hold.KINDS[kind], "login")
    assert claim(agent, kinds=[kind]) is None
    assert get(job.id).status == "queued" and jobs.loads(get(job.id).result)["stage"] == hold.STAGE_WAIT


def test_scheduled_run_does_not_turn_a_persons_job_into_auto(agent):
    tracked_bundle()
    job_id = add("asap_status", payload={"bundles": []})
    scheduled(status.run_scheduled)
    assert not auto(job_id)


@pytest.mark.parametrize("is_auto", [True, False])
def test_login_failure_of_running_import_tells_mom_only_if_she_pressed(agent, told, is_auto):
    job_id = add("pdd_import", payload=hold.auto_mark(is_auto))
    claim(agent, kinds=["pdd_import"])
    told.clear()
    send(agent, job_id, {"stage": "login", "need_admin": True}, "failed")
    mom = [t for t in told if t.startswith("가져오기가 멈췄어요")]
    assert bool(mom) is not is_auto
    assert "확인이 필요한 작업이 있어요" in told  # 관리자


def test_follow_ups_of_auto_import_are_auto(agent, told):
    order()
    scheduled(imports.auto_import)
    job = claim(agent, kinds=["pdd_import"])
    send_orders(agent, job, [pdd_order(tracking_no="SF0000000000009")])
    send(agent, job["id"], {"reached_end": True})
    follow = rows("asap_match", "pdd_fill")
    assert [j.kind for j in follow] == ["asap_match", "pdd_fill"] and all(auto(j.id) for j in follow)
    seen("asap", "login")
    told.clear()
    assert claim(agent) is None
    assert {j.status for j in rows("asap_match", "pdd_fill")} == {"cancelled"} and told == []


# ---------------------------------------------------------------- 2. 로그인이 돌아온 다음 회차


def test_next_run_after_login_brings_everything_missed(agent, told):
    order("261120-000000000000001")  # 풀린 사이에 배송이 끝남
    order("261121-000000000000002")  # 풀린 사이에 트래킹 넘버가 생김
    done = add("pdd_import", payload={"mode": "full"})  # 전체 가져오기는 전에 끝남
    with SessionLocal() as s:
        job = s.get(models.Job, done)
        job.status, job.result, job.finished_at = "done", '{"reached_end": true}', jobs.now()
        s.commit()
    seen("pdd", "login")
    scheduled(imports.auto_import)
    assert len(rows("pdd_import")) == 1
    seen("pdd", "ok")
    scheduled(imports.auto_import)
    job = claim(agent, kinds=["pdd_import"])
    assert job["payload"]["stop_after"] == "261120-000000000000001"
    assert all(k["track"] for k in job["payload"]["known"])
    summary = send_orders(agent, job, [
        pdd_order("261127-000000000000003", tracking_no="SF0000000000003"),  # 풀린 사이의 새 주문
        pdd_order("261121-000000000000002", tracking_no="SF0000000000002"),
        pdd_order("261120-000000000000001", tracking_no="SF0000000000001", delivery_status="已签收"),
    ])
    assert summary["created"] == 1 and summary["tracking_new"] == 3
    with SessionLocal() as s:
        got = {o.pdd_order_no: (o.tracking_no, o.delivery_status) for o in s.query(models.Order)}
    assert got["261120-000000000000001"] == ("SF0000000000001", "已签收")
    assert got["261121-000000000000002"][0] == "SF0000000000002"
    assert got["261127-000000000000003"][0] == "SF0000000000003"


# ---------------------------------------------------------------- 3. 실패 알림


@pytest.fixture
def notes(monkeypatch):
    make_user("son", is_admin=True)
    out = []
    monkeypatch.setattr(notify, "_send_one", lambda sub, payload: "ok")
    monkeypatch.setattr(notify, "enabled", lambda: False)
    monkeypatch.setattr(notify, "_sent_for_tests", out)
    return out


def who(username: str, notes) -> list[dict]:
    with SessionLocal() as s:
        uid = s.query(models.User).filter_by(username=username).one().id
    return [n for n in notes if n["user_id"] == uid]


def fail(client, kind: str, result: dict | None = None, status_: str = "failed") -> int:
    job_id = add(kind)
    assert claim(client, kinds=[kind])["id"] == job_id
    r = client.post(f"/api/agent/jobs/{job_id}/result",
                    json={"status": status_, "result": result or {}, "message": "시험 원문"}, headers=AGENT)
    assert r.json()["accepted"], r.text
    return job_id


@pytest.mark.parametrize("kind", ["asap_status", "asap_match", "pdd_fill", "pdd_images"])
def test_failure_goes_to_admin_once_a_day(client, user, notes, kind):
    from tests.test_pdd_pick import set_profile

    set_profile("mom")
    fail(client, kind, {"stage": "repl_error"})
    fail(client, kind, {"stage": "repl_error"})
    [note] = who("son", notes)
    assert "시험 원문" in note["body"] and who("mom", notes) == []
    with SessionLocal() as s:
        for job in s.query(models.Job):
            job.finished_at -= timedelta(days=1)
        s.commit()
    fail(client, kind)
    assert len(who("son", notes)) == 2


def test_already_told_admin_is_not_told_twice(client, user, notes):
    from tests.test_pdd_pick import set_profile

    set_profile("mom")
    fail(client, "asap_status", {"stage": "login", "need_admin": True})
    assert len(who("son", notes)) == 1
    notes.clear()
    fail(client, "asap_match", status_="needs_check")
    fail(client, "asap_status", status_="needs_check")
    assert len(who("son", notes)) == 2  # 결과를 모르는 알림은 줄이지 않는다


@pytest.mark.parametrize("result", [{"stage": "fields_mismatch"}, {"stage": "repl_error"}])
def test_upload_failure_mom_plain_admin_raw(ready, notes, result):
    client, b = ready
    client.post(f"/api/bundles/{b['id']}/upload")
    job = client.post("/api/agent/jobs/claim", json={"kinds": ["asap_upload"]}, headers=AGENT).json()["job"]
    client.post(f"/api/agent/jobs/{job['id']}/result",
                json={"status": "failed", "result": result, "message": "시험 원문"}, headers=AGENT)
    [mom] = who("mom", notes)
    [son] = who("son", notes)
    assert "시험 원문" not in mom["body"] and "잠시 멈췄어요" in mom["body"]
    assert "시험 원문" in son["body"]


# ---------------------------------------------------------------- 3-1. 가져오기: 누구에게 알림이 가는가 (이슈 #69)

MOM_STOPPED = "가져오기가 멈췄어요"
CHECK_TITLE = "확인이 필요한 작업이 있어요"
# (결과, 상태, 사람이 눌렀을 때 주인 알림, 저절로/사람 관리자 알림)
IMPORT_CASES = {
    "failed": ({"stage": "repl_error"}, "failed", MOM_STOPPED, "산 물건 가져오기에 실패했어요", MOM_STOPPED),
    "needs_check": ({}, "needs_check", "가져오기 확인이 필요해요", CHECK_TITLE, CHECK_TITLE),
    "login": ({"stage": "login", "need_admin": True}, "failed", MOM_STOPPED, CHECK_TITLE, CHECK_TITLE),
    "signal_lost": (None, "needs_check", "가져오기 확인이 필요해요", CHECK_TITLE, CHECK_TITLE),
}


def end_import(client, is_auto: bool, result: dict | None, status_: str, owner: str = "mom") -> None:
    """result=None이면 신호가 끊겨 mark_stale이 닫는다."""
    job_id = add("pdd_import", username=owner, payload=hold.auto_mark(is_auto))
    assert claim(client, kinds=["pdd_import"])["id"] == job_id
    if result is None:
        with SessionLocal() as s:
            s.get(models.Job, job_id).claimed_at -= timedelta(minutes=jobs.STALE_MINUTES + 1)
            s.commit()
            assert jobs.mark_stale(s) == 1
            s.commit()
    else:
        send(client, job_id, result, status_)


@pytest.mark.parametrize("case", IMPORT_CASES)
@pytest.mark.parametrize("is_auto", [True, False])
def test_who_hears_of_a_stopped_import(client, user, notes, is_auto, case):
    from tests.test_pdd_pick import set_profile

    set_profile("mom")
    result, status_, mom, auto_admin, person_admin = IMPORT_CASES[case]
    end_import(client, is_auto, result, status_)
    assert [n["title"] for n in who("mom", notes)] == ([] if is_auto else [mom])
    assert [n["title"] for n in who("son", notes)] == [auto_admin if is_auto else person_admin]


@pytest.mark.parametrize("case", IMPORT_CASES)
def test_admins_own_auto_import_tells_once(client, notes, case):
    from tests.test_pdd_pick import set_profile

    set_profile("son")
    result, status_, _, admin, _ = IMPORT_CASES[case]
    end_import(client, True, result, status_, owner="son")
    assert [n["title"] for n in who("son", notes)] == [admin]


def test_failed_auto_import_goes_to_admin_once_a_day(client, user, notes):
    from tests.test_pdd_pick import set_profile

    set_profile("mom")
    for _ in range(2):
        end_import(client, True, {"stage": "repl_error"}, "failed")
    assert len(who("son", notes)) == 1 and who("mom", notes) == []
    end_import(client, False, {"stage": "repl_error"}, "failed")  # 사람이 누른 것은 지금처럼 매번
    assert len(who("son", notes)) == 2 and len(who("mom", notes)) == 1


# ---------------------------------------------------------------- 4. 마지막 확인


def test_last_success_stays_when_latest_check_fails(agent):
    tracked_bundle()
    login(agent, "mom")
    agent.post("/api/shipments/refresh")
    job = claim(agent, kinds=["asap_status"])
    send(agent, job["id"], {"bundles": []})
    ok = agent.get("/api/shipments").json()["status_job"]
    assert ok["last_success_at"] == ok["finished_at"]
    with SessionLocal() as s:
        s.get(models.Job, job["id"]).finished_at -= timedelta(hours=3)
        s.commit()
    before = agent.get("/api/shipments").json()["status_job"]["last_success_at"]
    agent.post("/api/shipments/refresh")
    job = claim(agent, kinds=["asap_status"])
    send(agent, job["id"], {"stage": "repl_error"}, "failed")
    after = agent.get("/api/shipments").json()["status_job"]
    assert after["status"] == "failed" and after["last_success_at"] == before != after["finished_at"]
