"""같은 상자가 두 번 신청되지 않게, 신호가 끊긴 뒤 늦게 온 결과를 살리게(이슈 #45). 실제 Aside·에이셉에는 접속하지 않는다."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest

from app import main, models, notify
from app.agent import jobs, login_check
from app.agent import routes as agent_routes
from app.db import SessionLocal
from tests.conftest import make_user
from tests.test_asap_upload import AGENT, claim, jobs_of, ready  # noqa: F401 (ready: fixture)
from tests.test_pdd_pick import goods, start

SUBMITTED = {"stage": "submitted", "request_no": "GR0000000001"}


@pytest.fixture(autouse=True)
def admin_and_told():
    """관리자(son)를 두고, 보낸 알림을 비운다."""
    make_user("son", is_admin=True)
    notify._sent_for_tests.clear()
    agent_routes._last_seen.clear()
    yield
    agent_routes._last_seen.clear()


def make_mom_admin() -> None:
    with SessionLocal() as s:
        s.query(models.User).filter_by(username="mom").one().is_admin = True
        s.commit()


def set_auto_submit(on: bool) -> None:
    """[한 번에 신청까지] 설정. 화면 API를 거치지 않고 바로 넣는다."""
    with SessionLocal() as s:
        s.query(models.AsapSettings).one().auto_submit = on
        s.commit()


def told(username: str) -> list[str]:
    with SessionLocal() as s:
        uid = s.query(models.User).filter_by(username=username).one().id
    return [f"{n['title']} / {n['body']}" for n in notify._sent_for_tests if n["user_id"] == uid]


def add_job(bundle_id: int, submit: bool = True, status: str = "queued") -> int:
    """앞의 막음을 지나 이미 줄에 들어가 있는 작업."""
    with SessionLocal() as s:
        b = s.get(models.Bundle, bundle_id)
        payload = {"bundle_id": b.id, "bundle_no": b.bundle_no, "submit": submit}
        job = models.Job(owner_id=b.owner_id, kind="asap_upload", bundle_id=b.id, payload=json.dumps(payload), status=status)
        if status == "running":
            job.claimed_at = datetime.now()
        s.add(job)
        s.commit()
        return job.id


def get_job(job_id: int) -> models.Job:
    with SessionLocal() as s:
        return s.get(models.Job, job_id)


def lose_signal(job_id: int) -> None:
    """연결기 신호가 20분 넘게 끊겨 서버가 닫는다."""
    with SessionLocal() as s:
        job = s.get(models.Job, job_id)
        job.claimed_at = jobs.now() - timedelta(minutes=jobs.STALE_MINUTES + 1)
        job.alive_at = None
        s.commit()
        assert jobs.mark_stale(s) == 1
        s.commit()


def late(client, job_id: int, status: str, result: dict, message: str = "") -> bool:
    r = client.post(
        f"/api/agent/jobs/{job_id}/result", json={"status": status, "result": result, "message": message}, headers=AGENT
    )
    assert r.status_code == 200, r.text
    return r.json()["accepted"]


def upload_and_lose(client, bundle_id: int, submit: bool = True) -> int:
    set_auto_submit(submit)
    assert client.post(f"/api/bundles/{bundle_id}/upload").status_code == 200
    job_id = claim(client)["id"]
    lose_signal(job_id)
    notify._sent_for_tests.clear()
    return job_id


# ---------------------------------------------------------------- 1. 두 번 신청될 틈


def test_pressing_eight_times_at_once_makes_one_job(ready):  # noqa: F811
    client, b = ready
    set_auto_submit(True)
    counts = []
    for _ in range(12):
        gate = threading.Barrier(8)

        def press(_n, gate=gate):
            gate.wait()
            return client.post(f"/api/bundles/{b['id']}/upload").status_code

        with ThreadPoolExecutor(8) as pool:
            codes = list(pool.map(press, range(8)))
        assert 200 in codes and set(codes) <= {200, 400}
        counts.append(len(jobs_of(b["id"])))
        with SessionLocal() as s:
            s.query(models.Job).delete()
            s.commit()
    assert counts == [1] * 12


def test_press_and_claim_at_once_gives_one_submit(ready):  # noqa: F811
    """누르기 8번과 가져가기가 겹치고 앞 신청이 바로 '모름'으로 끝나도, 연결기에 나가는 신청은 하나다."""
    client, b = ready
    set_auto_submit(True)
    for turn in range(12):
        gate, given = threading.Barrier(12), []

        def go(n, turn=turn, gate=gate, given=given):
            gate.wait()
            if n < 8:
                return client.post(f"/api/bundles/{b['id']}/upload").status_code
            for i in range(6):
                body = {"kinds": ["asap_upload"], "claim_token": f"{turn}-{n}-{i}"}
                job = client.post("/api/agent/jobs/claim", json=body, headers=AGENT).json()["job"]
                if job:
                    given.append(job["id"])
                    late(client, job["id"], "needs_check", {"stage": "clicked"})
            return 200

        with ThreadPoolExecutor(12) as pool:
            assert set(pool.map(go, range(12))) <= {200, 400}
        assert len(given) <= 1
        with SessionLocal() as s:
            s.query(models.Job).delete()
            s.commit()


@pytest.mark.parametrize("before", ["running", "needs_check"])
@pytest.mark.parametrize("submit", [True, False])
def test_next_job_is_not_given_after_unfinished_submit(ready, before, submit):  # noqa: F811
    client, b = ready
    first = add_job(b["id"], status=before)
    second = add_job(b["id"], submit=submit)
    assert claim(client) is None
    row = get_job(second)
    assert row.status == "failed" and json.loads(row.result)["stage"] == "blocked"
    assert get_job(first).status == before
    # 어머니에게 '멈췄어요'가 가지 않고, 화면은 앞 작업을 보인다
    assert told("mom") == []
    detail = client.get(f"/api/bundles/{b['id']}").json()
    assert detail["upload"]["id"] == first and detail["upload_block"]


def test_two_waiting_submits_give_only_the_first(ready):  # noqa: F811
    client, b = ready
    first, second = add_job(b["id"]), add_job(b["id"])
    assert claim(client)["id"] == first
    assert get_job(second).status == "failed"
    assert claim(client) is None


def test_same_token_still_gets_the_same_job(ready):  # noqa: F811
    """작업 82: 대답을 잃어 같은 표로 다시 물으면, 신청 중인 그 작업을 다시 준다."""
    client, b = ready
    first = add_job(b["id"])
    add_job(b["id"])

    def ask():
        body = {"kinds": ["asap_upload"], "claim_token": "t-1"}
        return client.post("/api/agent/jobs/claim", json=body, headers=AGENT).json()["job"]["id"]

    assert ask() == ask() == first


def test_other_box_is_still_given(ready):  # noqa: F811
    client, b = ready
    add_job(b["id"], status="needs_check")
    other = client.post("/api/bundles", json={"purpose": "personal"}).json()
    mine = add_job(other["id"])
    assert claim(client)["id"] == mine


def test_applied_box_is_not_given(ready):  # noqa: F811
    client, b = ready
    job = add_job(b["id"])
    with SessionLocal() as s:
        s.get(models.Bundle, b["id"]).status = "applied"
        s.commit()
    assert claim(client) is None and get_job(job).status == "failed"


def test_admin_confirm_opens_the_door_again(ready):  # noqa: F811
    client, b = ready
    set_auto_submit(True)
    client.post(f"/api/bundles/{b['id']}/upload")
    first = claim(client)["id"]
    late(client, first, "needs_check", {"stage": "clicked"})
    add_job(b["id"])  # 겹쳐 만들어진 것
    assert claim(client) is None
    assert client.post(f"/api/bundles/{b['id']}/upload").status_code == 400
    make_mom_admin()
    assert client.post(f"/api/bundles/{b['id']}/upload/not-in-asap").status_code == 200
    assert client.post(f"/api/bundles/{b['id']}/upload").status_code == 200
    assert claim(client)["id"] > first


def test_blocked_before_login_wait(ready, monkeypatch):  # noqa: F811
    """로그인이 풀려 있어도 겹친 신청은 '로그인된 뒤 다시 눌러 주세요'라고 하지 않는다. 로그인 때문에 끝난 앞 작업은 막지 않는다."""
    client, b = ready
    monkeypatch.setattr(login_check, "lost", lambda *a, **k: models.Job(finished_at=jobs.now()))
    first = add_job(b["id"], status="needs_check")
    second = add_job(b["id"])
    assert claim(client) is None
    assert json.loads(get_job(second).result)["stage"] == "blocked" and told("mom") == []
    with SessionLocal() as s:
        s.get(models.Job, first).status = "failed"
        s.commit()
    third = add_job(b["id"])
    assert claim(client) is None
    assert json.loads(get_job(third).result)["stage"] == "login_ask_again"


# ---------------------------------------------------------------- 2. 늦게 온 결과: 올리기


def test_late_submitted_is_saved_once(ready):  # noqa: F811
    client, b = ready
    job = upload_and_lose(client, b["id"])
    assert late(client, job, "done", SUBMITTED, "에이셉에 신청했어요.") is True
    detail = client.get(f"/api/bundles/{b['id']}").json()
    assert detail["status"] == "applied" and detail["asap_request_no"] == "GR0000000001"
    assert detail["upload"]["view"] == "submitted"
    assert len(told("mom")) == 1 and "신청했어요" in told("mom")[0]
    # 같은 결과가 또 오면(대답을 잃음) 아무 일도 없다
    assert late(client, job, "done", {**SUBMITTED, "request_no": "GR0000000002"}) is False
    assert client.get(f"/api/bundles/{b['id']}").json()["asap_request_no"] == "GR0000000001"
    assert len(told("mom")) == 1


def test_same_late_result_at_once_is_saved_once(ready):  # noqa: F811
    client, b = ready
    job = upload_and_lose(client, b["id"])
    gate = threading.Barrier(4)

    def deliver(_n):
        gate.wait()
        return late(client, job, "done", SUBMITTED)

    with ThreadPoolExecutor(4) as pool:
        assert sorted(pool.map(deliver, range(4))) == [False, False, False, True]
    assert len(told("mom")) == 1


def test_late_failed_lets_the_person_try_again(ready):  # noqa: F811
    client, b = ready
    job = upload_and_lose(client, b["id"])
    assert late(client, job, "failed", {"stage": "not_ready"}, "화면이 달라요.") is True
    detail = client.get(f"/api/bundles/{b['id']}").json()
    assert detail["upload"]["view"] == "failed" and detail["upload_block"] == ""


def test_late_result_does_not_overwrite_changed_box(ready):  # noqa: F811
    client, b = ready
    job = upload_and_lose(client, b["id"])
    with SessionLocal() as s:  # 화면에서는 이제 뺄 수 없다(#48). 앞서 바뀌어 있던 상자
        s.query(models.Order).filter_by(bundle_id=b["id"]).first().bundle_id = None
        s.get(models.Bundle, b["id"]).status = "draft"
        s.commit()
    for _ in range(2):
        assert late(client, job, "done", SUBMITTED, "에이셉에 신청했어요.") is False
    detail = client.get(f"/api/bundles/{b['id']}").json()
    assert detail["status"] == "draft" and detail["asap_request_no"] == ""
    # 신청됐으므로 또 신청하지 못하게 '확인 필요'로 남는다
    assert detail["upload"]["view"] == "needs_check" and detail["upload_block"]
    assert told("mom") == []
    [note] = told("son")
    assert "GR0000000001" in note and "바뀌었어요" in note


def test_late_submitted_after_admin_confirm_closes_the_door(ready):  # noqa: F811
    """관리자가 '없음'을 확인하고 다시 누른 뒤에 '신청됨'이 늦게 오면, 줄에 있던 새 신청은 나가지 않는다."""
    client, b = ready
    make_mom_admin()
    job = upload_and_lose(client, b["id"])
    assert client.post(f"/api/bundles/{b['id']}/upload/not-in-asap").status_code == 200
    assert client.post(f"/api/bundles/{b['id']}/upload").status_code == 200
    again = jobs_of(b["id"])[-1].id
    assert again > job
    assert late(client, job, "done", SUBMITTED) is False
    assert client.get(f"/api/bundles/{b['id']}").json()["asap_request_no"] == ""
    assert len(told("son")) == 1 and "GR0000000001" in told("son")[0]
    assert claim(client) is None
    assert get_job(again).status == "failed" and get_job(job).status == "needs_check"


def test_late_result_for_box_marked_by_hand(ready):  # noqa: F811
    client, b = ready
    job = upload_and_lose(client, b["id"])
    client.put(f"/api/bundles/{b['id']}", json={"status": "applied"})
    assert late(client, job, "done", SUBMITTED) is False
    assert client.get(f"/api/bundles/{b['id']}").json()["asap_request_no"] == ""
    assert len(told("son")) == 1 and told("mom") == []


def test_late_result_for_deleted_box(ready):  # noqa: F811
    client, b = ready
    job = upload_and_lose(client, b["id"], submit=False)  # 신청까지 누르는 것이면 지울 수 없다(#48)
    assert client.delete(f"/api/bundles/{b['id']}").status_code == 200
    assert late(client, job, "done", {"stage": "ready"}) is False
    assert len(told("son")) == 1 and "지웠어요" in told("son")[0]


def test_only_lost_signal_jobs_take_late_results(ready):  # noqa: F811
    client, b = ready
    stopped = add_job(b["id"])
    assert client.post(f"/api/jobs/{stopped}/cancel").status_code == 200  # 사람이 멈춤
    assert late(client, stopped, "done", SUBMITTED) is False
    unknown = add_job(b["id"])
    claim(client)
    assert late(client, unknown, "needs_check", {"stage": "clicked"}) is True  # 연결기가 스스로 '모름'
    notify._sent_for_tests.clear()
    assert late(client, unknown, "done", SUBMITTED) is False
    assert client.get(f"/api/bundles/{b['id']}").json()["asap_request_no"] == ""
    assert notify._sent_for_tests == []


def test_other_kinds_still_drop_late_results(client, user, db):
    row = db.get(models.User, user.id)
    row.aside_profile = "p"
    job = jobs.enqueue(db, row, "asap_status", {})
    jobs.claim(db, ["asap_status"])
    db.commit()
    lose_signal(job.id)
    assert late(client, job.id, "done", {}) is False
    assert get_job(job.id).status == "needs_check"


# ---------------------------------------------------------------- 2. 늦게 온 결과: 고르기


@pytest.fixture
def lost_pick(ready):  # noqa: F811
    client, _b = ready
    start(client)
    body = {"kinds": ["pdd_pick"]}
    job = client.post("/api/agent/jobs/claim", json=body, headers=AGENT).json()["job"]["id"]
    lose_signal(job)
    notify._sent_for_tests.clear()
    return client, job


def _candidates(client) -> list[str]:
    return [c["goods_id"] for c in client.get("/api/picks/current").json()["pick"]["candidates"]]


def test_late_pick_keeps_candidates_once(lost_pick):
    client, job = lost_pick
    result = {"candidates": [goods(1), goods(2)]}
    assert late(client, job, "done", result) is True
    assert late(client, job, "done", result) is False
    assert _candidates(client) == ["1001", "1002"]
    assert len(told("mom")) == 1 and "후보 2개" in told("mom")[0]


def test_late_pick_after_new_pick_only_tells_admin(lost_pick):
    client, job = lost_pick
    start(client)
    assert late(client, job, "done", {"candidates": [goods(1), goods(2)]}) is False
    assert _candidates(client) == []
    with SessionLocal() as s:
        assert s.query(models.Candidate).count() == 0
    assert told("mom") == []
    assert len(told("son")) == 1 and "후보 2개" in told("son")[0]


# ---------------------------------------------------------------- 3. 1분 확인


def test_minute_check_closes_job_of_dead_agent(ready):  # noqa: F811
    client, b = ready
    job = add_job(b["id"], status="running")
    with SessionLocal() as s:
        s.get(models.Job, job).claimed_at = jobs.now() - timedelta(minutes=jobs.STALE_MINUTES + 1)
        s.commit()
    main._watch_once()
    assert get_job(job).status == "needs_check"
    count = len(told("son"))
    assert count == 1
    main._watch_once()
    assert len(told("son")) == count


def test_result_just_before_minute_check_is_not_overwritten(ready, monkeypatch):  # noqa: F811
    """닫을 작업을 찾은 뒤 잠그기 전에 결과가 오면, 결과를 '확인 필요'로 덮지 않는다."""
    client, b = ready
    set_auto_submit(True)
    client.post(f"/api/bundles/{b['id']}/upload")
    job = claim(client)["id"]
    lock, done = jobs._lock, []

    def late_lock(session):
        if not done:
            done.append(1)
            assert late(client, job, "done", SUBMITTED) is True
        lock(session)

    with SessionLocal() as s:
        s.get(models.Job, job).claimed_at = jobs.now() - timedelta(minutes=jobs.STALE_MINUTES + 1)
        s.commit()
        monkeypatch.setattr(jobs, "_lock", late_lock)
        assert jobs.mark_stale(s) == 0
        s.commit()
    assert get_job(job).status == "done"


# ---------------------------------------------------------------- 4. 미리 채워 보기가 끊김


def test_lost_preview_says_press_again(ready):  # noqa: F811
    client, b = ready
    client.post(f"/api/bundles/{b['id']}/upload")
    lose_signal(claim(client)["id"])
    for text in told("mom") + told("son"):
        assert "미리 채워 보기가 끊겼어요" in text or "다시 눌러 주세요" in text
        assert "신청됐는지" not in text and "실제로 됐는지" not in text
    assert len(told("mom")) == 1
    detail = client.get(f"/api/bundles/{b['id']}").json()
    assert detail["upload"]["view"] == "failed" and detail["upload"]["status"] == "needs_check"
    assert detail["upload_block"] == ""
    titles = [i["title"] for i in client.get("/api/asap/todo").json()["items"]]
    assert "에이셉에 신청됐는지 확인이 필요해요" not in titles
    assert client.post(f"/api/bundles/{b['id']}/upload").status_code == 200


def test_lost_submit_still_says_unknown(ready):  # noqa: F811
    client, b = ready
    set_auto_submit(True)
    client.post(f"/api/bundles/{b['id']}/upload")
    lose_signal(claim(client)["id"])
    assert "다시 누르지 마세요" in told("mom")[0]
    detail = client.get(f"/api/bundles/{b['id']}").json()
    assert detail["upload"]["view"] == "needs_check" and detail["upload_block"]


def test_late_preview_ready_can_be_submitted(ready):  # noqa: F811
    client, b = ready
    job = upload_and_lose(client, b["id"], submit=False)
    assert late(client, job, "done", {"stage": "ready"}) is True
    detail = client.get(f"/api/bundles/{b['id']}").json()
    assert detail["upload"]["view"] == "ready" and detail["submit_block"] == ""
