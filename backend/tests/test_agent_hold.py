"""로그인이 풀린 것을 알면 작업을 시작하지 않고 기다리기(app/agent/hold.py, 이슈 #30)."""

import json
from datetime import timedelta

import pytest

from app import models, notify
from app.agent import hold, jobs, login_check, qr_login
from app.agent import routes as agent_routes
from app.config import get_settings
from app.db import SessionLocal
from tests.conftest import make_user
from tests.test_asap_jobs import asap_jobs
from tests.test_asap_upload import ready  # noqa: F401  올릴 수 있는 상자
from tests.test_pdd_jobs import pdd_jobs
from tests.test_pdd_pick import AGENT, set_profile

ALL_KINDS = [*pdd_jobs.HANDLERS, *asap_jobs.HANDLERS]
CHECK = login_check.SERVICES


@pytest.fixture
def told(monkeypatch):
    out = []
    monkeypatch.setattr(notify, "notify_admins", lambda session, title, body="", url="/": out.append(title) or 1)
    monkeypatch.setattr(notify, "notify", lambda session, owner_id, title, body="", url="/": out.append(f"{title} | {body}") or 1)
    return out


@pytest.fixture
def agent(client, user, told):
    """연결기가 붙어 있고 mom의 프로필이 정해진 서버. 다시 붙은 뒤의 확인은 이미 끝난 것으로 둔다."""
    set_profile("mom")
    client.get("/api/agent/ping", headers=AGENT)
    agent_routes._reconnected["check"] = False
    yield client
    agent_routes._last_seen.clear()


def add(kind: str, username: str = "mom", payload: dict | None = None) -> int:
    with SessionLocal() as s:
        owner = s.query(models.User).filter_by(username=username).one()
        job = jobs.enqueue(s, owner, kind, payload or {})
        s.commit()
        return job.id


def get(job_id: int) -> models.Job:
    with SessionLocal() as s:
        return s.get(models.Job, job_id)


def rows(*kinds: str) -> list[models.Job]:
    with SessionLocal() as s:
        return s.query(models.Job).filter(models.Job.kind.in_(kinds)).order_by(models.Job.id).all()


def claim(client, token: str = "", kinds: list[str] | None = None) -> dict | None:
    r = client.post("/api/agent/jobs/claim", json={"kinds": kinds or ALL_KINDS, "claim_token": token}, headers=AGENT)
    assert r.status_code == 200, r.text
    return r.json()["job"]


def send(client, job_id: int, result: dict, status: str = "done") -> None:
    r = client.post(f"/api/agent/jobs/{job_id}/result", json={"status": status, "result": result}, headers=AGENT)
    assert r.json()["accepted"], r.text


def seen(service: str, state: str | None, username: str = "mom", payload: dict | None = None) -> int:
    """방금 끝난 로그인 확인. state=None이면 상태를 못 읽은 것."""
    with SessionLocal() as s:
        owner = s.query(models.User).filter_by(username=username).one()
        job = jobs.enqueue(s, owner, CHECK[service], payload or {}, dedupe=False)
        job.status, job.claimed_at = "running", jobs.now()
        jobs.finish(s, job, "done" if state else "failed", {"state": state, "list_shown": state == "ok"} if state else {})
        s.commit()
        return job.id


def pass_time(minutes: float) -> None:
    """모든 기록이 그만큼 전에 있었던 것으로 바꾼다(기다리기 시작한 시각까지)."""
    ago = timedelta(minutes=minutes)
    with SessionLocal() as s:
        for job in s.query(models.Job):
            job.created_at -= ago
            job.claimed_at = job.claimed_at and job.claimed_at - ago
            job.finished_at = job.finished_at and job.finished_at - ago
            mark = jobs.loads(job.result)
            if "since" in mark:
                since = jobs.datetime.fromisoformat(mark["since"]) - ago
                job.result = json.dumps({**mark, "since": since.isoformat()})
        s.commit()


# ---------------------------------------------------------------- 1. 풀린 것을 알면 주지 않는다


def test_lists_are_exactly_what_was_decided():
    assert set(hold.KINDS) == {"pdd_pick", "pdd_images", "pdd_import", "pdd_wish_check", "pdd_fill", "asap_status", "asap_match"}
    assert set(hold.ASK_AGAIN) == {"asap_upload"}


@pytest.mark.parametrize("kind", sorted(hold.KINDS))
@pytest.mark.parametrize("state", ["login", "security"])
def test_waits_and_starts_by_itself_after_login(agent, kind, state):
    service = hold.KINDS[kind]
    label = {"pdd": "핀둬둬", "asap": "에이셉"}[service]
    seen(service, state)
    job_id = add(kind)
    assert claim(agent) is None
    job = get(job_id)
    assert job.status == "queued" and job.message == f"{label} 로그인을 기다려요. 로그인되면 저절로 시작해요"
    assert {k: v for k, v in jobs.loads(job.result).items() if k != "since"} == {"stage": "login_wait", "service": service}
    seen(service, "ok")
    assert claim(agent)["id"] == job_id
    job = get(job_id)
    assert job.status == "running" and (job.result, job.message) == ("{}", "")  # 표시를 지운다


@pytest.mark.parametrize("state", [None, "ok"])
def test_unknown_or_ok_starts_at_once(agent, state):
    if state:
        seen("pdd", state)
    job_id = add("pdd_import")
    assert claim(agent)["id"] == job_id


def test_other_site_state_does_not_matter(agent):
    seen("asap", "login")
    seen("pdd", "ok")
    held, free = add("pdd_fill"), add("pdd_import")  # pdd_fill은 에이셉을 읽는다
    assert claim(agent)["id"] == free
    assert get(held).status == "queued"


@pytest.mark.parametrize("kind", ["pdd_cart_import", "pdd_qr_login", "pdd_login_check", "asap_login_check"])
def test_kinds_not_in_list_are_never_held(agent, kind):
    seen("pdd", "login")
    seen("asap", "login")
    job_id = add(kind)
    assert claim(agent)["id"] == job_id


def test_held_job_does_not_block_other_site(agent):
    seen("pdd", "login")
    held, other = add("pdd_import"), add("asap_status")
    assert claim(agent)["id"] == other
    assert get(held).status == "queued" and jobs.loads(get(held).result)["stage"] == "login_wait"  # 뒤의 것을 줘도 표시는 붙는다


def test_state_is_per_profile(agent):
    make_user("son")
    set_profile("son", "p-son")
    make_user("aunt")
    set_profile("aunt", "p-mom")  # mom과 같은 프로필: mom 이름으로 확인한 상태를 함께 쓴다
    seen("pdd", "login")
    aunt, son = add("pdd_import", "aunt"), add("pdd_import", "son")
    assert claim(agent)["id"] == son
    assert get(aunt).status == "queued"


def test_check_turned_off_never_holds(agent, monkeypatch):
    """정기 확인을 끄면 옛 '풀림'이 바뀔 길이 없으므로 예전처럼 바로 시작한다."""
    seen("pdd", "login")
    monkeypatch.setattr(get_settings(), "login_check_minutes", 0)
    job_id = add("pdd_import")
    assert claim(agent)["id"] == job_id


# ---------------------------------------------------------------- 3. 신청·올리기


ASK = "에이셉 로그인이 풀려 있어요. 로그인된 뒤 다시 눌러 주세요"


@pytest.fixture
def box(ready, agent):  # noqa: F811
    return agent, ready[1]["id"]


def test_upload_is_refused_when_login_is_lost(box):
    client, bundle_id = box
    seen("asap", "login")
    r = client.post(f"/api/bundles/{bundle_id}/upload")
    assert r.status_code == 400 and r.json()["detail"] == ASK
    assert rows("asap_upload") == []
    seen("asap", "ok")
    assert claim(client) is None  # 저절로 시작할 것이 없다
    assert client.post(f"/api/bundles/{bundle_id}/upload").status_code == 200


def test_submit_is_refused_and_test_result_is_kept(box):
    client, bundle_id = box
    client.post(f"/api/bundles/{bundle_id}/upload")
    send(client, claim(client)["id"], {"stage": "ready"})
    seen("asap", "security")
    r = client.post(f"/api/bundles/{bundle_id}/submit")
    assert r.status_code == 400 and r.json()["detail"] == ASK
    seen("asap", "ok")
    assert client.post(f"/api/bundles/{bundle_id}/submit").status_code == 200  # 미리 채워 본 것은 그대로다


CHECKING = "에이셉 로그인이 풀려 있어요. 지금 로그인을 다시 확인하고 있어요. 잠시 뒤 다시 눌러 주세요"


def test_refused_press_checks_login_at_once(box):
    """사람이 Aside에서 직접 로그인했으면 다음 정기 확인(30분)이 아니라 바로 확인해서 다시 누를 수 있게 한다."""
    client, bundle_id = box
    seen("asap", "login")
    pass_time(10)
    for _ in range(2):  # 잇달아 눌러도 확인은 하나, 줄에 있는 동안은 같은 말
        r = client.post(f"/api/bundles/{bundle_id}/upload")
        assert r.status_code == 400 and r.json()["detail"] == CHECKING
    assert [jobs.loads(j.payload) for j in rows(CHECK["asap"])[1:]] == [{"waiting_job": True}]
    assert rows("asap_upload") == [] and rows(CHECK["pdd"]) == []
    send(client, claim(client)["id"], {"state": "ok"})
    assert claim(client) is None  # 저절로 올리지 않는다
    assert client.post(f"/api/bundles/{bundle_id}/upload").status_code == 200


def test_refused_presses_share_five_minute_limit(box):
    client, bundle_id = box
    seen("asap", "login")
    pass_time(6)
    client.post(f"/api/bundles/{bundle_id}/upload")
    send(client, claim(client)["id"], {"state": "login"})
    add("asap_status")
    assert claim(client) is None and claim(client) is None  # 거절 때 한 확인도 기다리는 작업의 5분에 든다
    assert client.post(f"/api/bundles/{bundle_id}/upload").json()["detail"] == ASK  # 방금 확인했다
    assert len(rows(CHECK["asap"])) == 2


def test_refused_press_does_not_check_when_pc_is_off(box):
    client, bundle_id = box
    seen("asap", "login")
    pass_time(10)
    agent_routes._last_seen.clear()
    assert client.post(f"/api/bundles/{bundle_id}/upload").json()["detail"] == ASK
    assert len(rows(CHECK["asap"])) == 1


def test_refused_presses_never_press_login(box, monkeypatch):
    """한 시간 동안 1분마다 눌러도 저절로 로그인은 정기 확인에서만 두 번이다."""
    client, bundle_id = box
    monkeypatch.setattr(get_settings(), "asap_auto_login", True)
    seen("asap", "ok")
    pressed = []
    for minute in range(90):
        if minute % 30 == 0:
            with SessionLocal() as s:
                login_check.enqueue_all(s)
                s.commit()
        if minute:
            assert client.post(f"/api/bundles/{bundle_id}/upload").status_code == 400
        while job := claim(client):
            if job["payload"].get("auto_login"):
                pressed.append(minute)
            send(client, job["id"], {"state": "login"})
        pass_time(1)
    assert pressed == [0, 30]


def test_queued_upload_ends_and_never_starts_by_itself(box, told):
    client, bundle_id = box
    client.post(f"/api/bundles/{bundle_id}/upload")
    seen("asap", "login")
    assert claim(client) is None
    [job] = rows("asap_upload")
    assert (job.status, job.message) == ("failed", ASK)
    assert any(ASK in t for t in told)  # 누른 사람에게 같은 말로 알린다
    seen("asap", "ok")
    assert claim(client) is None and len(rows("asap_upload")) == 1


def test_upload_ignores_pdd_login(box):
    client, bundle_id = box
    seen("pdd", "login")
    assert client.post(f"/api/bundles/{bundle_id}/upload").status_code == 200
    assert claim(client)["kind"] == "asap_upload"


# ---------------------------------------------------------------- 4. 한 시간


@pytest.mark.parametrize("minutes,status", [(59, "running"), (61, "failed")])
def test_too_long_wait_does_not_start_after_login(agent, minutes, status):
    seen("pdd", "login")
    job_id = add("pdd_import")
    claim(agent)
    pass_time(minutes)
    seen("pdd", "ok")
    claim(agent)
    job = get(job_id)
    assert job.status == status
    if status == "failed":
        assert job.message == "오래 기다려서 시작하지 않았어요. 필요하면 다시 눌러 주세요"
        assert jobs.loads(job.result) == {"stage": "login_wait_expired", "service": "pdd"}


def test_too_long_wait_ends_even_if_login_is_still_lost(agent):
    seen("pdd", "login")
    job_id = add("pdd_import")
    claim(agent)
    pass_time(61)
    claim(agent)
    assert get(job_id).status == "failed"


def test_waiting_for_turn_or_pc_is_not_waiting_for_login(agent):
    """로그인과 상관없이 오래 줄에 있던 작업(PC가 꺼져 있었음, 앞의 일이 길었음)은 예전처럼 시작한다."""
    seen("pdd", "ok")
    job_id = add("pdd_import")
    pass_time(180)
    assert claim(agent)["id"] == job_id


def test_wait_counts_from_when_both_are_true(agent):
    old = add("pdd_import")  # 줄에 3시간 있었지만 풀린 것은 방금 알았다
    pass_time(180)
    seen("pdd", "login")
    claim(agent)
    assert get(old).status == "queued"
    with SessionLocal() as s:
        s.query(models.Job).delete()
        s.commit()
    seen("pdd", "login")  # 풀린 것을 안 채로 PC가 꺼져 두 시간 동안 한 번도 묻지 않았다
    late = add("pdd_import")
    pass_time(120)
    claim(agent)
    assert get(late).status == "failed"


def test_turn_after_login_is_not_counted(agent):
    """로그인된 뒤 앞의 일이 길어 한 시간이 넘어도 시작한다."""
    seen("pdd", "login")
    first, second = add("pdd_pick"), add("pdd_import")
    claim(agent)
    pass_time(30)
    seen("pdd", "ok")
    assert claim(agent)["id"] == first
    pass_time(50)
    send(agent, first, {"stage": "picked", "candidates": []})
    assert claim(agent)["id"] == second


# ---------------------------------------------------------------- 5. 화면·취소


def test_screen_sees_wait_and_cancel_works(agent, user):
    from tests.conftest import login

    login(agent, "mom")
    seen("pdd", "login")
    agent.post("/api/pdd/import")
    claim(agent)
    job = agent.get("/api/pdd/import").json()["job"]
    assert job["status"] == "queued" and job["result"]["stage"] == "login_wait" and job["result"]["service"] == "pdd"
    assert agent.post(f"/api/jobs/{job['id']}/cancel").json()["status"] == "cancelled"
    seen("pdd", "ok")
    assert claim(agent) is None


def test_shipments_screen_sees_wait(box):
    client, _ = box
    seen("asap", "login")
    add("asap_status")
    assert client.get("/api/shipments").json()["status_job"]["login_wait"] is False
    claim(client)
    assert client.get("/api/shipments").json()["status_job"]["login_wait"] is True
    seen("asap", "ok")
    claim(client)
    assert client.get("/api/shipments").json()["status_job"]["login_wait"] is False


# ---------------------------------------------------------------- 로그인 확인과 함께


def test_held_job_is_not_busy(agent):
    """기다리는 작업을 '바쁨'으로 세면 로그인돼도 영영 모른다. 다른 작업은 예전처럼 바쁨이다."""
    seen("pdd", "login")
    add("pdd_import")
    with SessionLocal() as s:
        assert len(login_check.enqueue_all(s)) == 2
        s.rollback()
        jobs.enqueue(s, s.query(models.User).one(), "asap_status", {})
        assert login_check.enqueue_all(s) == []


def test_checked_every_five_minutes_only_while_waiting(agent):
    seen("pdd", "login")
    pass_time(20)
    assert claim(agent) is None and len(rows(CHECK["pdd"])) == 1  # 기다리는 작업이 없으면 늘리지 않는다
    job_id = add("pdd_import")
    claim(agent)
    job = claim(agent)
    assert job["kind"] == CHECK["pdd"] and job["payload"] == {"waiting_job": True}
    send(agent, job["id"], {"state": "login"})
    for minutes in (0, 4):
        pass_time(minutes)
        assert claim(agent) is None and claim(agent) is None  # 5분이 안 됐다
    pass_time(1.1)
    claim(agent)
    job = claim(agent)
    assert job["kind"] == CHECK["pdd"]
    assert rows(CHECK["asap"]) == []  # 기다리는 사이트만
    send(agent, job["id"], {"state": "ok"})  # 사람이 Aside에서 직접 로그인했다
    assert claim(agent)["id"] == job_id


def test_extra_checks_never_press_login(agent, monkeypatch):
    """늘린 확인은 읽기만 한다. 저절로 로그인은 정기 확인에서만, 다 합쳐 두 번."""
    monkeypatch.setattr(get_settings(), "asap_auto_login", True)
    seen("asap", "ok")
    pressed, extras = [], 0
    for minute in range(0, 180):
        with SessionLocal() as s:
            if minute % 30 == 0:
                login_check.enqueue_all(s)
            s.commit()
        if not [j for j in rows("asap_status") if j.status == "queued"]:
            add("asap_status")
        while job := claim(agent):
            assert job["kind"] != "asap_status" or minute == 0
            if job["kind"] == CHECK["asap"]:
                if job["payload"].get("auto_login"):
                    pressed.append(minute)
                    send(agent, job["id"], {"state": "login", "relogin": "failed"})
                    continue
                extras += job["payload"].get("waiting_job", False)
            send(agent, job["id"], {"state": "ok" if job["kind"] == CHECK["pdd"] else "login"})
        pass_time(1)
    assert pressed == [0, 30] and extras > 20


@pytest.mark.parametrize("running", [False, True])
def test_extra_check_does_not_swallow_regular_one(agent, monkeypatch, running):
    """늘린 확인이 줄에 있거나 도는 중에 정기 확인 때가 와도 저절로 로그인을 거르지 않는다."""
    monkeypatch.setattr(get_settings(), "asap_auto_login", True)
    seen("asap", "login")
    add("asap_status")
    pass_time(20)
    claim(agent)
    if running:
        extra = claim(agent)
        assert extra["payload"] == {"waiting_job": True}
    with SessionLocal() as s:
        login_check.enqueue_all(s)
        login_check.enqueue_all(s)  # 되풀이해도 하나만
        s.commit()
    if running:
        send(agent, extra["id"], {"state": "login"})
    sent = [j["payload"] for j in iter(lambda: claim(agent), None) if j["kind"] == CHECK["asap"]]
    assert sent == [{"auto_login": True}]


def test_extra_unknown_checks_do_not_forget_state(agent):
    """늘린 확인이 상태를 못 읽어도 status.txt와 기다림이 마지막으로 안 상태를 잊지 않는다."""
    seen("pdd", "login")
    for _ in range(15):
        seen("pdd", None, payload={"waiting_job": True})
    assert agent.get("/api/agent/status.txt").text.split()[4] == "1"
    job_id = add("pdd_import")
    claim(agent)
    assert get(job_id).status == "queued"


def test_extra_checks_do_not_repeat_alert(agent, told):
    seen("pdd", "ok")
    seen("pdd", "login")
    for state in ["login", *[None] * 12, "login", "login"]:
        seen("pdd", state, payload={"waiting_job": True})
    assert told == ["핀둬둬 로그인이 풀렸어요"]


# ---------------------------------------------------------------- QR·표·같은 종류 하나


def qr_ok(client) -> str:
    job_id = add(qr_login.KIND)
    assert claim(client)["id"] == job_id  # 다른 것이 기다려도 QR은 먼저 나간다
    send(client, job_id, {"stage": "qr_login", "state": "ok"})
    return jobs.loads(get(job_id).result).get("resumed", "")


def test_qr_login_counts_as_confirmed(agent):
    seen("pdd", "login")
    job_id = add("pdd_import")
    claim(agent)
    qr_ok(agent)
    assert claim(agent)["id"] == job_id  # 다음 정기 확인을 기다리지 않는다
    send(agent, job_id, {"stage": "import"}, "failed")
    seen("pdd", "login")  # 그 뒤 다시 풀렸으면 다시 기다린다
    again = add("pdd_import")
    claim(agent)
    assert get(again).status == "queued"


def test_failed_qr_or_other_profile_does_not_confirm(agent):
    make_user("son")
    set_profile("son", "p-son")
    seen("pdd", "login")
    add("pdd_import")
    for username, state in (("mom", "timeout"), ("son", "ok")):
        qr = add(qr_login.KIND, username)
        assert claim(agent)["id"] == qr
        send(agent, qr, {"stage": "qr_login", "state": state})
        assert claim(agent) is None


@pytest.mark.parametrize("pressed_again", [True, False])
def test_same_work_runs_once_after_qr(agent, pressed_again):
    """로그인으로 멈춘 일과 그 뒤에 눌러 기다리는 같은 일: QR 뒤에 한 번만 돈다."""
    stopped = add("pdd_import")
    claim(agent)
    send(agent, stopped, {"stage": "login", "need_admin": True}, "failed")
    seen("pdd", "login")
    if pressed_again:
        held = add("pdd_import")
        assert add("pdd_import") == held  # 다시 눌러도 하나만
        claim(agent)
    assert qr_ok(agent) == ("" if pressed_again else "pdd_import")
    job = claim(agent)
    assert job["kind"] == "pdd_import"
    send(agent, job["id"], {"stage": "import"}, "failed")
    assert claim(agent) is None and len(rows("pdd_import")) == 2


def test_expired_job_is_not_resumed_by_qr(agent):
    seen("pdd", "login")
    add("pdd_import")
    claim(agent)
    pass_time(61)
    claim(agent)
    assert qr_ok(agent) == "" and claim(agent) is None


def test_claim_token_gives_same_job_even_if_login_is_lost_meanwhile(agent):
    seen("pdd", "ok")
    job_id = add("pdd_import")
    assert claim(agent, "t1")["id"] == job_id
    seen("pdd", "login")
    assert claim(agent, "t1")["id"] == job_id  # 대답을 잃어 다시 물음
    held = add("pdd_wish_check")
    assert claim(agent, "t2") is None
    assert get(held).claim_token == ""


# ---------------------------------------------------------------- status.txt


def test_status_txt_shape_and_running_count(agent):
    seen("pdd", "login")
    add("pdd_import")
    claim(agent)
    numbers = agent.get("/api/agent/status.txt").text.split()
    assert len(numbers) == 5 and all(n.isdigit() for n in numbers)
    assert numbers[3:] == ["0", "1"]  # 기다리는 작업은 '진행 중'이 아니다
