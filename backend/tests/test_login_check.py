"""정기 로그인 확인(app/agent/login_check.py): 줄 세우기 조건, 상태가 바뀔 때만 알림, 상태 주소 다섯째 숫자, 관리자 API."""

import pytest

from app import models, notify, schedule
from app.agent import jobs, login_check
from app.agent import routes as agent_routes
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
