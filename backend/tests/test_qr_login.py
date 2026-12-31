"""핀둬둬 로그인 QR 보기(app/agent/qr_login.py, scripts/pdd_jobs.py pdd_qr_login).

가짜 로그인 화면(Screen)을 두고 연결기 작업 → 서버 API → 관리자 화면 API를 이어서 돌린다. 실제 Aside·핀둬둬·QR은 쓰지 않는다.
그림은 앞 바이트만 PNG/JPEG인 가짜 글이다.
"""

import base64
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import models, notify
from app.agent import jobs, login_check, qr_login
from app.agent import routes as agent_routes
from app.db import SessionLocal, engine
from app.main import app
from tests.conftest import login, make_user
from tests.test_pdd_jobs import agent, pdd_jobs
from tests.test_pdd_pick import AGENT, goods, set_profile

PNG = b"\x89PNG\r\n\x1a\n"
QR1, QR2, QR3 = (PNG + f"FAKE-QR-{n}".encode() * 5 for n in "123")


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def aside_out(out: dict) -> "agent.AsideRun":
    """aside repl --json 출력 모양. 연결기 코드처럼 상태 줄과 그림 줄을 따로 낸다."""
    state = {k: v for k, v in out.items() if k != "image"}
    lines = [state, {"stage": "qr_image", "size": len(out["image"]), "image": out["image"]}, state] if out.get("image") else [state]
    text = "✔︎ Opened\n" + "\n".join(json.dumps(line) for line in lines)
    return agent.AsideRun(0, json.dumps({"run": {"content": [{"type": "text", "text": text}], "error": None}}), "")


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    qr_login.clear()
    monkeypatch.setattr(pdd_jobs, "time", SimpleNamespace(sleep=lambda s: None, monotonic=time.monotonic))
    yield
    qr_login.clear()
    agent_routes._last_seen.clear()


def fake_clock(monkeypatch, step: float = 0) -> list[float]:
    """연결기 작업의 가짜 시계. 쉬면 그만큼(step을 주면 step초) 흐른다."""
    clock = [0.0]
    monkeypatch.setattr(pdd_jobs, "_clock", lambda: clock[0])
    monkeypatch.setattr(pdd_jobs, "time", SimpleNamespace(sleep=lambda s: clock.__setitem__(0, clock[0] + (step or s))))
    monkeypatch.setattr(pdd_jobs, "CHECK_POLL_S", 20)  # test_pdd_jobs.py가 0으로 바꿔 둔다
    return clock


@pytest.fixture
def told(monkeypatch):
    out = []
    monkeypatch.setattr(notify, "notify_admins", lambda session, title, body="", url="/": out.append((title, body, url)) or 1)
    return out


@pytest.fixture
def admin(client, user):
    make_user("son", is_admin=True)
    set_profile("mom")
    return login(client, "son")


def add_job(kind: str, status: str = "queued", result: dict | None = None, payload: dict | None = None, minutes_ago: int = 1,
            username: str = "mom") -> int:
    from datetime import timedelta

    with SessionLocal() as s:
        owner = s.query(models.User).filter_by(username=username).one()
        job = models.Job(owner_id=owner.id, kind=kind, status=status, result=json.dumps(result or {}),
                         payload=json.dumps(payload or {}))
        if status not in jobs.ACTIVE:
            job.finished_at = jobs.now() - timedelta(minutes=minutes_ago)
        if status == "running":
            job.claimed_at = jobs.now()
        s.add(job)
        s.commit()
        return job.id


def all_jobs(kind: str) -> list[models.Job]:
    with SessionLocal() as s:
        return s.query(models.Job).filter_by(kind=kind).order_by(models.Job.id).all()


def send(client, job_id: int, state: str = "qr", image: bytes | None = None, **extra):
    body = {"state": state, "left": 200, **({"image": b64(image)} if image else {}), **extra}
    return client.post(f"/api/agent/pdd-login/{job_id}", json=body, headers=AGENT)


# ---------------------------------------------------------------- 가짜 화면으로 처음부터 끝까지


class ServerApi:
    """연결기의 Api 대신 시험 서버로 바로 보낸다."""

    def __init__(self, client):
        self.client = client

    def json(self, method, path, body=None):
        r = self.client.request(method, path, json=body, headers=AGENT)
        if r.status_code >= 400:
            raise urllib.error.HTTPError(path, r.status_code, "거절", {}, None)
        return r.json()


class Screen:
    """가짜 핀둬둬 로그인 화면. views를 볼 때마다 하나씩 넘기고, 마지막 것은 그대로 둔다. 'in'이면 로그인된 것이다.
    on_look(화면): 연결기가 본 뒤 서버가 받은 것을 확인할 자리."""

    def __init__(self, monkeypatch, views, existing=False, checked="ok", pressed=True):
        self.views, self.existing, self.checked, self.pressed = list(views), existing, checked, pressed
        self.steps, self.codes = [], []
        self.signed_in = threading.Event()
        screen = self
        monkeypatch.setattr(agent.Context, "aside_repl", lambda ctx, code, timeout_s=120: screen.repl(code))
        monkeypatch.setattr(agent.Context, "aside_exec", lambda *a, **k: pytest.fail("AI를 거치면 안 된다"))

    def look(self) -> dict:
        view = self.views.pop(0) if len(self.views) > 1 else self.views[0]
        if view == "in":
            self.signed_in.set()
            return {"state": "clear"}
        if view == "no_tab":
            return {"state": "no_tab"}
        seen = {"kind": "qr", "image": b64(view)} if isinstance(view, bytes) else (
            {"kind": "qr", "expired": True} if view == "expired" else {"kind": view})
        return {"state": "blocked", "target": "T1", "expired": False, **seen}

    def repl(self, code: str):
        step = re.search(r"// step: (\w+)", code).group(1)
        self.steps.append(step)
        self.codes.append(code)
        if step == "qr_hold":
            state = "clear" if self.signed_in.wait(5) else "timeout"
            out = {"stage": step, "state": state, "refreshes": 1}
        elif step == "qr_look":
            first = self.steps.count("qr_look") == 1
            out = {"stage": step, "tabs": ["OLD"], **({"state": "no_tab"} if first and not self.existing else self.look())}
        elif step == "qr_refresh":
            out = {"stage": step, "did": "pressed" if self.pressed else "no_button"}
        elif step == "login_check":
            checked = self.checked.pop(0) if isinstance(self.checked, list) else self.checked
            if checked == "timeout":
                raise subprocess.TimeoutExpired(["aside"], 90)
            out = {"stage": step, "state": checked, "host": "mobile.pinduoduo.com"}
        return aside_out(out)


def serve(client) -> None:
    assert agent.serve_once(ServerApi(client), {"pdd_qr_login": pdd_jobs.HANDLERS["pdd_qr_login"]}, "aside")


@pytest.fixture
def server():
    """연결기가 쓰는 접속(관리자 쿠키 없음)."""
    with TestClient(app) as c:
        yield c


def test_from_qr_to_login_and_stopped_import_runs_again(admin, server, told, monkeypatch, capsys, caplog):
    """QR 보임 → 바뀜 → 로그인됨 → 멈춘 가져오기 다시. QR은 DB·기록·알림 어디에도 없다."""
    caplog.set_level("DEBUG")
    stopped = add_job("pdd_import", "failed", {"stage": "login"}, {"mode": "update", "after": "261230-1", "page": 2})
    assert admin.post("/api/pdd-login").json()["state"] == "loading"
    assert admin.post("/api/pdd-login").json()["queued"] is True and len(all_jobs("pdd_qr_login")) == 1  # 두 번 눌러도 하나

    screen = Screen(monkeypatch, [QR1, QR1, QR2, "in"])
    shown = []
    real = Screen.look

    def look(self):  # 다음 화면으로 넘어가기 전에 관리자 화면에 보이는 것을 적는다
        r = admin.get("/api/pdd-login/image")
        shown.append((admin.get("/api/pdd-login").json()["state"], r.content if r.status_code == 200 else None))
        return real(self)

    monkeypatch.setattr(Screen, "look", look)
    serve(server)

    assert shown[:4] == [("loading", None), ("qr", QR1), ("qr", QR1), ("qr", QR2)]
    assert screen.steps[0] == "qr_look" and "qr_hold" in screen.steps and screen.steps[-1] == "login_check"
    hold = screen.codes[screen.steps.index("qr_hold")]
    assert f"{pdd_jobs.PDD_HOME}/personal.html" in hold
    view = admin.get("/api/pdd-login").json()
    assert view["state"] == "ok" and view["resumed"] == "가져오기"
    assert admin.get("/api/pdd-login/image").status_code == 404 and qr_login._slot is None
    again = all_jobs("pdd_import")[-1]
    assert again.id != stopped and again.status == "queued"
    assert json.loads(again.payload)["after"] == "261230-1"  # 이어 읽던 자리부터
    assert json.loads(all_jobs("pdd_qr_login")[0].result) == {
        "stage": "qr_login", "state": "ok", "seen": "qr", "refreshes": 1, "resumed": "pdd_import"}

    with engine.connect() as conn:
        dump = "\n".join(conn.connection.driver_connection.iterdump())
    printed = capsys.readouterr()
    for text in (dump, printed.out, printed.err, caplog.text, repr(told)):
        for qr in (QR1, QR2):
            assert b64(qr) not in text and "FAKE-QR" not in text and b64(qr)[:16] not in text


def test_existing_tab_is_used_and_expired_qr_is_refreshed(admin, server, monkeypatch):
    admin.post("/api/pdd-login")
    screen = Screen(monkeypatch, [QR1, "expired", QR2, "in", "in"], existing=True)
    serve(server)
    assert "qr_hold" not in screen.steps and screen.steps.count("qr_refresh") == 1
    result = json.loads(all_jobs("pdd_qr_login")[0].result)
    assert result["state"] == "ok" and result["refreshes"] == 1


def test_refresh_is_pressed_at_most_three_times(admin, server, monkeypatch):
    fake_clock(monkeypatch)
    admin.post("/api/pdd-login")
    screen = Screen(monkeypatch, ["expired"], existing=True)
    serve(server)
    assert screen.steps.count("qr_refresh") == pdd_jobs.QR_REFRESH_MAX == 3
    assert admin.get("/api/pdd-login").json()["state"] == "expired"


def test_expired_tab_without_button_opens_new_page(admin, server, monkeypatch):
    admin.post("/api/pdd-login")
    screen = Screen(monkeypatch, ["expired", QR1, "in"], existing=True, pressed=False)
    serve(server)
    assert screen.steps.count("qr_refresh") == 1 and "qr_hold" in screen.steps
    assert all_jobs("pdd_qr_login")[0].status == "done"


@pytest.mark.parametrize("kind", ["sms", "puzzle", "password", "unknown"])
def test_no_qr_presses_nothing_and_says_do_it_yourself(admin, server, told, monkeypatch, kind):
    """QR이 없으면 종류만 남기고 5분 뒤 끝난다. 문자·퍼즐이면 한 번 알린다."""
    clock = fake_clock(monkeypatch)
    add_job("pdd_import", "failed", {"stage": "login"})
    admin.post("/api/pdd-login")
    screen = Screen(monkeypatch, [kind], existing=True)
    serve(server)
    assert set(screen.steps) == {"qr_look"}  # 새로 열지도 누르지도 않았다
    assert pdd_jobs.QR_LOGIN_S <= clock[0] <= pdd_jobs.QR_LOGIN_S + pdd_jobs.QR_POLL_S
    job = all_jobs("pdd_qr_login")[0]
    assert job.status == "failed" and json.loads(job.result)["seen"] == kind and "노트북 화면에서" in job.message
    view = admin.get("/api/pdd-login").json()
    assert view["state"] == "manual" and view["seen"] == kind
    alerts = [t for t in told if t[2] == "/pdd-login"]
    assert len(alerts) == (1 if kind in ("sms", "puzzle") else 0)
    assert all("노트북 화면에서 직접 해 주세요" in body for _, body, _ in alerts)
    assert len(all_jobs("pdd_import")) == 1  # 로그인되지 않았으면 다시 하지 않는다


@pytest.mark.parametrize("checked,state,looks", [
    (["login"], "not_confirmed", 1), (["timeout", "timeout"], "not_confirmed", 2), (["timeout", "ok"], "ok", 2)])
def test_login_is_confirmed_before_resuming(admin, server, monkeypatch, checked, state, looks):
    """정말 로그인됐을 때만 멈춘 일을 다시 한다. 확인이 시간 초과면 한 번만 더 해 본다."""
    add_job("pdd_import", "failed", {"stage": "login"})
    admin.post("/api/pdd-login")
    screen = Screen(monkeypatch, [QR1, "in"], checked=checked)
    serve(server)
    job = all_jobs("pdd_qr_login")[0]
    assert job.status == ("done" if state == "ok" else "failed") and json.loads(job.result)["state"] == state
    assert screen.steps.count("login_check") == looks
    assert len(all_jobs("pdd_import")) == (2 if state == "ok" else 1)


def test_screen_seen_for_a_moment_is_not_alerted(admin, server, told, monkeypatch):
    """QR이 그려지기 전에 잠깐 보인 문자·퍼즐 화면은 알리지 않는다."""
    admin.post("/api/pdd-login")
    Screen(monkeypatch, ["sms", "sms", QR1, "puzzle", "puzzle", QR1, "in"], existing=True)
    serve(server)
    assert told == [] and json.loads(all_jobs("pdd_qr_login")[0].result)["seen"] == "qr"


@pytest.mark.parametrize("trouble", ["timeout", "garbage", "repl_error", "refused"])
def test_qr_does_not_leak_into_errors(admin, server, monkeypatch, capsys, trouble):
    """aside 출력에 QR이 섞인 채 오류가 나도 결과·메시지·기록에 남지 않는다."""
    fake_clock(monkeypatch, step=30)
    secret = b64(QR1)

    def repl(ctx, code, timeout_s=120):
        if trouble == "timeout":
            raise subprocess.TimeoutExpired(["aside"], 60, output=secret)
        if trouble == "garbage":
            return agent.AsideRun(1, "망가진 출력 " + secret, secret)
        if trouble == "repl_error":
            return agent.AsideRun(0, json.dumps({"run": {"content": [], "error": "Error " + secret}}), "")
        out = {"stage": "qr_look", "state": "blocked", "target": "T", "tabs": ["T"], "kind": "qr", "image": secret}
        return aside_out(out)

    monkeypatch.setattr(agent.Context, "aside_repl", repl)
    if trouble == "refused":
        monkeypatch.setattr(qr_login, "IMAGE_MAX", 10)
    admin.post("/api/pdd-login")
    serve(server)
    job = all_jobs("pdd_qr_login")[0]
    printed = capsys.readouterr()
    assert job.status == "failed"
    for text in (job.result, job.message, printed.out, printed.err):
        assert secret[:16] not in text


# ---------------------------------------------------------------- 고르기가 QR을 기다리는 동안


def test_pick_waiting_shows_qr_on_same_page(admin, server, told, monkeypatch):
    """고르기가 QR 확인을 기다리면 같은 화면에 QR이 보이고, [QR 보기]는 새 작업을 만들지 않는다. 확인되면 이어서 고른다."""
    job_id = add_job("pdd_pick", payload={"prompt": "x", "max_count": 3})
    answers = [{"stage": "security", "check": "qr", "check_text": "扫码验证"}, {"stage": "picked", "candidates": []}]
    monkeypatch.setattr(agent.Context, "aside_exec", lambda *a, **k: agent.AsideRun(
        0, json.dumps({"outcome": "completed", "answer": json.dumps(answers.pop(0))}), ""))
    views = [{"state": "blocked", "kind": "qr", "image": b64(QR1), "target": "T"},
             {"state": "blocked", "kind": "qr", "expired": True, "target": "T"},
             {"state": "blocked", "kind": "qr", "image": b64(QR2), "target": "T"}, {"state": "clear"}]
    steps, shown = [], []

    def repl(ctx, code, timeout_s=120):
        step = re.search(r"// step: (\w+)", code).group(1)
        steps.append(step)
        if step == "qr_refresh":
            out = {"stage": step, "did": "pressed"}
        else:
            view = admin.post("/api/pdd-login").json()  # 관리자가 그사이 [QR 보기]를 눌러도
            r = admin.get("/api/pdd-login/image")
            shown.append((view["state"], view["for_pick"], r.content if r.status_code == 200 else None))
            out = {"stage": "check", **views.pop(0)}
        return aside_out(out)

    monkeypatch.setattr(agent.Context, "aside_repl", repl)
    agent.serve_once(ServerApi(server), {"pdd_pick": pdd_jobs.HANDLERS["pdd_pick"]}, "aside")
    assert shown == [("loading", True, None), ("qr", True, QR1), ("expired", True, None), ("qr", True, QR2)]
    assert steps == ["check", "check", "qr_refresh", "check", "check"]
    assert all_jobs("pdd_qr_login") == []
    with SessionLocal() as s:
        assert s.get(models.Job, job_id).status == "done"
    waiting = [t for t in told if "QR" in t[1]]
    assert len(waiting) == 1 and waiting[0][2] == "/pdd-login" and "10분 기다려요" in waiting[0][1]
    assert admin.get("/api/pdd-login/image").status_code == 404 and qr_login._slot is None


# ---------------------------------------------------------------- 볼 수 있는 사람, 올릴 수 있는 작업


def test_only_admin_can_see(client, user):
    make_user("son", is_admin=True)
    set_profile("mom")
    job_id = add_job("pdd_qr_login", "running")
    with TestClient(app) as connector:
        assert send(connector, job_id, image=QR1).json() == {"ok": True, "resend": False}
    calls = [("GET", "/api/pdd-login"), ("POST", "/api/pdd-login"), ("GET", "/api/pdd-login/image")]
    for method, path in calls:
        assert client.request(method, path).status_code == 401
        assert client.request(method, path, headers=AGENT).status_code == 401  # 연결기 토큰으로도 못 본다
    login(client, "mom")
    for method, path in calls:
        assert client.request(method, path).status_code == 403
    login(client, "son")
    for method, path in calls:
        r = client.request(method, path)
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert r.content == QR1 and r.headers["content-type"] == "image/png"
    assert "FAKE" not in client.get("/api/pdd-login").text and b64(QR1) not in client.get("/api/pdd-login").text


def test_upload_needs_token_and_running_job_of_right_kind(admin):
    running = add_job("pdd_qr_login", "running")
    body = {"state": "qr", "image": b64(QR1)}
    assert admin.post(f"/api/agent/pdd-login/{running}", json=body).status_code == 401  # 관리자 쿠키로는 못 올린다
    assert admin.post(f"/api/agent/pdd-login/{running}", json=body, headers={"Authorization": "Bearer x"}).status_code == 401
    assert send(admin, 999999, image=QR1).status_code == 404
    for kind, status in [("pdd_import", "running"), ("asap_upload", "running"), ("pdd_qr_login", "queued"),
                         ("pdd_qr_login", "done"), ("pdd_pick", "failed"), ("pdd_qr_login", "cancelled")]:
        assert send(admin, add_job(kind, status), image=QR1).status_code == 409, (kind, status)
    assert qr_login._slot is None


@pytest.mark.parametrize("image,code", [
    (b"GIF89a....", 400), (b"<svg onload=x>", 400), (PNG + b"x" * qr_login.IMAGE_MAX, 413), (b"\xff\xd8\xff\xe0jpeg", 200)])
def test_image_size_and_format(admin, image, code):
    job_id = add_job("pdd_qr_login", "running")
    r = send(admin, job_id, image=image)
    assert r.status_code == code and b64(image)[:12] not in r.text
    assert admin.get("/api/pdd-login/image").status_code == (200 if code == 200 else 404)
    assert send(admin, job_id, state="모름").status_code == 400
    assert admin.post(f"/api/agent/pdd-login/{job_id}", json={"state": "qr", "image": "%%%"}, headers=AGENT).status_code == 400


# ---------------------------------------------------------------- 지우기


@pytest.mark.parametrize("after", [
    {"state": "checking"}, {"state": "ok"}, {"state": "closed"}, {"state": "sms"}, {"state": "qr", "expired": True}])
def test_image_is_wiped_when_no_longer_shown(admin, told, after):
    job_id = add_job("pdd_qr_login", "running")
    send(admin, job_id, image=QR1)
    assert admin.get("/api/pdd-login/image").content == QR1
    send(admin, job_id, **after)
    assert admin.get("/api/pdd-login/image").status_code == 404
    assert qr_login._slot is None or qr_login._slot.image == b""


def test_image_is_wiped_when_job_ends_or_time_passes(admin, monkeypatch):
    job_id = add_job("pdd_qr_login", "running")
    send(admin, job_id, image=QR1)
    slot = qr_login._slot
    qr_login.clear()
    assert slot.image == b""  # 타이머가 자리를 붙들고 있어도 그림은 바로 비운다
    send(admin, job_id, image=QR1)
    slot = qr_login._slot
    send(admin, add_job("pdd_pick", "running"), state="loading")
    assert slot.image == b""  # 다른 작업이 자리를 차지할 때도
    send(admin, job_id, image=QR1)
    slot = qr_login._slot
    assert "FAKE" not in repr(slot)
    now = qr_login._now()
    monkeypatch.setattr(qr_login, "_now", lambda: now + qr_login.IMAGE_SECONDS + 1)
    assert qr_login.IMAGE_SECONDS <= 180
    assert admin.get("/api/pdd-login").json()["state"] == "expired" and slot.image == b""
    assert send(admin, job_id).json()["resend"] is False  # 같은 QR이면 저절로 되살리지 않는다
    assert admin.post("/api/pdd-login").json()["state"] == "loading"  # 사람이 누르면 다시 받는다
    assert send(admin, job_id).json()["resend"] is True
    send(admin, job_id, image=QR1)
    assert admin.get("/api/pdd-login/image").content == QR1
    # 결과가 오지 않고 다른 길로 끝나도(예: 20분 신호 끊김) 볼 수 없다
    with SessionLocal() as s:
        s.get(models.Job, job_id).status = "needs_check"
        s.commit()
    assert admin.get("/api/pdd-login/image").status_code == 404 and qr_login._slot is None


def test_image_is_wiped_by_timer_even_if_nobody_looks(admin, monkeypatch):
    monkeypatch.setattr(qr_login, "IMAGE_SECONDS", 0.05)
    send(admin, add_job("pdd_qr_login", "running"), image=QR1)
    slot = qr_login._slot
    done = threading.Event()
    for _ in range(100):
        if not slot.image:
            break
        done.wait(0.02)
    assert slot.image == b""


def test_same_qr_is_sent_again_after_other_screen(admin):
    """문자 인증 화면이 끼었다가 같은 QR로 돌아오거나 서버를 다시 켜면 그림을 다시 받는다(2026-12-31 가짜 화면 시험에서 나온 결함)."""
    job_id = add_job("pdd_qr_login", "running")

    class Ctx:
        api = ServerApi(admin)

    relay = pdd_jobs.QrRelay(Ctx(), {"id": job_id}, pdd_jobs._clock() + 100)
    seen = {"kind": "qr", "image": b64(QR1)}
    for between in (lambda: relay.show({"kind": "sms"}), qr_login.clear):
        relay.show(seen)
        assert admin.get("/api/pdd-login/image").content == QR1
        between()
        assert admin.get("/api/pdd-login/image").status_code == 404
    relay.show(seen)
    assert admin.get("/api/pdd-login/image").content == QR1


# ---------------------------------------------------------------- 멈춘 일 다시 하기


def finish_login(client) -> str:
    """로그인된 pdd_qr_login 결과를 보내고, 다시 한 일의 종류를 돌려준다."""
    job_id = add_job("pdd_qr_login", "running")
    r = client.post(f"/api/agent/jobs/{job_id}/result", headers=AGENT,
                    json={"status": "done", "result": {"stage": "qr_login", "state": "ok", "seen": "qr", "image": b64(QR1)}})
    assert r.json()["accepted"]
    with SessionLocal() as s:
        text = s.get(models.Job, job_id).result
    assert b64(QR1) not in text  # 정해진 값만 남긴다
    return json.loads(text).get("resumed", "")


def test_only_last_stopped_job_is_resumed(admin):
    add_job("pdd_wish_check", "failed", {"stage": "login"}, minutes_ago=30)
    add_job("pdd_import", "failed", {"stage": "security"}, minutes_ago=10)
    assert finish_login(admin) == "pdd_import"
    assert [j.status for j in all_jobs("pdd_import")] == ["failed", "queued"] and len(all_jobs("pdd_wish_check")) == 1


@pytest.mark.parametrize("kind,result,minutes", [
    ("pdd_import", {"stage": "login"}, 61),              # 한 시간이 넘음
    ("pdd_import", {"stage": "aside_error"}, 1),         # 로그인 때문이 아님
    ("pdd_cart_import", {"stage": "login"}, 1),          # 다시 하지 않는 종류
    ("pdd_fill", {"stage": "login"}, 1),
    ("asap_upload", {"stage": "login"}, 1)])
def test_not_resumed(admin, kind, result, minutes):
    add_job(kind, "failed", result, minutes_ago=minutes)
    assert finish_login(admin) == "" and len(all_jobs(kind)) == 1


@pytest.mark.parametrize("later", ["done", "queued", "running"])
def test_not_resumed_when_same_work_done_or_running(admin, later):
    add_job("pdd_import", "failed", {"stage": "login"}, minutes_ago=10)
    add_job("pdd_import", later)
    assert finish_login(admin) == "" and len(all_jobs("pdd_import")) == 2


def test_other_profile_is_not_resumed(admin):
    make_user("other")
    set_profile("other", "p-other")
    add_job("pdd_import", "failed", {"stage": "login"}, username="other")
    assert finish_login(admin) == ""


def test_pick_resumes_into_same_list_with_rest(client, user, told):
    """고르기는 이미 고른 것을 빼고 모자란 수만 이어 고르며, 결과는 같은 목록에 들어간다."""
    make_user("son", is_admin=True)
    set_profile("mom")
    login(client, "mom")
    client.post("/api/picks", json={"prompt": "흰 티셔츠", "max_count": 5})
    job = client.post("/api/agent/jobs/claim", json={"kinds": ["pdd_pick"]}, headers=AGENT).json()["job"]
    client.post(f"/api/agent/jobs/{job['id']}/result", headers=AGENT, json={
        "status": "failed", "result": {"stage": "security", "need_admin": True, "candidates": [goods(1), goods(2)]}})
    assert finish_login(client) == "pdd_pick"
    again = client.post("/api/agent/jobs/claim", json={"kinds": ["pdd_pick"]}, headers=AGENT).json()["job"]
    assert again["payload"]["max_count"] == 3 and again["payload"]["exclude_goods_ids"] == ["1001", "1002"]
    client.post(f"/api/agent/jobs/{again['id']}/result", headers=AGENT,
                json={"status": "done", "result": {"stage": "picked", "candidates": [goods(2), goods(3)]}})
    names = [c["goods_id"] for c in client.get("/api/picks/current").json()["pick"]["candidates"]]
    assert sorted(names) == ["1001", "1002", "1003"]


# ---------------------------------------------------------------- 알림과 그 밖


def test_login_alert_opens_qr_page_without_qr_or_address(admin, told):
    for state in ("login", "security"):
        with SessionLocal() as s:
            s.query(models.Job).delete()
            s.commit()
        job_id = add_job("pdd_login_check", "running")
        admin.post(f"/api/agent/jobs/{job_id}/result", headers=AGENT,
                   json={"status": "done", "result": {"stage": "login_check", "state": state}})
    assert [t[2] for t in told] == ["/pdd-login", "/pdd-login"]
    assert not any("http" in t[1] or "pinduoduo" in t[1] for t in told)


def test_target_is_account_that_needs_login(admin):
    make_user("other")
    set_profile("other", "p-other")
    add_job("pdd_login_check", "done", {"state": "ok"})
    add_job("pdd_login_check", "done", {"state": "login"}, username="other")
    admin.post("/api/pdd-login")
    with SessionLocal() as s:
        assert s.get(models.User, all_jobs("pdd_qr_login")[0].owner_id).username == "other"


def test_no_profile_is_refused_and_status_txt_unchanged(client):
    make_user("son", is_admin=True)
    login(client, "son")
    assert client.post("/api/pdd-login").status_code == 400
    assert re.fullmatch(r"\d+( \d+){4}\n", client.get("/api/agent/status.txt").text)
    assert login_check.KINDS == ("pdd_login_check", "asap_login_check")


def test_browser_code_uses_only_safe_selectors():
    """실제 Aside에서 오류가 나는 선택자를 쓰지 않는다(.claude/agent-rules.md). 화면 판단 값은 QR_PAGE 한곳에 있다."""
    page = pdd_jobs.QR_PAGE
    for sel in [*page["qr_selectors"], *page["puzzle_selectors"]]:
        assert not re.search(r":visible|text=|:has-text|,", sel), sel
    for code in (pdd_jobs._LOOK_JS, pdd_jobs._CHECK_JS, pdd_jobs._QR_LOOK_JS):
        assert ".click(" not in code and "page.context(" not in code


def test_stopped_pdd_job_alert_opens_qr_page(admin, told):
    """핀둬둬 작업이 로그인·보안 확인으로 끝나면 알림이 QR 화면을 연다. 그 밖의 알림 주소는 그대로다."""
    cases = [("pdd_import", "login", "/pdd-login"), ("pdd_wish_check", "security", "/pdd-login"),
             ("pdd_import", "app_only", "/"), ("pdd_fill", "login", "/"), ("asap_upload", "login", "/")]
    for kind, stage, _ in cases:
        admin.post(f"/api/agent/jobs/{add_job(kind, 'running')}/result", headers=AGENT,
                   json={"status": "failed", "message": "멈췄어요", "result": {"stage": stage, "need_admin": True}})
    assert [t[2] for t in told if t[0] == "확인이 필요한 작업이 있어요"] == [url for _, _, url in cases]


# ================================================================ 화면 판단 코드 자체(Node로 그대로 돌린다)
#
# scripts/pdd_jobs.py의 브라우저 코드를 고치지 않고 돌린다. 화면만 가짜다. 무엇을 QR·만료·문자로 보는지, 무엇을 누르는지,
# 한 작업에 몇 번 누르는지, 그림이 잘려도 기다리는지 본다.

FAKE_BROWSER_JS = r"""
// scripts/pdd_jobs.py의 브라우저 코드를 그대로 돌리는 가짜 Aside(시험용, Node만 있으면 된다). 아래 Browser가 부른다.
// 입력(stdin): {code, tabs: [{targetId, url, text, els: [{tag, cls, type, text, size, hidden, inside}]}], opened}
//   els는 화면 요소, inside는 감싼 요소의 class. opened는 openTab이 여는 화면. 누르면 tab.after 화면으로 바뀐다(없으면 그대로).
// 출력: stdout에는 코드가 console.log로 찍은 것, stderr에는 누른 글 목록(JSON).
const input = JSON.parse(require("fs").readFileSync(0, "utf8"));
const clicks = [];
let tab = null;

// 가짜 시계: 가장 이른 것부터 바로 깨운다
let now = 0;
const timers = [];
const pump = () => {
  timers.sort((a, b) => a.at - b.at);
  const next = timers.shift();
  if (next) { now = Math.max(now, next.at); next.wake(); }
  if (timers.length) setImmediate(pump);
};
const setTimeout = (wake, ms) => { if (!timers.length) setImmediate(pump); timers.push({ at: now + ms, wake }); };
const Date = { now: () => now };

const element = (e) => ({
  ...e,
  tagName: e.tag.toUpperCase(),
  src: e.src || "",
  getBoundingClientRect: () => ({ x: 10, y: 10, width: e.size ?? 200, height: e.size ?? 200 }),
  scrollIntoView() {},
  toDataURL: () => { throw new Error("tainted"); },
});
// 이 저장소가 쓰는 선택자만 안다: 태그, [속성*="값" i], [속성="값"], 띄어쓴 안쪽
const fits = (e, part) => {
  const [, tag, attr, op, value] = part.match(/^(\w*)(?:\[(\w+)(\*?=)"([^"]*)"(?: i)?\])?$/);
  if (tag && tag !== e.tag) return false;
  if (!attr) return true;
  const has = String((attr === "class" ? e.cls : e[attr]) || "").toLowerCase();
  return op === "=" ? has === value : has.includes(value.toLowerCase());
};
const document = {
  get body() { return { innerText: tab.text }; },
  querySelectorAll: (selector) => tab.els.map(element).filter((e) => selector.split(", ").some((one) => {
    const parts = one.replace(/" i\]/g, '"_i]').split(" ").map((p) => p.replace('"_i]', '" i]'));
    const last = parts.pop();
    return fits(e, last) && (!parts.length || (e.inside && fits({ tag: "div", cls: e.inside }, parts[0])));
  })),
};
const getComputedStyle = (e) => ({ visibility: e.hidden ? "hidden" : "visible", opacity: "1" });

const page = {
  url: () => tab.url,
  evaluate: async (fn, arg) => eval(`(${fn})`)(arg),
  locator: () => ({ innerText: async () => tab.text }),
  waitForLoadState: async () => {},
  screenshot: async () => Buffer.concat([Buffer.from("\x89PNG\r\n\x1a\n", "latin1"), Buffer.from(tab.shot || "")]),
  getByText: (text) => {
    const all = tab.els.filter((e) => e.text === text);
    return {
      count: async () => all.length,
      nth: (i) => ({
        isVisible: async () => !all[i].hidden,
        click: async () => { clicks.push(text); tab = { ...tab, ...(tab.after || {}) }; },
      }),
    };
  },
};
const listBrowserTabs = async () => input.tabs.map(({ targetId, url }) => ({ targetId, url }));
const attachBrowserTab = async (id) => { tab = input.tabs.find((t) => t.targetId === id); if (!tab) throw new Error("no tab"); };
const openTab = async () => { tab = input.opened; };

const names = ["page", "listBrowserTabs", "attachBrowserTab", "openTab", "setTimeout", "Date"];
const AsyncFunction = (async () => {}).constructor;
new AsyncFunction(...names, input.code)(page, listBrowserTabs, attachBrowserTab, openTab, setTimeout, Date)
  .then(() => console.error(JSON.stringify(clicks)), (e) => { console.error(e.stack); process.exit(1); });
"""

NODE = shutil.which("node")
if not NODE and os.environ.get("CI"):
    raise RuntimeError("CI에는 Node가 있어야 해요(이 시험이 조용히 빠지지 않게)")
needs_node = pytest.mark.skipif(not NODE, reason="Node가 없어요")

LOGIN = pdd_jobs.PDD_HOME + "/login.html"
HOME = pdd_jobs.PDD_HOME + "/personal.html"
CHECK = pdd_jobs.PDD_HOME + "/psnl_verification.html"
SHOT = "FAKE-SHOT" * 300


def el(tag="div", **more) -> dict:
    return {"tag": tag, **more}


QR = el("canvas", cls="qrcode-img")


def tab(text: str, *els: dict, url: str = LOGIN, **more) -> dict:
    return {"targetId": "T1", "url": url, "text": text, "els": list(els), "shot": SHOT, **more}


class Browser:
    """aside repl 대신 Node로 코드를 돌린다. scene(step)이 그때의 화면(tab 또는 None)을 준다."""

    def __init__(self, monkeypatch, scene, cut=lambda text: text):
        self.scene, self.cut = scene if callable(scene) else lambda step: scene, cut
        self.steps, self.clicks = [], []
        monkeypatch.setattr(agent.Context, "aside_repl", lambda ctx, code, timeout_s=120: self.run(code))

    def run(self, code: str):
        step = re.search(r"// step: (\w+)", code).group(1)
        self.steps.append(step)
        view = self.scene(step)
        done = subprocess.run([NODE, "-e", FAKE_BROWSER_JS], capture_output=True, encoding="utf-8",
                              input=json.dumps({"code": code, "tabs": [view] if view else [], "opened": view}), timeout=30)
        assert done.returncode == 0, done.stderr
        self.clicks += json.loads(done.stderr)
        text = self.cut("✔︎ Attached\n" + done.stdout)
        return agent.AsideRun(0, json.dumps({"run": {"content": [{"type": "text", "text": text}], "error": None}}), "")


class Api:
    def __init__(self):
        self.sent = []

    def json(self, method, path, body=None):
        self.sent.append(body)
        return {"ok": True, "resend": False}


def context():
    return agent.Context(api=Api(), job={"id": 1}, workdir=Path("."), aside_bin="aside")


def look(monkeypatch, view: dict) -> dict:
    Browser(monkeypatch, view)
    return pdd_jobs.qr_look(context())


# ---------------------------------------------------------------- 무엇으로 보는가


@needs_node
@pytest.mark.parametrize("text,els,kind,expired", [
    ("扫码登录", [QR], "qr", False),
    ("扫码登录", [el("img", inside="login-qrcode")], "qr", False),
    ("请扫描二维码", [el("img")], "qr", False),                                # 이름이 없어도 네모 그림이 하나뿐이면
    ("请扫描二维码", [el("img"), el("img")], "unknown", False),                # 둘이면 모른다
    ("请扫描二维码", [el("canvas", cls="qrcode", hidden=True)], "unknown", False),
    ("请扫描二维码", [el("img", size=24)], "unknown", False),
    ("二维码已失效 点击刷新", [QR], "qr", True),
    ("二维码过期", [QR], "qr", True),
    ("已失效，点击刷新二维码", [QR], "qr", True),
    ("QR code has expired", [QR], "qr", True),
    ("二维码3分钟后失效", [QR], "qr", False),                                   # 안내 글은 만료가 아니다
    ("请在二维码过期前扫码", [QR], "qr", False),
    ("页面已失效", [QR], "qr", False),                                          # QR을 말하지 않는다
    ("验证码已失效 重新获取", [el("input")], "sms", False),
    ("验证码已失效 重新获取", [QR], "qr", False),
    ("二维码已失效 或使用短信验证码 重新获取", [QR], "qr", False),               # 문자 번호 글이 있으면 만료로 보지 않는다
    ("二维码已失效 输入验证码", [], "sms", False),
    ("请输入短信验证码", [], "sms", False),
    ("扫码登录 拖动滑块完成拼图", [QR], "puzzle", False),
    ("扫码登录", [QR, el("div", cls="captcha-box")], "puzzle", False),
    ("手机号登录", [el("input", type="password", size=40)], "password", False),
    ("加载中", [], "unknown", False)])
def test_what_the_screen_is(monkeypatch, text, els, kind, expired):
    out = look(monkeypatch, tab(text, *els))
    assert (out["state"], out["kind"], out["expired"]) == ("blocked", kind, expired)
    image = b64(PNG + SHOT.encode()) if kind == "qr" and not expired else None
    assert out.get("image") == image


# ---------------------------------------------------------------- 무엇을 누르는가


SMS_AGAIN = [el("button", text="重新获取"), el("button", text="刷新")]


@needs_node
@pytest.mark.parametrize("text,els", [
    ("验证码已失效 重新获取", SMS_AGAIN),                       # 문자 번호 만료: 누르면 문자가 또 간다
    ("验证码已失效 重新获取", [QR, *SMS_AGAIN]),
    ("二维码已失效 验证码已失效 重新获取", [QR, *SMS_AGAIN]),
    ("二维码已失效", [el("canvas", cls="qrcode", hidden=True), el("button", text="刷新")]),  # QR이 안 보인다
    ("二维码已失效", [el("button", text="点击刷新")]),
    ("二维码已失效", [QR, el("button", text="重新获取")]),         # 무엇을 다시 받는지 모르는 글
    ("二维码已失效", [QR, el("a", text="刷新"), el("a", text="刷新")]),
    ("二维码已失效", [QR, el("a", text="点击刷新", hidden=True)]),
    ("扫码登录", [QR, el("button", text="刷新")])])              # 만료가 아니다
def test_nothing_is_pressed(monkeypatch, text, els):
    """이미 열린 탭, 새로 연 탭, 고르기 기다리기 어디서도 누르지 않는다."""
    fake_clock(monkeypatch)
    view = tab(text, *els)
    browser = Browser(monkeypatch, view)
    assert pdd_jobs.press_refresh(context(), "T1") in ("fresh", "no_button")
    pdd_jobs.QrTab(context(), 20, 3).wait()
    monkeypatch.setattr(pdd_jobs, "CHECK_WAIT_S", 60)
    pdd_jobs.wait_for_check(context(), "", {"id": 1})
    pdd_jobs.wait_for_check(context(), text[:6], {"id": 1})
    assert browser.clicks == [] and {"qr_refresh", "qr_hold", "check"} <= set(browser.steps)


@needs_node
def test_expired_qr_is_pressed_once_then_new_qr_is_left_alone(monkeypatch):
    fresh = {"text": "扫码登录"}
    browser = Browser(monkeypatch, tab("二维码已失效", QR, el("a", text="点击刷新"), after=fresh))
    assert pdd_jobs.press_refresh(context(), "T1") == "pressed" and browser.clicks == ["点击刷新"]
    browser.clicks.clear()
    assert pdd_jobs.QrTab(context(), 100, 3).wait() == {"state": "timeout", "refreshes": 1}
    assert browser.clicks == ["点击刷新"]


@needs_node
@pytest.mark.parametrize("before", [0, 1, 2])
def test_at_most_three_presses_in_one_job(monkeypatch, before):
    """이미 열린 탭에서 누른 횟수를 빼고 새 탭에 넘긴다. 합쳐서 3번이다."""
    fake_clock(monkeypatch, step=11)
    expired = tab("二维码已失效", QR, el("a", text="点击刷新"))

    def scene(step):
        if step == "qr_hold":
            return expired
        return expired if browser.steps.count("qr_refresh") < before or step == "qr_refresh" else None  # 탭이 닫힌다

    browser = Browser(monkeypatch, scene)
    out = pdd_jobs.run_qr_login({"id": 1}, context())
    assert browser.steps.count("qr_refresh") == before and browser.steps.count("qr_hold") == 1
    assert len(browser.clicks) == 3 and out.result["refreshes"] == 3 and out.result["state"] == "expired"


# ---------------------------------------------------------------- 고르기가 기다리는 동안


CUTS = {
    "온전함": lambda text: text,
    "뒤가 잘림": lambda text: text[:600],
    "앞이 잘림": lambda text: text[-600:],
    "가운데가 잘림": lambda text: text[:600] + "…" + text[-600:],
    "그림 줄이 없음": lambda text: "\n".join(x for x in text.splitlines() if "qr_image" not in x),
}


@needs_node
@pytest.mark.parametrize("cut", CUTS)
def test_cut_image_does_not_end_waiting(monkeypatch, cut):
    """QR 그림 때문에 출력이 잘려도 10분을 다 기다린다(45초쯤에 '읽기 실패'로 끝나지 않는다)."""
    clock = fake_clock(monkeypatch)
    ctx = context()
    Browser(monkeypatch, tab("安全验证 扫码", QR, url=CHECK), cut=CUTS[cut])
    out = pdd_jobs.wait_for_check(ctx, "", {"id": 1})
    assert out["state"] == "blocked" and out["path"] == "/psnl_verification.html"
    assert clock[0] >= pdd_jobs.CHECK_WAIT_S
    images = [b["image"] for b in ctx.api.sent if b.get("image")]
    assert images == ([b64(PNG + SHOT.encode())] if cut == "온전함" else [])  # 깨진 그림은 보내지 않는다


@needs_node
@pytest.mark.parametrize("cut", [c for c in CUTS if c != "온전함"])
def test_cut_image_keeps_what_was_seen(monkeypatch, cut):
    """[QR 보기]도 그림이 잘리면 그림만 빠지고, 화면에 QR이 있다는 것은 안다."""
    Browser(monkeypatch, page_view := tab("扫码登录", QR), cut=CUTS[cut])
    out = pdd_jobs.qr_look(context())
    assert (out["state"], out["kind"], out["target"]) == ("blocked", "qr", page_view["targetId"]) and "image" not in out


@needs_node
@pytest.mark.parametrize("lost", ["", "timeout"])
def test_waiting_goes_on_when_image_loses_whole_output(monkeypatch, lost):
    """그림이 너무 커서 출력이 통째로 사라져도, 다음에는 상태만 읽어 10분을 다 기다린다."""
    clock = fake_clock(monkeypatch)
    ctx = context()
    reads = []

    def cut(text):
        reads.append("qr_image" in text)
        if reads[-1] and lost:
            raise subprocess.TimeoutExpired(["aside"], 60)
        return "" if reads[-1] else text

    Browser(monkeypatch, tab("安全验证 扫码", QR, url=CHECK), cut=cut)
    pdd_jobs.wait_for_check(ctx, "", {"id": 1})
    assert clock[0] >= pdd_jobs.CHECK_WAIT_S
    assert reads[:6] == [True, False, True, False, True, False]  # 실패한 바로 다음만 그림 없이
    assert "unknown" in [b["state"] for b in ctx.api.sent]       # 그림을 끝내 못 보내면 노트북에서 보라고 알린다


@needs_node
def test_image_is_sent_again_after_one_lost_read(monkeypatch):
    fake_clock(monkeypatch)
    monkeypatch.setattr(pdd_jobs, "CHECK_WAIT_S", 90)
    ctx = context()
    reads = []
    Browser(monkeypatch, tab("安全验证 扫码", QR, url=CHECK),
            cut=lambda text: reads.append("qr_image" in text) or ("" if len(reads) == 1 else text))
    pdd_jobs.wait_for_check(ctx, "", {"id": 1})
    assert reads[:4] == [True, False, True, True]
    assert [b["state"] for b in ctx.api.sent][:2] == ["loading", "qr"] and "image" in ctx.api.sent[1]


@needs_node
def test_three_lost_reads_still_end_waiting(monkeypatch):
    """그림 없이 읽어도 안 되면 전처럼 세 번 만에 그만둔다."""
    fake_clock(monkeypatch)
    browser = Browser(monkeypatch, tab("安全验证 扫码", QR, url=CHECK), cut=lambda text: "")
    assert pdd_jobs.wait_for_check(context(), "", {"id": 1})["state"] == "error"
    assert browser.steps.count("check") == pdd_jobs.CHECK_MISSES


@needs_node
def test_used_up_refresh_reaches_admin_screen(admin, monkeypatch):
    """새로 고침을 다 쓴 상태가 연결기 → 서버 → 관리자 화면 API까지 간다. 사람이 새로 고치면 새 QR이 보이고 풀린다."""
    fake_clock(monkeypatch)
    monkeypatch.setattr(pdd_jobs, "CHECK_WAIT_S", 150)
    job_id = add_job("pdd_pick", "running")
    ctx = context()
    ctx.api = ServerApi(admin)
    shown = []

    def scene(step):
        if step == "check":
            view = admin.get("/api/pdd-login").json()
            shown.append((view["state"], view["by_hand"]))
        if len(shown) > 6:
            return tab("安全验证 扫码", QR, url=CHECK)
        return tab("安全验证 二维码已失效", QR, el("a", text="点击刷新"), url=CHECK)

    browser = Browser(monkeypatch, scene)
    pdd_jobs.wait_for_check(ctx, "", {"id": job_id})
    assert len(browser.clicks) == 3
    assert shown[:5] == [("loading", False), ("expired", False), ("expired", False), ("expired", False), ("expired", True)]
    assert shown[7] == ("qr", False)


def test_cut_json_still_gives_state():
    line = json.dumps({"stage": "check", "state": "blocked", "path": "/x"})
    whole = json.dumps({"run": {"content": [{"type": "text", "text": f'ok\n{line}\n{{"stage": "qr_image", "image": "AAAA'}]}})
    out = pdd_jobs.screen_output(agent.AsideRun(0, whole[: whole.index("AAAA") + 2], ""), "check")
    assert out == {"stage": "check", "state": "blocked", "path": "/x"}
    assert pdd_jobs.screen_output(agent.AsideRun(1, "모르는 출력", ""), "check") == {}


@needs_node
def test_waiting_ends_when_check_is_gone(monkeypatch):
    fake_clock(monkeypatch)
    views = [tab("安全验证 扫码", QR, url=CHECK), tab("个人中心", url=HOME)]
    Browser(monkeypatch, lambda step: views.pop(0))
    assert pdd_jobs.wait_for_check(context(), "", {"id": 1})["state"] == "clear"


@needs_node
def test_waiting_tells_person_when_presses_are_used_up(monkeypatch):
    """새로 고침 3번을 다 쓰거나 단추가 없으면 '노트북에서 직접'을 화면에 알린다."""
    fake_clock(monkeypatch)
    ctx = context()
    browser = Browser(monkeypatch, tab("安全验证 二维码已失效", QR, el("a", text="点击刷新"), url=CHECK))
    pdd_jobs.wait_for_check(ctx, "", {"id": 1})
    assert len(browser.clicks) == 3
    assert [b["by_hand"] for b in ctx.api.sent if b["expired"]][:5] == [False, False, False, True, True]

    ctx = context()
    Browser(monkeypatch, tab("安全验证 二维码已失效", QR, url=CHECK))
    pdd_jobs.wait_for_check(ctx, "", {"id": 1})
    assert [b["by_hand"] for b in ctx.api.sent if b["expired"]][:2] == [False, True]


# ---------------------------------------------------------------- 풀린 뒤 또 막혀 다시 기다릴 때


def blocked_picks(monkeypatch, times: int) -> None:
    """고르기가 새 후보 하나씩 고르고 times번 막힌 뒤 끝난다."""
    answers = [{"stage": "security", "check": "qr", "candidates": [goods(n)]} for n in range(1, times + 1)]
    answers.append({"stage": "picked", "candidates": []})
    monkeypatch.setattr(agent.Context, "aside_exec", lambda *a, **k: agent.AsideRun(
        0, json.dumps({"outcome": "completed", "answer": json.dumps(answers.pop(0))}), ""))


@needs_node
def test_refresh_is_pressed_three_times_in_whole_pick(monkeypatch):
    """새로 고침은 기다릴 때마다가 아니라 고르기 한 번에 3번이다. 다 쓴 뒤의 기다림에서는 바로 '노트북에서 직접'을 알린다."""
    fake_clock(monkeypatch)
    blocked_picks(monkeypatch, 3)
    ctx = context()
    per_wait, done = [2, 2, 2], []  # 기다릴 때마다 만료된 QR을 두 번씩 본다

    def scene(step):
        if step == "check":
            if per_wait[len(done)] == 0:
                done.append(len(browser.clicks))
                return tab("个人中心", url=HOME)
            per_wait[len(done)] -= 1
        return tab("安全验证 二维码已失效", QR, el("a", text="点击刷新"), url=CHECK)

    browser = Browser(monkeypatch, scene)
    out = pdd_jobs.run_pick({"id": 1, "payload": {"prompt": "x", "max_count": 9}}, ctx)
    assert out.status == "done" and out.result["waits"] == 3
    assert done == [2, 3, 3] and len(browser.clicks) == 3
    assert [b["by_hand"] for b in ctx.api.sent if b.get("expired")] == [False, False, False, True, True, True]


@needs_node
@pytest.mark.parametrize("ok_lost", [False, True])
def test_second_wait_starts_without_old_qr_and_survives_lost_image(admin, monkeypatch, ok_lost):
    """두 번째 기다림: 앞의 QR은 화면에 없고(풀렸다는 소식이 끊겼어도), 그림 때문에 출력이 사라지면 다음은 그림 없이 읽는다."""
    fake_clock(monkeypatch)
    blocked_picks(monkeypatch, 2)
    job_id = add_job("pdd_pick", "running")
    ctx = context()
    server = ServerApi(admin)

    def send_on(method, path, body=None):
        if ok_lost and (body or {}).get("state") == "ok":
            raise urllib.error.URLError("끊김")
        return server.json(method, path, body)

    ctx.api = SimpleNamespace(json=send_on)
    seen, reads = [], []

    def scene(step):
        r = admin.get("/api/pdd-login/image")
        seen.append((admin.get("/api/pdd-login").json()["state"], r.status_code))
        return tab("个人中心", url=HOME) if len(seen) in (3, 7) else tab("安全验证 扫码", QR, url=CHECK)

    def cut(text):
        reads.append("qr_image" in text)
        return "" if len(reads) == 4 else text  # 두 번째 기다림의 첫 읽기가 통째로 사라진다

    Browser(monkeypatch, scene, cut=cut)
    out = pdd_jobs.run_pick({"id": job_id, "payload": {"prompt": "x", "max_count": 9}}, ctx)
    assert out.status == "done" and out.result["waits"] == 2
    assert seen[:3] == [("loading", 404), ("qr", 200), ("qr", 200)]
    assert seen[3] == ("loading", 404)                 # 새 기다림은 빈 화면에서 시작한다
    assert reads == [True, True, False, True, False, True, False]
    assert seen[6] == ("qr", 200)                      # 그다음 읽기에서 새 QR이 다시 보인다


@needs_node
def test_every_wait_alerts_and_is_counted_in_result(admin, server, told, monkeypatch):
    """연결기 → 서버: 두 번 막혀 두 번 기다리면 관리자에게 두 번 알리고, 성공해도 횟수와 시간이 작업 결과에 남는다."""
    fake_clock(monkeypatch)
    blocked_picks(monkeypatch, 2)
    job_id = add_job("pdd_pick", payload={"prompt": "x", "max_count": 9})
    with SessionLocal() as s:
        owner = s.get(models.Job, job_id).owner_id
        s.add(models.PickRequest(owner_id=owner, job_id=job_id, prompt="x", max_count=9))
        s.commit()
    looks = []
    Browser(monkeypatch, lambda step: looks.append(step) or (
        tab("安全验证 扫码", QR, url=CHECK) if len(looks) % 2 else tab("个人中心", url=HOME)))
    assert agent.serve_once(ServerApi(server), {"pdd_pick": pdd_jobs.HANDLERS["pdd_pick"]}, "aside")
    alerts = [t for t in told if t[0] == "확인이 필요한 작업이 있어요"]
    assert len(alerts) == 2 and all("QR" in body and url == "/pdd-login" for _, body, url in alerts)
    with SessionLocal() as s:
        result = jobs.loads(s.get(models.Job, job_id).result)
    assert result == {"stage": "picked", "kept": 2, "dropped": 0, "wait": "clear", "waits": 2, "wait_min": 0.8}
