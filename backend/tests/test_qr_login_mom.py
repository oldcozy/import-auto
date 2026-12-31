"""어머니(보통 계정)가 자기 휴대폰으로 핀둬둬에 로그인하기(app/agent/qr_login.py, 이슈 #81).

/api/pdd-login 셋만 보통 계정에게 열려 있고, 자기 Aside 프로필의 것만 보이고 눌린다. 그림은 앞 바이트만 PNG인 가짜다.
"""

import json

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app import models, notify
from app.agent import jobs, login_check, qr_login
from app.auth import require_admin
from app.db import SessionLocal
from app.main import app
from tests.conftest import login, make_user
from tests.test_agent_hold import seen
from tests.test_pdd_pick import AGENT, set_profile
from tests.test_qr_login import QR1, QR2, add_job, all_jobs, b64, fresh, send, told  # noqa: F401

STATE, IMAGE = "/api/pdd-login", "/api/pdd-login/image"
CALLS = [("GET", STATE), ("POST", STATE), ("GET", IMAGE)]
KIND = qr_login.KIND
ADMIN_WORDS = ("노트북", "Aside", "http", "pinduoduo", "yangkeduo", "관리자", "Sign in", "퍼즐", "문자", "puzzle", "sms", "chooser")
HOME = qr_login.HOMES[0]


@pytest.fixture
def mom(client, user):
    """어머니(p-mom)로 로그인. 관리자(p-son)와 다른 프로필의 이모(p-aunt)도 있다."""
    make_user("son", is_admin=True)
    make_user("aunt")
    for name in ("mom", "son", "aunt"):
        set_profile(name, f"p-{name}")
    return login(client, "mom")


@pytest.fixture
def connector():
    with TestClient(app) as c:
        yield c


def finish(connector, job_id: int, status: str = "failed", message: str = f"노트북 Aside에서 핀둬둬 로그인 화면({HOME})을 여세요", **result):
    r = connector.post(f"/api/agent/jobs/{job_id}/result", headers=AGENT,
                       json={"status": status, "message": message, "result": {"home": HOME, **result}})
    assert r.json()["accepted"] is True


def claim(connector) -> int:
    return connector.post("/api/agent/jobs/claim", json={"kinds": [KIND]}, headers=AGENT).json()["job"]["id"]


def no_admin_words(r) -> bool:
    text = json.dumps(r.json(), ensure_ascii=False)
    return not [w for w in ADMIN_WORDS if w in text]


# ---------------------------------------------------------------- 누가 할 수 있나


def test_needs_login(client, user):
    for method, path in CALLS:
        assert client.request(method, path).status_code == 401
        assert client.request(method, path, headers=AGENT).status_code == 401


def admin_only_routes() -> set[tuple[str, str]]:
    def uses(dependant) -> bool:
        return dependant.call is require_admin or any(uses(d) for d in dependant.dependencies)

    def walk(routes):
        for route in routes:
            if isinstance(route, APIRoute):
                yield route
            else:
                yield from walk(getattr(getattr(route, "original_router", route), "routes", None) or [])

    return {(m, r.path) for r in walk(app.routes) if uses(r.dependant) for m in r.methods}


ADMIN_ONLY = {("GET", "/api/bundles/others"), ("GET", "/api/login-check"), ("POST", "/api/login-check"), ("PUT", "/api/pdd/settings")}


def test_other_admin_apis_are_still_closed(mom):
    """require_admin을 쓰는 API의 목록이 그대로이고 어머니에게 403이다."""
    assert {(m, path if path.startswith("/api") else f"/api{path}") for m, path in admin_only_routes()} == ADMIN_ONLY
    for method, path in ADMIN_ONLY:
        r = mom.request(method, path, json={"pick_prompt": "x"} if method == "PUT" else None)
        assert r.status_code == 403, (method, path, r.text)
    assert mom.post("/api/bundles/1/upload/not-in-asap").status_code == 403  # 함수 안에서 막는 것


def test_own_login_from_button_to_done(mom, connector, told):
    seen("pdd", "login")
    told.clear()  # 풀렸다는 알림은 여기서 보지 않는다
    assert mom.get(STATE).json() | {"agent_online": True} == {
        "state": "idle", "seen": "", "image_no": 0, "image_id": "", "image_left": 0, "left": 0, "queued": False,
        "for_pick": False, "by_hand": False, "resumed": "", "message": "", "home": "", "agent_online": True,
        "can_start": True, "told": False, "unsure": False}
    r = mom.post(STATE)
    assert r.status_code == 200 and r.json()["state"] == "loading" and r.headers["cache-control"] == "no-store"
    assert mom.post(STATE).json()["queued"] is True and len(all_jobs(KIND)) == 1  # 두 번 눌러도 하나
    with SessionLocal() as s:
        assert s.get(models.User, all_jobs(KIND)[0].owner_id).username == "mom"

    job_id = claim(connector)
    send(connector, job_id, image=QR1, home=HOME)
    view, r = mom.get(STATE), mom.get(IMAGE)
    assert view.json()["state"] == "qr" and no_admin_words(view) and view.headers["cache-control"] == "no-store"
    assert r.content == QR1 and r.headers["cache-control"] == "no-store"
    first = view.json()["image_id"]
    send(connector, job_id, image=QR2)
    assert mom.get(STATE).json()["image_id"] != first and mom.get(IMAGE).content == QR2  # 저장한 그림과 견줄 번호

    finish(connector, job_id, "done", state="ok", seen="qr")
    view = mom.get(STATE).json()
    assert view["state"] == "ok" and view["can_start"] is False and mom.get(IMAGE).status_code == 404
    assert told == [] and mom.post(STATE).status_code == 400
    assert len(all_jobs(KIND)) == 1


@pytest.mark.parametrize("state", ["login", "security", "ok", None])
def test_only_when_blocked(mom, state):
    seen("pdd", state)
    seen("asap", "login")  # 에이셉이 막힌 것은 상관없다
    r = mom.post(STATE)
    if state in ("login", "security"):
        assert r.status_code == 200 and len(all_jobs(KIND)) == 1
    else:
        assert r.status_code == 400 and no_admin_words(r) and r.json()["detail"] == "지금은 핀둬둬 로그인을 하지 않아도 돼요."
        assert all_jobs(KIND) == [] and mom.get(STATE).json()["can_start"] is False


def test_without_profile(mom, connector):
    """프로필이 없으면 프로필 없는 다른 계정의 작업도 자기 것으로 치지 않는다."""
    set_profile("mom", "")
    set_profile("aunt", "")
    job_id = add_job(KIND, "running", username="aunt")
    send(connector, job_id, image=QR1)
    assert mom.get(STATE).json()["state"] == "idle" and mom.get(IMAGE).status_code == 404
    r = mom.post(STATE)
    assert r.status_code == 400 and no_admin_words(r) and len(all_jobs(KIND)) == 1


@pytest.mark.parametrize("owner", ["aunt", "son"])
@pytest.mark.parametrize("kind", [KIND, "pdd_pick"])
def test_other_profiles_login_is_hidden_and_untouched(mom, connector, owner, kind):
    seen("pdd", "login")
    job_id = add_job(kind, "running", username=owner)
    send(connector, job_id, image=QR1, home=HOME)
    view = mom.get(STATE).json()
    assert view["state"] == "idle" and view["left"] == view["image_left"] == view["image_no"] == 0 and view["image_id"] == ""
    assert mom.get(IMAGE).status_code == 404
    before = [(j.id, j.payload) for j in all_jobs(kind)]
    r = mom.post(STATE)
    assert r.status_code == 400 and "다른 로그인" in r.json()["detail"] and no_admin_words(r)
    assert [(j.id, j.payload) for j in all_jobs(kind)] == before and len(all_jobs(KIND)) == (kind == KIND)
    assert qr_login._slot.resend is False and qr_login._slot.image == QR1
    finish(connector, job_id, state="timeout", seen="puzzle")
    assert mom.get(STATE).json()["state"] == "idle"  # 끝난 결과도 보이지 않는다


def test_others_queued_login_is_untouched(mom):
    seen("pdd", "login")
    add_job(KIND, "queued", username="aunt")
    assert mom.get(STATE).json()["state"] == "idle"
    assert mom.post(STATE).status_code == 400 and len(all_jobs(KIND)) == 1


def test_same_profile_of_another_account(mom, connector):
    """같은 프로필을 쓰는 계정이 시작한 것은 자기 로그인이다. 막힌 줄 아직 몰라도 보인다."""
    set_profile("aunt", "p-mom")
    send(connector, add_job(KIND, "running", username="aunt"), image=QR1)
    assert mom.get(STATE).json()["state"] == "qr" and mom.get(IMAGE).content == QR1
    assert mom.post(STATE).status_code == 200 and len(all_jobs(KIND)) == 1


def test_own_pick_waiting_for_qr(mom, connector):
    send(connector, add_job("pdd_pick", "running"), image=QR1)
    r = mom.post(STATE)
    assert r.status_code == 200 and r.json()["state"] == "qr" and r.json()["for_pick"] is True and r.json()["can_start"] is True
    assert mom.get(IMAGE).content == QR1 and all_jobs(KIND) == []


def test_admin_still_sees_every_profile(mom, connector):
    send(connector, add_job(KIND, "running"), "puzzle", home=HOME)
    view = login(mom, "son").get(STATE).json()
    assert view["state"] == "manual" and view["seen"] == "puzzle" and view["home"] == HOME
    assert not {"can_start", "told", "unsure"} & set(view)


# ---------------------------------------------------------------- QR이 안 나올 때


@pytest.mark.parametrize("what", ["chooser", "sms", "puzzle", "password", "unknown"])
def test_no_qr_tells_admin_once_and_mom_shortly(mom, connector, told, what):
    seen("pdd", "login")
    told.clear()  # 풀렸다는 알림은 여기서 보지 않는다
    mom.post(STATE)
    job_id = claim(connector)
    for _ in range(3):
        send(connector, job_id, what, home=HOME)
    live = mom.get(STATE)
    during = what in ("sms", "puzzle")  # 이 둘은 나온 때 바로 알린다
    assert live.json()["state"] == "manual" and live.json()["told"] is during and len(told) == during
    assert no_admin_words(live)
    finish(connector, job_id, state="timeout", seen=what)
    ended = mom.get(STATE)
    assert ended.json()["state"] == "manual" and ended.json()["told"] is True and no_admin_words(ended)
    assert ended.json()["can_start"] is True
    assert len(told) == 1 and told[0][2] == "/pdd-login" and HOME in told[0][1] and len(told[0][1]) <= 150


@pytest.mark.parametrize("result,alerts,state,unsure", [
    ({"state": "error", "seen": ""}, 1, "failed", False),
    ({"state": "expired", "seen": "qr", "expiry": "failed"}, 1, "failed", False),  # QR을 못 불러옴
    ({"state": "expired", "seen": "qr"}, 0, "expired", False),
    ({"state": "timeout", "seen": "qr"}, 0, "expired", False),
    ({"state": "not_confirmed", "seen": "qr"}, 0, "failed", True),
])
def test_how_it_ended(mom, connector, told, result, alerts, state, unsure):
    seen("pdd", "login")
    told.clear()  # 풀렸다는 알림은 여기서 보지 않는다
    mom.post(STATE)
    finish(connector, claim(connector), **result)
    view = mom.get(STATE)
    assert view.json()["state"] == state and view.json()["unsure"] is unsure and view.json()["told"] is bool(alerts)
    assert len(told) == alerts and no_admin_words(view)


def test_admins_own_try_is_not_alerted_at_end_unless_mom_joined(mom, connector, told):
    seen("pdd", "login")
    told.clear()  # 풀렸다는 알림은 여기서 보지 않는다
    for joined in (False, True):
        job_id = add_job(KIND, "running")
        if joined:
            assert mom.post(STATE).status_code == 200
        finish(connector, job_id, state="timeout", seen="unknown")
        assert len(told) == joined


def test_not_told_when_alert_did_not_go_out(mom, connector, monkeypatch):
    """받을 기기가 없어 알림이 안 나갔으면 '알렸어요'라고 하지 않는다."""
    monkeypatch.setattr(notify, "notify_admins", lambda *a, **k: 0)
    seen("pdd", "login")
    mom.post(STATE)
    finish(connector, claim(connector), state="timeout", seen="unknown")
    assert mom.get(STATE).json()["told"] is False


def test_lost_signal_is_alerted_once(mom, connector, told):
    seen("pdd", "login")
    told.clear()  # 풀렸다는 알림은 여기서 보지 않는다
    mom.post(STATE)
    claim(connector)
    with SessionLocal() as s:
        job = s.query(models.Job).filter_by(kind=KIND).one()
        job.claimed_at = job.alive_at = jobs.now().replace(year=2020)
        s.commit()
    view = mom.get(STATE).json()
    assert view["state"] == "failed" and view["told"] is True and len(told) == 1


def test_button_mark_during_alert_is_kept(mom, connector, monkeypatch):
    """알림을 보내는 몇 초 사이에 어머니가 눌러도 두 표시가 다 남는다."""
    seen("pdd", "login")
    job_id = add_job(KIND, "running")

    def slow(*a, **k):
        assert mom.post(STATE).status_code == 200
        return 1

    monkeypatch.setattr(notify, "notify_admins", slow)
    send(connector, job_id, "sms")
    assert json.loads(all_jobs(KIND)[0].payload) == {"by_user": True, "told": True}


def test_used_up_refresh_in_pick_is_not_a_laptop_guide_for_mom(mom, connector):
    job_id = add_job("pdd_pick", "running")
    connector.post(f"/api/agent/jobs/{job_id}/waiting", json={"message": "핀둬둬 확인을 기다려요"}, headers=AGENT)
    send(connector, job_id, expired=True, by_hand=True)
    view = mom.get(STATE).json()
    assert view["state"] == "manual" and view["by_hand"] is False and view["told"] is True


def test_old_result_is_not_shown_after_things_changed(mom, connector, told):
    seen("pdd", "login")
    told.clear()  # 풀렸다는 알림은 여기서 보지 않는다
    mom.post(STATE)
    finish(connector, claim(connector), state="timeout", seen="puzzle")
    seen("pdd", "ok")  # 아들이 노트북에서 로그인했다
    view = mom.get(STATE).json()
    assert (view["state"], view["can_start"], view["told"]) == ("idle", False, False)


def test_old_ok_is_not_shown_when_blocked_again(mom, connector):
    seen("pdd", "login")
    mom.post(STATE)
    finish(connector, claim(connector), "done", state="ok", seen="qr")
    assert mom.get(STATE).json()["state"] == "ok"
    seen("pdd", "login")
    view = mom.get(STATE).json()
    assert (view["state"], view["can_start"]) == ("idle", True)


# ---------------------------------------------------------------- 처음 화면


def asap_check(state: str, relogin: bool = True, status: str = "done", waiting: bool = False) -> None:
    add_job(login_check.ASAP_KIND, status, {"state": state, "waiting": waiting} if state else {},
            {"auto_login": True} if relogin else {}, minutes_ago=0)
    with SessionLocal() as s:
        job = s.query(models.Job).order_by(models.Job.id.desc()).first()
        job.claimed_at = jobs.now()
        s.commit()


@pytest.mark.parametrize("checks,auto,said", [
    ([], True, False),
    ([("login", True, "done", True)], True, False),                                      # 한 번 해 봤고 더 해 볼 것이 남음
    ([("login", True, "done", True), ("", True, "running")], True, False),               # 두 번째를 하는 중
    ([("login", True, "done", True), ("login", True)], True, True),                      # 다 써서 멈춤
    ([("login", True, "done", True), ("login", True), ("login", False)], True, True),    # 그 뒤의 확인
    ([("security", True)], True, True),                                                  # 보안 확인이면 더 하지 않는다
    ([("login", True, "done", True), ("login", True)], False, False),                    # 저절로 로그인을 끔
    ([("login", False)], True, False),                                                   # 아직 한 번도 안 해 봄
])
def test_home_says_told_only_after_giving_up(mom, monkeypatch, checks, auto, said):
    monkeypatch.setattr(login_check, "auto_login_on", lambda: auto)
    for check in checks:
        asap_check(*check)
    assert mom.get("/api/home").json()["asap_told"] is said


def test_image_text_is_nowhere_in_answers(mom, connector):
    seen("pdd", "login")
    mom.post(STATE)
    send(connector, claim(connector), image=QR1)
    for path in (STATE, "/api/home", "/api/jobs"):
        assert "FAKE" not in mom.get(path).text and b64(QR1)[:16] not in mom.get(path).text
