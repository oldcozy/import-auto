"""처음 화면의 '지금 못 쓰는 사이트'(/api/home blocked_sites, 이슈 #74)."""

import pytest

from app import models
from app.agent import jobs, login_check
from app.config import get_settings
from app.db import SessionLocal
from tests.conftest import login, make_user
from tests.test_agent_hold import seen
from tests.test_pdd_pick import set_profile


@pytest.fixture
def home(logged_in):
    set_profile("mom")
    return lambda: logged_in.get("/api/home").json()["blocked_sites"]


@pytest.mark.parametrize("pdd, asap, blocked", [
    ("login", "ok", ["pdd"]),
    ("ok", "login", ["asap"]),
    ("login", "login", ["pdd", "asap"]),
    ("security", "security", ["pdd", "asap"]),
    ("ok", "ok", []),
    (None, None, []),
])
def test_blocked_sites(home, pdd, asap, blocked):
    seen("pdd", pdd)
    seen("asap", asap)
    assert home() == blocked


def test_never_checked_is_not_blocked_and_nothing_is_queued(home):
    assert home() == []
    with SessionLocal() as s:
        assert s.query(models.Job).count() == 0


def test_ok_again_clears(home):
    seen("pdd", "login")
    seen("asap", "security")
    assert home() == ["pdd", "asap"]
    seen("pdd", "ok")
    seen("asap", "ok")
    assert home() == []


def test_empty_when_regular_check_is_off(home, monkeypatch):
    seen("pdd", "login")
    seen("asap", "login")
    monkeypatch.setattr(get_settings(), "login_check_minutes", 0)
    assert home() == []


def test_qr_login_clears_pdd_only(home):
    seen("pdd", "login")
    seen("asap", "login")
    with SessionLocal() as s:
        mom = s.query(models.User).filter_by(username="mom").one()
        job = jobs.enqueue(s, mom, login_check.QR_KIND, {})
        job.status, job.claimed_at = "running", jobs.now()
        jobs.finish(s, job, "done", {"state": "ok"})
        s.commit()
    assert home() == ["asap"]


def test_only_accounts_on_that_profile(client, home):
    make_user("son", is_admin=True)
    set_profile("son", "p-son")
    seen("pdd", "login")
    assert home() == ["pdd"]
    assert login(client, "son").get("/api/home").json()["blocked_sites"] == []
