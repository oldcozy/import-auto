"""정기 로그인 확인(app/agent/login_check.py): 줄 세우기 조건, 상태가 바뀔 때만 알림, 상태 주소 다섯째 숫자, 관리자 API."""

import time
from datetime import timedelta

import pytest

from app import models, notify, schedule
from app.agent import jobs, login_check
from app.agent import routes as agent_routes
from app.config import get_settings
from app.db import SessionLocal
from tests.conftest import login, make_user
from tests.test_pdd_pick import AGENT, set_profile


@pytest.fixture
def admins(monkeypatch):
    out = []
    monkeypatch.setattr(notify, "notify_admins", lambda session, title, body="", url="/": out.append(title) or 1)
    return out


@pytest.fixture
def online():
    agent_routes._last_seen["agent"] = __import__("time").time()
    yield
    agent_routes._last_seen.clear()


def check_jobs():
    with SessionLocal() as s:
        return [(j.owner_id, j.kind) for j in s.query(models.Job).filter(models.Job.kind.in_(login_check.KINDS))]


def finish_all(client, state_by_kind: dict, status="done"):
    while True:
        job = client.post("/api/agent/jobs/claim", json={"kinds": list(login_check.KINDS)}, headers=AGENT).json()["job"]
        if job is None:
            return
        state = state_by_kind[job["kind"]]
        result = {"stage": "login_check", "state": state} if status == "done" else {"stage": state}
        client.post(f"/api/agent/jobs/{job['id']}/result", json={"status": status, "result": result}, headers=AGENT)


def test_times_split_the_day():
    assert login_check.times(30)[:3] == ["00:00", "00:30", "01:00"] and len(login_check.times(30)) == 48
    assert login_check.times(0) == []
    assert schedule._tasks[login_check.SCHEDULE_NAME][1] is login_check._scheduled


def test_one_check_per_profile_only_when_online_and_idle(user, online):
    make_user("son", is_admin=True)
    make_user("other")
    set_profile("mom", "p1")
    set_profile("son", "p1")  # 같은 프로필 → 한 번만
    with SessionLocal() as s:
        mom = s.query(models.User).filter_by(username="mom").one()
        login_check.enqueue_all(s)
        login_check.enqueue_all(s)  # 진행 중이면 다시 만들지 않음
        s.commit()
        assert sorted(check_jobs()) == sorted([(mom.id, k) for k in login_check.KINDS])
    with SessionLocal() as s:
        s.query(models.Job).delete()
        jobs.enqueue(s, s.get(models.User, mom.id), "pdd_import", {})  # 다른 작업이 진행 중이면 건너뜀
        login_check.enqueue_all(s)
        s.commit()
    assert check_jobs() == []


def test_not_queued_when_agent_offline(user):
    set_profile("mom")
    agent_routes._last_seen.clear()
    with SessionLocal() as s:
        assert login_check.enqueue_all(s) == []
        assert login_check.enqueue_all(s, force=True)  # 관리자가 누르면 넣는다


def test_alert_only_when_state_turns_bad_and_status_counts(client, user, admins, online):
    set_profile("mom")
    with SessionLocal() as s:
        login_check.enqueue_all(s)
        s.commit()
    finish_all(client, {"pdd_login_check": "ok", "asap_login_check": "ok"})
    assert admins == [] and client.get("/api/agent/status.txt").text.split()[4] == "0"

    for _ in range(2):  # 두 번 풀려 있어도 알림은 한 번
        with SessionLocal() as s:
            login_check.enqueue_all(s)
            s.commit()
        finish_all(client, {"pdd_login_check": "login", "asap_login_check": "ok"})
    assert admins == ["핀둬둬 로그인이 풀렸어요"]
    assert client.get("/api/agent/status.txt").text.split()[4] == "1"

    # 멈춤(failed, stage=security)도 같은 뜻. 풀린 상태를 모르는 실패는 상태를 바꾸지 않는다
    with SessionLocal() as s:
        login_check.enqueue_all(s)
        s.commit()
    finish_all(client, {"pdd_login_check": "login_check_error", "asap_login_check": "security"}, status="failed")
    assert admins[-1] == "에이셉에 보안 확인이 나왔어요"
    assert client.get("/api/agent/status.txt").text.split()[4] == "2"


def test_hidden_from_job_list_and_old_rows_pruned(client, user, online):
    set_profile("mom")
    with SessionLocal() as s:
        login_check.enqueue_all(s)
        s.commit()
    login(client, "mom")
    assert client.get("/api/jobs").json()["jobs"] == []
    finish_all(client, {"pdd_login_check": "ok", "asap_login_check": "ok"})
    with SessionLocal() as s:
        for j in s.query(models.Job):
            j.created_at = jobs.now().replace(year=2020)
        s.commit()
        login_check.enqueue_all(s)
        s.commit()
        assert s.query(models.Job).filter(models.Job.status == "done").count() == 0


def test_admin_api(client, user, admins):
    make_user("son", is_admin=True)
    set_profile("mom")
    login(client, "mom")
    assert client.post("/api/login-check").status_code == 403
    login(client, "son")
    assert len(client.post("/api/login-check").json()["queued"]) == 2
    body = client.get("/api/login-check").json()
    assert body["states"] == {"mom": {"pdd": None, "asap": None}} and body["minutes"] == 30


# ---------------------------------------------------------------- 에이셉 저절로 다시 로그인(ASAP_AUTO_LOGIN, 이슈 #9)

ASAP = "asap_login_check"


@pytest.fixture
def auto(monkeypatch, user, online):
    """설정을 켜고, 관리자 알림을 (제목, 글)로 모은다."""
    told = []
    monkeypatch.setattr(get_settings(), "asap_auto_login", True)
    monkeypatch.setattr(notify, "notify_admins", lambda session, title, body="", url="/": told.append((title, body)) or 1)
    set_profile("mom")
    return told


def pass_time(**delta):
    """확인 작업들이 그만큼 전에 있었던 것으로 바꾼다."""
    with SessionLocal() as s:
        for j in s.query(models.Job):
            j.created_at -= timedelta(**delta)
            if j.finished_at:
                j.finished_at -= timedelta(**delta)
        s.commit()


def check(client, state, relogin=None, minutes=30, sure=True, not_started=False) -> bool:
    """정기 확인 한 번. 저절로 로그인하게 맡겼는지 돌려준다. state=None이면 결과를 모르는 것(시간 초과 등).
    sure=False: ok지만 신청 내역 목록은 안 보임. not_started: 맡겼는데 상태도 못 읽어 시작하지 못함."""
    pass_time(minutes=minutes)
    with SessionLocal() as s:
        login_check.enqueue_all(s)
        s.commit()
    sent = None
    while job := client.post("/api/agent/jobs/claim", json={"kinds": list(login_check.KINDS)}, headers=AGENT).json()["job"]:
        body = {"status": "done", "result": {"stage": "login_check", "state": "ok"}}
        if job["kind"] == ASAP:
            sent = job["payload"].get("auto_login", False)
            body["result"] = {"stage": "login_check", "state": state}
            if relogin and sent:
                body["result"]["relogin"] = relogin
            if state is None:
                body = {"status": "failed", "result": {"stage": "login_check_error"}}
            if state == "ok":
                body["result"]["list_shown"] = sure
            if not_started and sent:
                body["result"]["not_started"] = True
        else:
            assert job["payload"] == {}  # 핀둬둬에는 넣지 않는다
        client.post(f"/api/agent/jobs/{job['id']}/result", json=body, headers=AGENT)
    return sent


def test_auto_login_off_by_default(client, user, admins, online):
    set_profile("mom")
    assert get_settings().asap_auto_login is False
    assert check(client, "ok") is False
    assert check(client, "login") is False
    assert admins == ["에이셉 로그인이 풀렸어요"]  # 바로 알린다


def test_auto_login_success_is_silent(client, auto):
    assert check(client, "ok") is True
    for _ in range(4):  # 풀릴 때마다 저절로 되면 계속 맡기고, 알리지 않는다
        assert check(client, "ok", "ok") is True
    assert auto == [] and client.get("/api/agent/status.txt").text.split()[4] == "0"


def test_auto_login_stops_after_two_and_tells_once(client, auto):
    check(client, "ok")
    assert check(client, "login", "failed") is True
    assert auto == []  # 한 번 더 해 볼 것이 남아 기다린다
    assert client.get("/api/agent/status.txt").text.split()[4] == "1"
    assert check(client, "login", "failed") is True
    assert len(auto) == 1
    title, body = auto[0]
    assert title == "에이셉 로그인이 풀렸어요" and "눌렀는데도" in body and "다시 로그인해 주세요" in body
    for _ in range(3):
        assert check(client, "login") is False
    assert len(auto) == 1
    # 사람이 로그인해 ok가 보이면 다시 맡긴다
    assert check(client, "ok") is False
    assert check(client, "login", "not_filled") is True
    assert check(client, "ok", "ok") is True
    assert len(auto) == 1


@pytest.mark.parametrize("relogin, words", [
    ("no_credential", "등록된 에이셉 로그인 정보가 없어"),
    ("fill_error", "칸을 채우지 못해"),
    ("not_filled", "칸이 채워지지 않아"),
    ("no_button", "단추가 알던 것과 달라"),
])
def test_auto_login_alert_says_why(client, auto, relogin, words):
    check(client, "login", relogin)
    check(client, "login", relogin)
    assert len(auto) == 1 and words in auto[0][1]


def test_auto_login_security_stops_at_once(client, auto):
    check(client, "ok")
    assert check(client, "login", "failed") is True
    assert check(client, "security", "security") is True  # 앞의 풀림을 아직 알리지 않았으니 지금 알린다
    assert [t for t, _ in auto] == ["에이셉에 보안 확인이 나왔어요"]
    assert check(client, "login") is False
    check(client, "ok")
    assert check(client, "security", "security") is True
    assert check(client, "login") is False  # 한 번뿐이어도 보안 확인이면 더 누르지 않는다
    assert len(auto) == 2


def test_auto_login_unknown_results_count(client, auto):
    """시작한 뒤 결과를 모르면 센다. 시작도 못 한 것(노트북을 켠 직후 Aside가 안 뜸)은 몇 번이어도 세지 않는다."""
    check(client, "ok")
    for _ in range(5):
        assert check(client, None, minutes=1, not_started=True) is True
    assert check(client, None) is True
    assert check(client, None, not_started=True) is True
    assert check(client, None) is True
    assert auto == []
    assert check(client, "login") is False
    assert len(auto) == 1 and "해 봤지만" in auto[0][1]


@pytest.mark.parametrize("not_started", [False, True])
def test_unsure_ok_does_not_reset_count_or_alert(client, auto, not_started):
    """두 번을 쓴 뒤 점검·오류 화면이 ok로 와도 다시 누르지 않고, 또 알리지도 않는다."""
    check(client, "login", "failed")
    check(client, "login", "failed")
    assert len(auto) == 1
    for _ in range(2):
        assert check(client, "ok", sure=False) is False
        assert check(client, "login") is False
    assert client.get("/api/agent/status.txt").text.split()[4] == "1"
    assert len(auto) == 1
    check(client, "ok")
    assert check(client, "ok", sure=False, not_started=not_started) is True
    assert check(client, "login", "failed") is True
    assert check(client, "login", "failed") is not_started  # 누른 뒤의 확실하지 않은 ok는 한 번으로 센다


def test_unsure_ok_is_ok_when_setting_is_off(client, user, admins, online):
    set_profile("mom")
    check(client, "login")
    check(client, "ok", sure=False)
    assert client.get("/api/agent/status.txt").text.split()[4] == "0"
    check(client, "login")
    assert admins == ["에이셉 로그인이 풀렸어요"] * 2


def test_alert_is_not_put_off_forever_when_nothing_can_start(client, auto):
    check(client, "ok")
    check(client, "login", "failed")
    for _ in range(login_check.UNREAD_LIMIT - 1):
        assert check(client, None, not_started=True) is True
    assert auto == []
    for _ in range(3):
        assert check(client, None, not_started=True) is True
    assert len(auto) == 1 and "눌렀는데도" in auto[0][1]


def test_auto_login_tells_once_even_if_state_stays_unknown(client, auto):
    check(client, "ok")
    check(client, "login", "failed")
    assert check(client, None) is True
    assert auto == []  # 눌러서 됐을 수도 있어 다음 확인까지 기다린다
    for _ in range(3):
        assert check(client, None) is False
    assert len(auto) == 1


def test_auto_login_stale_job_counts(client, auto):
    """연결기가 가져간 뒤 소식이 끊겨도 한 번으로 센다. 가져가지 않은 작업은 세지 않는다."""
    with SessionLocal() as s:
        mom = s.query(models.User).filter_by(username="mom").one()
        for _ in range(2):
            job = jobs.enqueue(s, mom, ASAP, {"auto_login": True})
            jobs.cancel(s, job)
        assert login_check._payload(s, mom, ASAP) == {"auto_login": True}
        for _ in range(2):
            job = jobs.enqueue(s, mom, ASAP, {"auto_login": True})
            jobs.claim(s, [ASAP])
            job.claimed_at = jobs.now() - timedelta(minutes=jobs.STALE_MINUTES + 1)
            s.flush()
            jobs.mark_stale(s)
            job.finished_at -= timedelta(hours=1)
        assert login_check._payload(s, mom, ASAP) == {}


def test_auto_login_count_survives_pruning_and_restart(client, auto):
    check(client, "login", "failed")
    check(client, "login", "failed")
    agent_routes._last_seen.clear()  # 서버를 다시 켬(세는 것은 DB 기록뿐)
    agent_routes._last_seen["agent"] = time.time()
    for _ in range(3):
        assert check(client, "login", minutes=5 * 24 * 60) is False
    assert len(auto) == 1
    check(client, "ok")
    pass_time(days=5)
    with SessionLocal() as s:
        login_check.enqueue_all(s)
        s.commit()
        assert s.query(models.Job).filter(models.Job.status == "done").count() == 0  # 풀린 뒤에는 옛 기록을 지운다


def test_auto_login_not_used_twice_in_a_row(client, auto):
    """노트북을 켠 직후 확인이 잇달아 와도 두 번을 한꺼번에 쓰지 않는다."""
    assert check(client, "login", "not_filled") is True
    assert check(client, "login", minutes=1) is False
    assert auto == []  # 아직 한 번 남았다
    assert check(client, "login", "not_filled") is True
    assert len(auto) == 1


def test_admin_check_starts_count_and_alert_over(client, auto):
    """비밀번호를 다시 등록하고 관리자가 확인을 누르면 두 번을 새로 해 보고, 또 안 되면 새로 한 번 알린다."""
    make_user("son", is_admin=True)
    login(client, "son")
    for _ in range(3):
        check(client, "login", "failed")
    assert len(auto) == 1 and check(client, "login") is False

    def press(state, relogin):
        client.post("/api/login-check")
        return check(client, state, relogin, minutes=0)

    assert press("login", "failed") is True
    assert len(auto) == 1  # 한 번 남았다
    assert check(client, "login", "failed") is True
    assert len(auto) == 2
    assert check(client, "login") is False
    # 새로 시작한 첫 시도의 결과를 몰라도 두 번으로 센다
    assert press(None, None) is True
    assert check(client, "login", "failed") is True
    assert check(client, "login") is False
    assert len(auto) == 3


def test_admin_check_does_not_change_running_attempt(client, auto):
    make_user("son", is_admin=True)
    login(client, "son")
    with SessionLocal() as s:
        mom = s.query(models.User).filter_by(username="mom").one()
        job = jobs.enqueue(s, mom, ASAP, {})
        s.commit()
        client.post("/api/login-check")
        s.refresh(job)
        assert jobs.loads(job.payload) == {"reset": True, "auto_login": True}  # 아직 기다리는 작업이면 맡긴다
        job.payload = "{}"
        job.status = "running"
        s.commit()
        client.post("/api/login-check")
        s.refresh(job)
        assert jobs.loads(job.payload) == {"reset": True}


def test_admin_check_when_setting_is_off_is_unchanged(client, user, admins):
    make_user("son", is_admin=True)
    set_profile("mom")
    login(client, "son")
    client.post("/api/login-check")
    with SessionLocal() as s:
        assert {j.payload for j in s.query(models.Job)} == {"{}"}


def test_auto_login_turned_off_midway_tells(client, auto, monkeypatch):
    check(client, "login", "failed")
    monkeypatch.setattr(get_settings(), "asap_auto_login", False)
    assert check(client, "login") is False
    assert check(client, "login") is False
    assert len(auto) == 1


# ---------------------------------------------------------------- 연결기 쪽(scripts/*_jobs.py run_login_check)

from tests.test_asap_jobs import agent, asap_jobs  # noqa: E402
from tests.test_pdd_jobs import pdd_jobs  # noqa: E402


class _Ctx:
    def __init__(self, reply):
        self.reply = reply
        self.codes = []

    def aside_repl(self, code, timeout_s=120):
        self.codes.append(code)
        text = "✔︎ Opened a new tab\n" + __import__("json").dumps(self.reply)
        return agent.AsideRun(0, __import__("json").dumps({"run": {"content": [{"type": "text", "text": text}], "error": None}}), "")


@pytest.mark.parametrize("module", ["pdd", "asap"])
@pytest.mark.parametrize("state", ["ok", "login", "security"])
def test_connector_reads_state_without_clicking(module, state):
    jobs_module = pdd_jobs if module == "pdd" else asap_jobs
    reply = {"stage": "login_check", "state": state, "host": "mobile.pinduoduo.com"}
    ctx = _Ctx(reply)
    outcome = jobs_module.HANDLERS[f"{module}_login_check"]({"id": 1, "payload": {}}, ctx)
    assert outcome.status == "done" and outcome.result["state"] == state
    assert "need_admin" not in outcome.result  # 알림은 서버가 바뀔 때만
    assert ".click(" not in ctx.codes[0] and "// step: login_check" in ctx.codes[0]


@pytest.mark.parametrize("module", ["pdd", "asap"])
def test_connector_unknown_answer_fails(module):
    jobs_module = pdd_jobs if module == "pdd" else asap_jobs
    outcome = jobs_module.HANDLERS[f"{module}_login_check"]({"id": 1, "payload": {}}, _Ctx({"stage": "other"}))
    assert outcome.status == "failed" and outcome.result["stage"] == "login_check_error"
