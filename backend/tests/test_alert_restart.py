"""배포로 서버가 다시 켜져도 알림이 되풀이되지 않고, 알림을 보내는 동안 화면이 멈추지 않는다(이슈 #38)."""

import json
import threading
import time

import pytest

from app import main, models, notify, told
from app.agent import jobs
from app.agent import routes as agent_routes
from app.asap import routes as asap_routes
from tests.conftest import make_user


@pytest.fixture
def state(tmp_path, monkeypatch):
    path = tmp_path / "alerts.json"
    notify._sent_for_tests.clear()
    agent_routes._last_seen.clear()
    told.reset_for_tests(path)
    monkeypatch.setattr(agent_routes, "_started_at", time.time() - 3600)
    yield path
    told.reset_for_tests()
    agent_routes._last_seen.clear()


def restart(path, monkeypatch, up_seconds=3600):
    """메모리를 잃고 파일만 남는다."""
    notify._sent_for_tests.clear()
    agent_routes._last_seen.clear()
    told.reset_for_tests(path)
    monkeypatch.setattr(agent_routes, "_started_at", time.time() - up_seconds)


def waiting_job(db):
    mom = make_user("mom")
    make_user("son", is_admin=True)
    jobs.enqueue(db, db.get(models.User, mom.id), "k", {})
    db.commit()


def test_offline_not_repeated_after_restart(db, state, monkeypatch):
    waiting_job(db)
    assert agent_routes.check_offline(db) is True
    restart(state, monkeypatch, up_seconds=60)
    assert agent_routes.check_offline(db) is False  # 켜진 직후: 기록을 지우지 않는다
    monkeypatch.setattr(agent_routes, "_started_at", time.time() - 3600)
    assert agent_routes.check_offline(db) is False
    assert notify._sent_for_tests == []
    agent_routes._last_seen["agent"] = time.time()  # 돌아왔다가
    assert agent_routes.check_offline(db) is False
    restart(state, monkeypatch)
    assert agent_routes.check_offline(db) is True  # 다시 꺼지면 알린다


def test_no_offline_alert_right_after_start(db, state, monkeypatch):
    waiting_job(db)
    restart(state, monkeypatch, up_seconds=60)
    assert agent_routes.check_offline(db) is False
    assert notify._sent_for_tests == []
    monkeypatch.setattr(agent_routes, "_started_at", time.time() - agent_routes.OFFLINE_ALERT_MINUTES * 60 - 1)
    assert agent_routes.check_offline(db) is True
    assert [n["title"] for n in notify._sent_for_tests] == ["PC 연결기가 꺼져 있어요"]


def test_admin_tell_not_repeated_after_restart(db, state, monkeypatch):
    make_user("son", is_admin=True)
    asap_routes._tell_admins_once(db, "profile:1", "제목", "내용")
    assert len(notify._sent_for_tests) == 1
    restart(state, monkeypatch)
    asap_routes._tell_admins_once(db, "profile:1", "제목", "내용")
    assert notify._sent_for_tests == []
    state.write_text(json.dumps({"profile:1": time.time() - asap_routes.TELL_ADMIN_HOURS * 3600 - 1}))
    restart(state, monkeypatch)
    asap_routes._tell_admins_once(db, "profile:1", "제목", "내용")
    assert len(notify._sent_for_tests) == 1


@pytest.mark.parametrize("content", ["{broken", "[1]", '{"offline": "x", "profile:1": NaN}', None])
def test_bad_or_unwritable_file_still_alerts(db, state, monkeypatch, content):
    waiting_job(db)
    if content is None:
        state.mkdir()  # 읽기도 쓰기도 안 된다
    else:
        state.write_text(content)
    assert agent_routes.check_offline(db) is True
    assert agent_routes.check_offline(db) is False  # 메모리로는 한 번만
    asap_routes._tell_admins_once(db, "profile:1", "제목", "내용")
    assert len(notify._sent_for_tests) == 2


def test_health_answers_while_push_is_slow(state, monkeypatch):
    from fastapi.testclient import TestClient

    started, release, finished = threading.Event(), threading.Event(), threading.Event()

    def slow_check(_session):
        if started.is_set():
            return
        started.set()
        release.wait(5)
        finished.set()

    monkeypatch.setattr(main, "check_offline", slow_check)  # 느린 푸시 서버
    monkeypatch.setattr(main, "WATCH_SECONDS", 0.01)
    with TestClient(main.app) as client:
        assert started.wait(5)
        begin = time.monotonic()
        assert client.get("/api/health").json() == {"ok": True}
        assert time.monotonic() - begin < 2
        assert not finished.is_set()
        threading.Timer(0.2, release.set).start()
    assert finished.is_set()  # 끌 때 도는 중인 확인을 마친다
