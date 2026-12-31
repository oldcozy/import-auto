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


CLOCK: list = []  # 지금 쓰는 가짜 시계(fake_clock)


def said(**line) -> tuple[str, str]:
    """이어지는 세션(aside mcp)의 repl이 돌려주는 것."""
    return "ok", "✔︎ Opened\n" + json.dumps(line)


class Session:
    """agent.AsideMcp 대신 쓰는 이어지는 세션. 부르는 것은 answer(step, code)가 답한다. 몇 개를 열고 닫았는지 센다."""

    opened = closed = 0

    def __init__(self, answer):
        self.answer = answer
        Session.opened += 1

    def repl(self, code: str, timeout_s: float, title: str = ""):
        assert timeout_s < 120 and code.startswith("await (async () => {")  # 120초를 넘기지 않고, 이름이 남지 않게 감싼다
        return self.answer(re.search(r"// step: (\w+)", code).group(1), code)

    def close(self):
        Session.closed += self.answer is not None
        self.answer = None


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    qr_login.clear()
    qr_login._seen.clear()  # 작업 번호가 시험마다 1부터 다시 시작한다
    CLOCK.clear()
    Session.opened = Session.closed = 0
    monkeypatch.setattr(pdd_jobs, "time", SimpleNamespace(sleep=lambda s: None, monotonic=time.monotonic))
    yield
    assert Session.opened == Session.closed  # 연 세션은 어느 때든 닫는다
    qr_login.clear()
    agent_routes._last_seen.clear()


def fake_clock(monkeypatch, step: float = 0) -> list[float]:
    """연결기 작업의 가짜 시계. 쉬면 그만큼(step을 주면 step초) 흐른다."""
    clock = [0.0]
    CLOCK[:] = [clock]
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
    on_look(화면): 연결기가 본 뒤 서버가 받은 것을 확인할 자리.
    existing이면 사람이 연 탭(T1)이고, 아니면 연결기가 연 탭(T1)이다."""

    def __init__(self, monkeypatch, views, existing=False, checked="ok", pressed=True):
        self.views, self.existing, self.checked, self.pressed = list(views), existing, checked, pressed
        self.steps, self.codes = [], []
        self.signed_in = threading.Event()
        screen = self
        monkeypatch.setattr(agent.Context, "aside_mcp", lambda ctx: Session(self.hold))
        monkeypatch.setattr(agent.Context, "aside_repl", lambda ctx, code, timeout_s=120: screen.repl(code))
        monkeypatch.setattr(agent.Context, "aside_exec", lambda *a, **k: pytest.fail("AI를 거치면 안 된다"))

    def look(self) -> dict:
        view = self.views.pop(0) if len(self.views) > 1 else self.views[0]
        if view == "in":
            self.signed_in.set()
            return {"state": "clear", "target_clear": self.existing}
        if view == "no_tab":
            return {"state": "no_tab"}
        seen = {"kind": "qr", "image": b64(view)} if isinstance(view, bytes) else (
            {"kind": "qr", "expired": True} if view == "expired" else {"kind": view})
        return {"state": "blocked", "target": "T1", "tab": "existing" if self.existing else "opened", "expired": False, **seen}

    def hold(self, step: str, code: str):
        self.steps.append(step)
        self.codes.append(code)
        if step == "qr_open":
            return said(stage=step, own="T1")
        done = self.signed_in.wait(0.05)
        return said(stage=step, state="clear" if done else "timeout", refreshes=int(done), was=pdd_jobs.QR_WAS)

    def repl(self, code: str):
        step = re.search(r"// step: (\w+)", code).group(1)
        self.steps.append(step)
        self.codes.append(code)
        if step == "qr_look":
            first = self.steps.count("qr_look") == 1
            out = {"stage": step, "tabs": ["OLD"], **({"state": "no_tab"} if first and not self.existing else self.look())}
        elif step == "qr_refresh":
            out = {"stage": step, "did": "pressed" if self.pressed else "no_button"}
        elif step == "qr_release":
            self.signed_in.set()
            out = {"stage": step}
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
    assert f"{pdd_jobs.PDD_HOME}/personal.html" in screen.codes[screen.steps.index("qr_open")]
    view = admin.get("/api/pdd-login").json()
    assert view["state"] == "ok" and view["resumed"] == "가져오기"
    assert admin.get("/api/pdd-login/image").status_code == 404 and qr_login._slot is None
    again = all_jobs("pdd_import")[-1]
    assert again.id != stopped and again.status == "queued"
    assert json.loads(again.payload)["after"] == "261230-1"  # 이어 읽던 자리부터
    assert json.loads(all_jobs("pdd_qr_login")[0].result) == {
        "stage": "qr_login", "state": "ok", "seen": "qr", "refreshes": 1, "resumed": "pdd_import", "tab": "opened",
        "hold": "ok", "home": pdd_jobs.PDD_HOME}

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


def test_refresh_is_pressed_at_most_seven_times(admin, server, monkeypatch):
    fake_clock(monkeypatch)
    admin.post("/api/pdd-login")
    screen = Screen(monkeypatch, ["expired"], existing=True)
    serve(server)
    assert screen.steps.count("qr_refresh") == pdd_jobs.QR_LOGIN_REFRESH_MAX == 7 and pdd_jobs.QR_REFRESH_MAX == 3
    assert admin.get("/api/pdd-login").json()["state"] == "expired"


def test_expired_tab_without_button_opens_new_page(admin, server, monkeypatch):
    admin.post("/api/pdd-login")
    screen = Screen(monkeypatch, ["expired", QR1, "in"], existing=True, pressed=False)
    serve(server)
    assert screen.steps.count("qr_refresh") == 1 and "qr_hold" in screen.steps
    assert all_jobs("pdd_qr_login")[0].status == "done"


@pytest.mark.parametrize("kind", ["chooser", "sms", "puzzle", "password", "unknown"])
def test_no_qr_says_do_it_yourself(admin, server, told, monkeypatch, kind):
    """QR이 없으면 종류만 남기고 QR_LOGIN_S 뒤 끝난다. 문자·퍼즐이면 한 번 알린다. 사람이 연 탭이 퍼즐이면 새로 열지 않고 기다린다."""
    clock = fake_clock(monkeypatch)
    add_job("pdd_import", "failed", {"stage": "login"})
    admin.post("/api/pdd-login")
    screen = Screen(monkeypatch, [kind], existing=True, checked="login")
    serve(server)
    assert set(screen.steps) == {"qr_look", "login_check"} | ({"qr_open", "qr_hold"} if kind != "puzzle" else set())
    assert pdd_jobs.QR_LOGIN_S <= clock[0] <= pdd_jobs.QR_LOGIN_S + pdd_jobs.QR_POLL_S
    job = all_jobs("pdd_qr_login")[0]
    assert job.status == "failed" and json.loads(job.result)["seen"] == kind and f"({pdd_jobs.PDD_HOME})" in job.message
    view = admin.get("/api/pdd-login").json()
    assert view["state"] == "manual" and view["seen"] == kind and view["home"] == pdd_jobs.PDD_HOME  # 끝난 뒤에도 주소가 보인다
    alerts = [t for t in told if t[2] == "/pdd-login"]
    assert len(alerts) == (1 if kind in ("sms", "puzzle") else 0)
    assert all("노트북 Aside" in body and f"({pdd_jobs.PDD_HOME})" in body and len(body) <= 150
               for _, body, _ in alerts)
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
    assert shown == [("loading", True, None), ("qr", True, QR1), ("qr", True, None), ("qr", True, QR2)]
    assert steps == ["check", "check", "qr_refresh", "check", "check"]
    assert all_jobs("pdd_qr_login") == []
    with SessionLocal() as s:
        assert s.get(models.Job, job_id).status == "done"
    waiting = [t for t in told if "QR" in t[1]]
    assert len(waiting) == 1 and waiting[0][2] == "/pdd-login" and "10분 기다려요" in waiting[0][1]
    assert admin.get("/api/pdd-login/image").status_code == 404 and qr_login._slot is None


# ---------------------------------------------------------------- 볼 수 있는 사람, 올릴 수 있는 작업


def test_only_admin_or_same_profile_can_see(client, user):
    """보통 계정의 자세한 규칙은 test_qr_login_mom.py."""
    make_user("son", is_admin=True)
    set_profile("mom", "p-mom")
    job_id = add_job("pdd_qr_login", "running")
    with TestClient(app) as connector:
        assert send(connector, job_id, image=QR1).json() == {"ok": True, "resend": False, "watching": False}
    calls = [("GET", "/api/pdd-login"), ("POST", "/api/pdd-login"), ("GET", "/api/pdd-login/image")]
    for method, path in calls:
        assert client.request(method, path).status_code == 401
        assert client.request(method, path, headers=AGENT).status_code == 401  # 연결기 토큰으로도 못 본다
    make_user("aunt")
    set_profile("aunt", "p-aunt")
    login(client, "aunt")
    assert [client.request(*c).status_code for c in calls] == [200, 400, 404]
    assert client.get("/api/pdd-login").json()["state"] == "idle"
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
    assert qr_login.IMAGE_SECONDS == 55
    view = admin.get("/api/pdd-login").json()
    assert (view["state"], view["image_id"], view["image_left"]) == ("qr", "", 0) and slot.image == b""  # 새 그림을 기다린다
    assert send(admin, job_id).json()["resend"] is False
    send(admin, job_id, image=QR2, qr_id="next")
    assert admin.get("/api/pdd-login/image").content == QR2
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


def test_only_known_reasons_are_kept(admin):
    """왜 그렇게 봤는지는 정해진 이름만 남긴다. 화면 글이나 주소가 섞여 와도 버린다."""
    why = {"puzzle_by": "captcha_class", "qr_too": True, "tab": "opened", "switch": "many", "qr_by": "none", "expiry": "unsure",
           "home": "https://mobile.yangkeduo.com", "hold": "tab_gone", "hold_first": "died", "qr_holds": "url", "qr_host": "mobile.example.com"}
    base = {"stage": "qr_login", "state": "timeout", "seen": "puzzle", "refreshes": 0}
    bad = {"puzzle_by": "手机号 00000000000", "qr_too": "예", "tab": "https://x/?token=1", "switch": ["pressed"], "text": "화면 글",
           "qr_by": "x", "expiry": "Expired", "home": "https://mobile.yangkeduo.com/login.html?token=1", "hold": "Error: https://x/", "hold_first": "ok",
           "qr_holds": "https://x/?token=1", "qr_host": "mobile.example.com"}
    link, odd = {"qr_holds": "app_link"}, {"qr_holds": "url", "qr_host": "x.example.com/?token=1"}
    for extra, kept in ((why, {**base, **why}), (bad, base), ({**link, "qr_host": "a.example.com"}, {**base, **link}),
                        (odd, {**base, "qr_holds": "url"})):
        job_id = add_job("pdd_qr_login", "running")
        admin.post(f"/api/agent/jobs/{job_id}/result", headers=AGENT,
                   json={"status": "failed", "message": "멈췄어요", "result": {**base, **extra}})
        with SessionLocal() as s:
            assert json.loads(s.get(models.Job, job_id).result) == kept
    assert qr_login.WHY == {"home": qr_login.HOMES, "qr_by": pdd_jobs.QR_BY, "expiry": pdd_jobs.EXPIRY, "puzzle_by": pdd_jobs.PUZZLE_BY, "tab": pdd_jobs.QR_TABS, "switch": pdd_jobs.QR_SWITCHES,
                            "hold": pdd_jobs.QR_HOLDS, "hold_first": tuple(h for h in pdd_jobs.QR_HOLDS if h not in ("ok", "tab_gone")), "qr_holds": pdd_jobs.QR_CONTENTS}
    assert qr_login.HOST.pattern == pdd_jobs.QR_HOST


@pytest.mark.parametrize("home,shown", [
    ("https://mobile.pinduoduo.com", True), ("https://mobile.yangkeduo.com", True), (None, False), ("", False),
    ("https://mobile.yangkeduo.com/", False), ("https://evil.example", False), (["https://mobile.yangkeduo.com"], False), (7, False)])
def test_only_two_addresses_reach_the_screen(admin, told, home, shown):
    """다른 값이나 옛 연결기(안 보냄)여도 거절하지 않고, 주소 없이 말한다."""
    job_id = add_job("pdd_qr_login", "running")
    r = send(admin, job_id, state="sms", **({} if home is None else {"home": home}))
    assert r.status_code == 200 and admin.get("/api/pdd-login").json()["home"] == (home if shown else "")
    body = told[0][1]
    assert (f"({home})" in body) if shown else ("http" not in body and "핀둬둬 로그인 화면을 열고" in body)


def test_no_fixed_address_in_guides():
    for name in ("backend/app/agent/qr_login.py", "frontend/app/pdd-login/page.tsx"):
        text = (Path(__file__).parents[2] / name).read_text(encoding="utf-8")
        assert text.count("https://mobile.") == (2 if name.endswith(".py") else 0), name  # 서버의 두 주소는 HOMES뿐이다


def test_button_works_again_while_doing_it_by_hand(admin, told):
    """직접 해야 하는 상태에서 [QR 보기]를 다시 눌러도 새 작업은 만들지 않고, 그 뒤 뜬 QR이 보인다."""
    job_id = add_job("pdd_qr_login", "running")
    send(admin, job_id, state="sms")
    view = admin.post("/api/pdd-login").json()
    assert view["state"] == "manual" and view["left"] > 0 and len(all_jobs("pdd_qr_login")) == 1
    send(admin, job_id, image=QR1)
    assert admin.get("/api/pdd-login").json()["state"] == "qr" and admin.get("/api/pdd-login/image").content == QR1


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
    for sel in [*page["qr_selectors"], *page["puzzle_selectors"].values()]:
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
// 입력(stdin): {code, tabs: [{targetId, url, text, els: [{tag, cls, type, text, size, hidden, inside, ...}]}], opened, current}
//   current는 이어지는 세션에서 앞의 부르기가 남긴 화면이다.
//   els는 화면 요소, inside는 감싼 요소의 class. opened는 openTab이 여는 화면. 누르면 tab.after 화면으로 바뀐다(없으면 그대로).
//   자리는 x, y, w, h(없으면 10, 10, size), 감싼 요소는 id와 up(그 id), empty는 아무것도 안 그린 투명한 요소. 화면은 400x800이다.
//   data는 canvas에서 바로 뽑은 그림(없으면 못 뽑는다), shot은 화면을 찍은 그림. 그림 글에 LOGO나 WHITE가 있으면 QR이 아니고,
//   "|" 뒤만 다르면 같은 QR을 다르게 찍은 것이다. shotFails면 화면 찍기가 실패한다.
//   life(ms)가 지나면 dead 화면으로 바뀐다. 누른 뒤의 화면(after)에 life가 있으면 누른 때부터 잰다.
//   barcode는 BarcodeDetector가 읽는 글이다. 없으면 그 도구가 없고, THROWS면 오류를 내고, HANGS면 끝나지 않는다.
// 출력: stdout에는 코드가 console.log로 찍은 것, stderr에는 {누른 글 목록, 누른 때, 화면 찍은 수, 끝난 화면, 흐른 시간}(JSON).
const input = JSON.parse(require("fs").readFileSync(0, "utf8"));
const clicks = [], at = [];
let tab = input.current || null, shots = 0;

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

const age = () => { if (tab.life !== undefined && now >= tab.life) tab = { ...tab, life: undefined, ...tab.dead }; };
const holdsWhat = async (fn, arg) => {  // QR에 든 것의 종류를 읽는 함수도 그대로 돌린다
  globalThis.createImageBitmap = async () => ({});
  if (tab.barcode !== undefined) globalThis.BarcodeDetector = class {
    static async getSupportedFormats() { return ["qr_code"]; }
    async detect() {
      if (tab.barcode === "THROWS") throw new Error("SECRET-IN-ERROR");
      return tab.barcode === "HANGS" ? await new Promise(() => {}) : tab.barcode ? [{ rawValue: tab.barcode }] : [];
    }
  };
  return await eval(`(${fn})`)(arg);
};

const window = { innerWidth: 400, innerHeight: 800 };
const element = (e) => ({
  ...e,
  tagName: e.tag.toUpperCase(),
  src: e.src || "",
  innerText: e.text || "",
  textContent: e.text || "",
  getBoundingClientRect: () => ({ x: e.x ?? 10, y: e.y ?? 10, width: e.w ?? e.size ?? 200, height: e.h ?? e.size ?? 200 }),
  scrollIntoView() {},
  contains(other) { for (let o = other; o; o = o.parentElement) if (o === this) return true; return false; },
  querySelectorAll() { return nodes.filter((n) => n !== this && this.contains(n)); },  // "*"만 쓴다
  toDataURL: () => {
    if (!e.data) throw new Error("tainted");
    return "data:image/png;base64," + picture(e.data).toString("base64");
  },
});
const picture = (text) => Buffer.concat([Buffer.from("\x89PNG\r\n\x1a\n", "latin1"), Buffer.from(text || "")]);
let nodes = [];
const build = () => {
  nodes = tab.els.map(element);
  for (const n of nodes) n.parentElement = nodes.find((o) => o.id && o.id === n.up) || null;
};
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
  querySelectorAll: (selector) => (selector === "body *" ? nodes : nodes.filter((e) => matches(e, selector))),
};
const matches = (e, selector) => selector.split(", ").some((one) => {
  const parts = one.replace(/" i\]/g, '"_i]').split(" ").map((p) => p.replace('"_i]', '" i]'));
  const last = parts.pop();
  return fits(e, last) && (!parts.length || (e.inside && fits({ tag: "div", cls: e.inside }, parts[0])));
});
const getComputedStyle = (e) => ({
  visibility: e.hidden ? "hidden" : "visible", opacity: e.opacity ?? "1", position: e.position || "static",
  overflow: e.overflow || "visible", backgroundImage: "none", backgroundColor: e.empty ? "rgba(0, 0, 0, 0)" : "rgb(255, 255, 255)",
});
const located = (all) => ({
  count: async () => all.length,
  nth: (i) => ({
    isVisible: async () => !all[i].hidden,
    click: async () => {
      if (all[i].stuck) throw new Error("가려져서 못 누름");
      clicks.push(all[i].text || all[i].cls);
      at.push(now);
      tab = { ...tab, ...(tab.after || {}) };
      if (tab.after && tab.after.life !== undefined) tab.life = now + tab.after.life;
    },
  }),
});

const page = {
  url: () => tab.url,
  evaluate: async (fn, arg) => {
    age();
    if (String(fn).includes("BarcodeDetector")) return await holdsWhat(fn, arg);
    if (String(fn).includes("createImageBitmap")) {  // QR 모양인가, 무늬는
      const text = Buffer.from(arg, "base64").toString("latin1");
      return /LOGO|WHITE/.test(text) ? "" : "25:" + require("crypto").createHash("sha256").update(text.split("|")[0]).digest("hex");
    }
    build();
    return eval(`(${fn})`)(arg);
  },
  locator: (sel) => ({ innerText: async () => tab.text, ...located(tab.els.filter((e) => matches(e, sel))) }),
  waitForLoadState: async () => {},
  goto: async (url) => { tab = { ...input.opened, url: input.opened.url || url }; },
  screenshot: async ({ clip }) => {
    shots += 1;
    if (tab.shotFails) throw new Error("못 찍음");
    const on = tab.els.find((e) => e.shot && (e.x ?? 10) === clip.x && (e.y ?? 10) === clip.y);
    return picture(on ? on.shot : tab.shot);
  },
  getByText: (text) => located(tab.els.filter((e) => (e.text || "").trim() === text)),
};
const listBrowserTabs = async () => input.tabs.map(({ targetId, url }) => ({ targetId, url }));
const attachBrowserTab = async (id) => { tab = input.tabs.find((t) => t.targetId === id); if (!tab) throw new Error("no tab"); };
const openTab = async () => { tab = input.opened; };

const names = ["page", "listBrowserTabs", "attachBrowserTab", "openTab", "setTimeout", "Date"];
const AsyncFunction = (async () => {}).constructor;
new AsyncFunction(...names, input.code)(page, listBrowserTabs, attachBrowserTab, openTab, setTimeout, Date)
  .then(() => console.error(JSON.stringify({ clicks, at, shots, tab, ms: now })), (e) => { console.error(e.stack); process.exit(1); });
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
    """aside repl 대신 Node로 코드를 돌린다. scene(step)이 그때의 화면(tab, 탭 여러 개면 list, 없으면 None)을 준다."""

    def __init__(self, monkeypatch, scene, cut=lambda text: text):
        self.scene, self.cut = scene if callable(scene) else lambda step: scene, cut
        self.steps, self.clicks, self.shots = [], [], 0
        monkeypatch.setattr(agent.Context, "aside_repl", lambda ctx, code, timeout_s=120: self.run(code))
        monkeypatch.setattr(agent.Context, "aside_mcp", lambda ctx: Session(self.hold))

    def run(self, code: str):
        step = re.search(r"// step: (\w+)", code).group(1)
        self.steps.append(step)
        view = self.scene(step)
        tabs = view if isinstance(view, list) else [view] if view else []
        text = self.cut("✔︎ Attached\n" + self.node(code, tabs, tabs[0] if tabs else None)[0])
        return agent.AsideRun(0, json.dumps({"run": {"content": [{"type": "text", "text": text}], "error": None}}), "")

    def node(self, code: str, tabs: list, opened: dict | None, current: dict | None = None) -> tuple[str, dict]:
        done = subprocess.run([NODE, "-e", FAKE_BROWSER_JS], capture_output=True, encoding="utf-8", timeout=30,
                              input=json.dumps({"code": code, "tabs": tabs, "opened": opened, "current": current}))
        assert done.returncode == 0, done.stderr
        end = json.loads(done.stderr)
        self.clicks += end["clicks"]
        self.shots += end["shots"]
        return done.stdout, end

    def hold(self, step: str, code: str):
        """이어지는 세션. 연 탭의 화면은 부르기 사이에 이어지고, 붙잡은 만큼 가짜 시계가 흐른다."""
        self.steps.append(step)
        if step == "qr_open":
            view = self.scene(step)
            self.held = view[0] if isinstance(view, list) else view
            return said(stage=step, own="T1")
        text, end = self.node(code, [self.held], None, self.held)
        self.held = {**end["tab"], "targetId": "T1"}
        CLOCK[0][0] += end["ms"] / 1000
        return "ok", text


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
    ("请扫描二维码", [el("img"), el("img", y=300, shot="OTHER")], "unknown", False),  # QR 모양이 둘이면 모른다
    ("请扫描二维码", [el("img", shot="LOGO")], "unknown", False),               # 하나뿐이어도 QR 모양이 아니면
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
    ("扫码登录", [QR, el("div", cls="captcha-box")], "puzzle", False),         # 퍼즐이 QR을 덮고 있다
    ("手机号登录", [el("input", type="password", size=40)], "password", False),
    ("加载中", [], "unknown", False)])
def test_what_the_screen_is(monkeypatch, text, els, kind, expired):
    out = look(monkeypatch, tab(text, *els))
    assert (out["state"], out["kind"], out["expired"]) == ("blocked", kind, expired)
    image = b64(PNG + SHOT.encode()) if kind == "qr" and not expired else None
    assert out.get("image") == image


CAPTCHA = {"cls": "captcha-box", "w": 300, "h": 200}
QR_CANVAS = {"cls": "qrcode-img"}


@needs_node
@pytest.mark.parametrize("text,els,kind", [
    ("请输入验证码", [el("input", cls="captcha-input", w=300, h=120)], "sms"),                 # 이름이 captcha인 문자 번호 칸
    ("请输入验证码", [el(id="row", **CAPTCHA), el("input", up="row", w=200, h=40)], "sms"),    # 그것을 감싼 요소
    ("请输入验证码", [el("div", cls="captcha-btn", w=90, h=40)], "sms"),                       # 번호 받기 단추
    ("登录", [el(**CAPTCHA, hidden=True)], "unknown"),
    ("登录", [el(cls="captcha-box", size=0)], "unknown"),
    ("登录", [el(id="p", opacity="0"), el(**CAPTCHA, up="p")], "unknown"),                     # 감싼 요소가 숨음
    ("登录", [el(id="p", w=300, h=0, overflow="hidden"), el(**CAPTCHA, up="p")], "unknown"),   # 감싼 요소가 잘라 냄
    ("登录", [el(**CAPTCHA, empty=True)], "unknown"),                                          # 아무것도 안 그린 빈 틀
    ("登录", [el(**CAPTCHA, x=500)], "unknown"),                                               # 화면 밖
    ("登录", [el(**CAPTCHA, y=-190)], "unknown"),
    ("登录", [el("iframe", src="https://x/captcha", w=10, h=10)], "unknown"),
    ("个人中心", [el(**CAPTCHA, hidden=True)], "clear"),
    ("扫码登录", [QR, el(**CAPTCHA, y=400)], "qr"),                                            # QR이 보이고 이름뿐인 요소는 옆에
    ("扫码登录", [el(id="box", **CAPTCHA), el("canvas", **QR_CANVAS, up="box")], "qr"),        # QR을 감싼 요소의 이름
    ("扫码登录", [QR, el(**CAPTCHA, empty=True)], "qr")])
def test_name_alone_is_not_a_puzzle(monkeypatch, text, els, kind):
    """퍼즐이라는 이름만으로 퍼즐로 보지 않는다(2026-12-31 첫 실제 결과가 두 번 다 puzzle)."""
    Browser(monkeypatch, tab(text, *els, url=HOME if kind == "clear" else LOGIN))
    out = pdd_jobs.qr_look(context(), "T1")
    assert out.get("kind", out["state"]) == kind and "puzzle_by" not in out
    assert ("image" in out) == (kind == "qr")


@needs_node
@pytest.mark.parametrize("text,els,by,qr_too", [
    ("拖动滑块完成拼图", [], "words", False),
    ("扫码登录 拖动滑块完成拼图", [QR], "words", True),
    ("登录", [el("iframe", src="https://x/captcha", w=300, h=200)], "iframe", False),
    ("登录", [el(**CAPTCHA)], "captcha_class", False),
    ("登录", [el(cls="slider-verify", w=300, h=200)], "slider_class", False),
    ("登录", [el(id="p", w=300, h=0, overflow="hidden"), el(**CAPTCHA, up="p", position="fixed")], "captcha_class", False),
    ("请输入验证码", [el("input", w=200, h=40), el(**CAPTCHA)], "captcha_class", False),        # 문자 화면 위에 뜬 퍼즐
    ("扫码登录", [QR, el(**CAPTCHA)], "captcha_class", True),                                  # QR을 덮었다
    ("请扫描二维码", [el(id="box", **CAPTCHA), el("canvas", up="box")], "captcha_class", True)])  # 퍼즐 안 그림은 QR이 아니다
def test_visible_puzzle_is_a_puzzle_and_says_why(monkeypatch, text, els, by, qr_too):
    out = look(monkeypatch, tab(text, *els))
    assert (out["kind"], out["puzzle_by"], out["qr_too"]) == ("puzzle", by, qr_too) and "image" not in out


# ---------------------------------------------------------------- 무엇을 누르는가


# 2026-12-31 노트북에서 사람이 본 첫 화면(글과 차례만. 태그·class는 못 봐서 꾸몄다)
QR_TEXT = "Sign in with QR code"
SWITCH = el("div", text=QR_TEXT, y=360, w=300, h=44)
PHONE = el("div", text="Sign in with phone", y=300, w=300, h=44)
LOGO = el("img", cls="logo", y=40, shot="LOGO")
CHOOSER_TEXT = f"Sign in with phone\n{QR_TEXT}\nUser information security insured by China Life P&C Insurance"


def chooser(*more, buttons=(SWITCH,), **kw) -> dict:
    return tab(CHOOSER_TEXT, LOGO, PHONE, *buttons, *more, **kw)


def hold(monkeypatch, view: dict) -> tuple[dict, list]:
    fake_clock(monkeypatch)
    browser = Browser(monkeypatch, view)
    return pdd_jobs.QrTab(context(), 100, 3).wait(), browser.clicks


@needs_node
@pytest.mark.parametrize("more", [[], [el(**CAPTCHA, hidden=True)], [el(**CAPTCHA, empty=True)], [el(**CAPTCHA, x=500)]])
def test_chooser_is_not_a_puzzle_and_logo_is_not_sent(monkeypatch, more):
    out = look(monkeypatch, chooser(*more))
    assert (out["state"], out["kind"]) == ("blocked", "chooser") and not {"image", "puzzle_by", "found"} & set(out)


@needs_node
@pytest.mark.parametrize("puzzle", [el(**CAPTCHA, y=420), el("iframe", src="https://x/captcha", y=420, w=300, h=200)])
def test_puzzle_beside_chooser_stops(monkeypatch, puzzle):
    """로고를 덮지 않아도, 퍼즐이 보이면 누르지 않는다."""
    assert look(monkeypatch, chooser(puzzle))["kind"] == "puzzle"
    out, clicks = hold(monkeypatch, chooser(puzzle))
    assert out["switch"] == "" and clicks == []


@needs_node
@pytest.mark.parametrize("buttons,did", [
    ([], "not_found"), ([SWITCH], "pressed"), ([SWITCH, {**SWITCH, "y": 500}], "many"), ([SWITCH, {**SWITCH, "hidden": True}], "pressed"),
    ([{**SWITCH, "hidden": True}], "not_found"), ([{**SWITCH, "stuck": True}], "error"),
    ([{**SWITCH, "text": "sign in with qr code "}], "pressed"),
    ([{**SWITCH, "id": "b", "tag": "button"}, {**SWITCH, "tag": "span", "up": "b"}], "pressed"),          # 감싼 것과 안쪽은 하나다
    ([{**SWITCH, "text": "How to Sign in with QR code"}], "not_found")])                                  # 글 전체가 같아야 한다
def test_qr_button_is_pressed_once_only_when_sure(monkeypatch, buttons, did):
    """눌러도 화면이 그대로여도 한 번만 누른다. [Sign in with phone]은 누르지 않는다."""
    out, clicks = hold(monkeypatch, chooser(buttons=buttons))
    assert out == {"state": "timeout", "refreshes": 0, "switch": did, "expiry": "", "hold": "ok"}
    assert [c.strip().lower() for c in clicks] == ([QR_TEXT.lower()] if did == "pressed" else [])


@needs_node
@pytest.mark.parametrize("after,clicks", [
    ({"text": "Scan the QR code", "els": [LOGO, QR]}, 1),
    ({"text": "二维码已失效", "els": [QR, el("a", text="点击刷新")]}, 4),    # 새로 고침 3번은 따로 센다
    ({"text": "拖动滑块完成拼图", "els": [SWITCH]}, 1),
    ({"text": CHOOSER_TEXT, "els": [SWITCH, el(**CAPTCHA)]}, 1),
    ({"text": "请输入短信验证码", "els": [PHONE]}, 1)])
def test_after_press(monkeypatch, after, clicks):
    out, pressed = hold(monkeypatch, chooser(after=after))
    assert out["switch"] == "pressed" and pressed.count(QR_TEXT) == 1 and len(pressed) == clicks


@needs_node
@pytest.mark.parametrize("text,els,kind,qr_by", [
    ("Scan with the app", [LOGO, el("img", y=300)], "qr", "only"),                    # 로고와 QR이 같이 있어도 QR 모양인 것만
    ("Open your QR code scanner", [LOGO, el("canvas", y=300)], "qr", "only"),
    (QR_TEXT, [LOGO, el(text=QR_TEXT, h=30), el("img", y=300)], "qr", "only"),          # 제목이 단추 글과 같은 QR 화면
    (QR_TEXT, [LOGO, el(text=QR_TEXT, h=30), QR], "qr", "named"),
    ("Scan the QR code", [LOGO], "unknown", "none"),                                 # QR이 아직 안 그려짐
    ("Scan the QR code", [LOGO, el("img", y=300, shot="LOGO2")], "unknown", "many"),
    ("Scan the QR code", [], "unknown", "none")])
def test_only_real_qr_is_sent(monkeypatch, text, els, kind, qr_by):
    out = look(monkeypatch, tab(text, *els))
    assert (out["kind"], out["qr_by"]) == (kind, qr_by)
    assert out.get("image") == (b64(PNG + SHOT.encode()) if kind == "qr" else None)


@needs_node
def test_button_is_pressed_only_in_tab_opened_by_connector(monkeypatch):
    """사람이 연 탭을 볼 때와 고르기가 기다릴 때는 누르지 않는다."""
    fake_clock(monkeypatch)
    monkeypatch.setattr(pdd_jobs, "CHECK_WAIT_S", 60)
    browser = Browser(monkeypatch, chooser())
    assert pdd_jobs.qr_look(context())["tab"] == "existing"
    pdd_jobs.press_refresh(context(), "T1")
    pdd_jobs.wait_for_check(context(), "Sign in", {"id": 1})
    assert browser.clicks == [] and {"qr_look", "qr_refresh", "check"} <= set(browser.steps)
    assert ".click(" not in pdd_jobs.check_script() and pdd_jobs.QR_PAGE["switch_texts"] == [QR_TEXT]


# ---------------------------------------------------------------- 정기 로그인 확인의 guard()


@needs_node
@pytest.mark.parametrize("view,state", [
    (chooser(), "login"),
    (chooser(url=HOME), "login"),                                          # 주소에 login이 없어도
    (chooser(el(**CAPTCHA, hidden=True), el(**CAPTCHA, empty=True)), "login"),
    (chooser(el("input", cls="captcha-input", w=300, h=120)), "login"),
    (tab("个人中心", el(**CAPTCHA, hidden=True), url=HOME), "ok"),
    (tab("个人中心", url=HOME), "ok"),
    (chooser(el(**CAPTCHA)), "security"),
    (chooser(el("iframe", src="https://x/captcha", w=300, h=200)), "security"),
    (tab("个人中心", el(cls="slider-verify", w=300, h=200), url=HOME), "security"),
    (tab("安全验证", url=HOME), "security"),
    (tab("请输入短信验证码"), "security"),
    (tab("", el("input", type="password", size=40), url=HOME), "login")])
def test_regular_check_counts_only_visible_puzzle(monkeypatch, view, state):
    Browser(monkeypatch, view)
    assert pdd_jobs.run_login_check({"id": 1}, context()).result["state"] == state


def test_security_to_login_is_not_alerted_again(admin, told):
    for state in ("security", "login", "login", "security"):
        job_id = add_job("pdd_login_check", "running")
        admin.post(f"/api/agent/jobs/{job_id}/result", headers=AGENT,
                   json={"status": "done", "result": {"stage": "login_check", "state": state}})
    assert [t[0] for t in told] == ["핀둬둬에 보안 확인이 나왔어요"]


# ---------------------------------------------------------------- 사람이 연 탭과 연결기가 연 탭


OTHER = pdd_jobs.PDD_OTHER_HOME + "/login.html"
SHOT_OF = {name: b64(PNG + name.encode() * 300) for name in ("MINE", "OPENED")}
SMS_VIEW = ("请输入短信验证码",)
QR_VIEW = ("扫码登录", QR)
IN_VIEW = "in"


def a_tab(name: str, view, url: str = LOGIN) -> dict:
    if view == IN_VIEW:
        return tab("个人中心", url=HOME, targetId=name)
    return tab(view[0], *view[1:], url=url, targetId=name, shot=name * 300)


class Laptop(Browser):
    """탭이 여러 개인 노트북. mine(초)·opened(초)가 그때 그 탭의 화면을 준다(None이면 탭 없음).
    붙잡기는 연 탭이 로그인되거나(qr_release 포함) hold_ends초가 되면 끝난다. 화면 읽기는 진짜 코드를 Node로 돌린다."""

    def __init__(self, monkeypatch, mine=lambda t: None, opened=lambda t: None, logged_in=lambda t: False, hold_ends=None, url=LOGIN):
        self.clock = fake_clock(monkeypatch)
        self.mine, self.opened, self.logged_in, self.url = mine, opened, logged_in, url
        self.hold_ends = hold_ends or 10**9
        self.released, self.is_open, self.checks = threading.Event(), threading.Event(), []
        super().__init__(monkeypatch, self.tabs)

    def hold(self, step: str, code: str):
        self.steps.append(step)
        if step == "qr_open":
            self.is_open.set()
            return said(stage=step, own="OPENED")
        slice_ends = self.clock[0] + int(re.search(r'"holdMs": (\d+)', code).group(1)) / 1000
        while not self.released.is_set() and self.clock[0] < min(self.hold_ends, slice_ends):
            time.sleep(0.005)
        state = "clear" if self.released.is_set() else "expired" if self.clock[0] >= self.hold_ends else "timeout"
        return said(stage=step, state=state, refreshes=0, switch="not_found", was=pdd_jobs.QR_WAS)

    def tabs(self, _step):
        t = self.clock[0]
        mine, opened = self.mine(t), self.opened(t) if self.is_open.is_set() else None
        return [a_tab(n, v, u) for n, v, u in (("MINE", mine, self.url), ("OPENED", opened, LOGIN)) if v]

    def run(self, code: str):
        step = re.search(r"// step: (\w+)", code).group(1)
        if step == "qr_look":
            return super().run(code)
        self.steps.append(step)
        if step == "qr_release":
            assert '"own": "OPENED"' in code and "MINE" not in code
            self.released.set()
            return aside_out({"stage": step})
        self.checks.append(self.clock[0])
        return aside_out({"stage": step, "state": "ok" if self.logged_in(self.clock[0]) else "login"})


def go(laptop: Laptop) -> tuple:
    ctx = context()
    out = pdd_jobs.run_qr_login({"id": 1}, ctx)
    return out, ctx.api.sent, [b["image"] for b in ctx.api.sent if b.get("image")]


@needs_node
def test_qr_shown_by_person_is_used(monkeypatch):
    laptop = Laptop(monkeypatch, mine=lambda t: QR_VIEW if t < 20 else IN_VIEW, logged_in=lambda t: t >= 20)
    out, _, images = go(laptop)
    assert out.status == "done" and images == [SHOT_OF["MINE"]] and "qr_hold" not in laptop.steps
    assert out.result == {"stage": "qr_login", "state": "ok", "seen": "qr", "refreshes": 0, "tab": "existing", "qr_by": "named",
                          "home": pdd_jobs.PDD_HOME, "qr_holds": "unread"}


@needs_node
@pytest.mark.parametrize("url", [LOGIN, OTHER])
def test_qr_shown_later_by_person_is_used(monkeypatch, url):
    """사람이 연 로그인 탭에 QR이 없으면 새 탭을 연다. 기다리는 동안 사람이 QR을 띄우면(어느 도메인이든) 그것을 보여 주고,
    승인되면 연 탭을 정리하고 끝낸다."""
    laptop = Laptop(monkeypatch, mine=lambda t: SMS_VIEW if t < 60 else QR_VIEW if t < 100 else IN_VIEW, url=url,
                    opened=lambda t: SMS_VIEW, logged_in=lambda t: t >= 100)
    out, sent, images = go(laptop)
    assert out.status == "done" and images == [SHOT_OF["MINE"]] and laptop.released.is_set() and laptop.clock[0] < 120
    assert (out.result["tab"], out.result["seen"], out.result["switch"]) == ("existing", "qr", "not_found")
    assert laptop.steps.count("qr_open") == 1 and laptop.clicks == []
    states = [b["state"] for b in sent]
    assert "sms" in states and states.index("sms") < states.index("qr")


@needs_node
def test_qr_in_opened_tab_is_used(monkeypatch):
    """연결기가 연 탭에 QR이 나오면(단추를 연결기가 눌렀든 사람이 눌렀든) 그것을 보여 준다."""
    laptop = Laptop(monkeypatch, mine=lambda t: SMS_VIEW, opened=lambda t: SMS_VIEW if t < 60 else QR_VIEW)
    out, _, images = go(laptop)
    assert images == [SHOT_OF["OPENED"]] and out.result["tab"] == "opened" and out.result["seen"] == "qr"


@needs_node
def test_person_qr_goes_on_after_opened_tab_expired(monkeypatch):
    laptop = Laptop(monkeypatch, mine=lambda t: SMS_VIEW if t < 30 else QR_VIEW if t < 150 else IN_VIEW,
                    opened=lambda t: QR_VIEW, hold_ends=80, logged_in=lambda t: t >= 150)
    out, _, images = go(laptop)
    assert out.status == "done" and images == [SHOT_OF["OPENED"], SHOT_OF["MINE"]] and 150 <= laptop.clock[0] < 170


@needs_node
def test_login_in_another_tab_is_noticed(monkeypatch):
    """문자로 직접 로그인해 두 탭이 그대로여도 가끔 확인해 알아챈다. 30초 이상 띄운다."""
    laptop = Laptop(monkeypatch, mine=lambda t: SMS_VIEW, opened=lambda t: SMS_VIEW, logged_in=lambda t: t >= 120)
    out, sent, _ = go(laptop)
    assert out.status == "done" and out.result["state"] == "ok" and laptop.released.is_set() and laptop.clock[0] < 200
    assert len(laptop.checks) >= 2 and all(b - a >= 30 for a, b in zip([0, *laptop.checks], laptop.checks))
    assert sent[-1]["state"] == "checking"


@needs_node
def test_login_is_checked_once_more_at_the_end(monkeypatch):
    laptop = Laptop(monkeypatch, mine=lambda t: SMS_VIEW, opened=lambda t: QR_VIEW, logged_in=lambda t: t >= pdd_jobs.QR_LOGIN_S)
    out, _, _ = go(laptop)
    assert out.status == "done" and len(laptop.checks) == 1  # QR이 보이는 동안에는 따로 확인하지 않는다


@needs_node
def test_puzzle_in_person_tab_waits_without_new_tab(monkeypatch):
    laptop = Laptop(monkeypatch, mine=lambda t: ("拖动滑块完成拼图", QR))
    out, _, images = go(laptop)
    assert "qr_hold" not in laptop.steps and images == [] and laptop.clicks == []
    assert out.status == "failed" and out.result == {"stage": "qr_login", "state": "timeout", "seen": "puzzle", "refreshes": 0,
                                                     "tab": "existing", "puzzle_by": "words", "qr_too": True, "home": pdd_jobs.PDD_HOME}


@needs_node
def test_not_alerted_while_opened_tab_is_switching(monkeypatch):
    laptop = Laptop(monkeypatch, opened=lambda t: SMS_VIEW if t < 20 else QR_VIEW)
    _, sent, _ = go(laptop)
    assert {b["state"] for b in sent} <= {"loading", "qr", "checking", "closed"}


@needs_node
def test_old_login_tab_does_not_hide_that_person_logged_in(monkeypatch):
    """QR을 띄운 탭이 로그인됐는데 옛 로그인 탭이 옆에 남아 있다."""
    clock = fake_clock(monkeypatch)
    old = a_tab("OLD", QR_VIEW)
    steps = []

    def scene(step):
        steps.append(step)
        return [a_tab("MINE", QR_VIEW if clock[0] < 9 else IN_VIEW), *([old] if clock[0] >= 9 else [])]

    browser = Browser(monkeypatch, scene)
    real = browser.run
    monkeypatch.setattr(agent.Context, "aside_repl", lambda ctx, code, timeout_s=120: aside_out(
        {"stage": "login_check", "state": "ok"}) if "// step: login_check" in code else real(code))
    out = pdd_jobs.run_qr_login({"id": 1}, context())
    assert out.status == "done" and "qr_hold" not in steps and clock[0] < 20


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
    fake_clock(monkeypatch)
    monkeypatch.setattr(pdd_jobs, "CHECK_WAIT_S", 60)
    pdd_jobs.wait_for_check(context(), "", {"id": 1})
    pdd_jobs.wait_for_check(context(), text[:6], {"id": 1})
    assert browser.clicks == [] and {"qr_refresh", "qr_hold", "check"} <= set(browser.steps)


@needs_node
def test_expired_qr_is_pressed_once_then_new_qr_is_left_alone(monkeypatch):
    fake_clock(monkeypatch)
    fresh = {"text": "扫码登录"}
    browser = Browser(monkeypatch, tab("二维码已失效", QR, el("a", text="点击刷新"), after=fresh))
    assert pdd_jobs.press_refresh(context(), "T1") == "pressed" and browser.clicks == ["点击刷新"]
    browser.clicks.clear()
    assert pdd_jobs.QrTab(context(), 100, 3).wait() == {"state": "timeout", "refreshes": 1, "switch": "", "expiry": "", "hold": "ok"}
    assert browser.clicks == ["点击刷新"]


@needs_node
@pytest.mark.parametrize("before", [0, 1, 2])
def test_at_most_seven_presses_in_one_job(monkeypatch, before):
    """이미 열린 탭에서 누른 횟수를 빼고 새 탭에 넘긴다. 합쳐서 7번이다."""
    fake_clock(monkeypatch, step=11)
    expired = tab("二维码已失效", QR, el("a", text="点击刷新"))

    def scene(step):
        if step == "qr_open":
            return expired
        return expired if browser.steps.count("qr_refresh") < before or step == "qr_refresh" else None  # 탭이 닫힌다

    browser = Browser(monkeypatch, scene)
    out = pdd_jobs.run_qr_login({"id": 1}, context())
    assert browser.steps.count("qr_refresh") == before and browser.steps.count("qr_open") == 1
    assert len(browser.clicks) == 7 and out.result["refreshes"] == 7 and out.result["state"] == "expired"


# ---------------------------------------------------------------- 만료된 QR과 captcha 이름의 요소(2026-12-31 세 번째 결과)


BESIDE, OVER = el(**CAPTCHA, y=400), el(**CAPTCHA)


@needs_node
@pytest.mark.parametrize("text,els,press,expiry", [
    ("二维码已失效", [QR, BESIDE], True, "words"),
    ("QR code has expired", [QR, BESIDE], True, "words"),
    ("QR code has expired", [BESIDE], False, "words"),                                   # QR이 사라지고 이름만 남음
    ("QR code has expired", [QR, {**OVER, "text": "QR code has expired"}], True, "words"),  # QR을 덮은 만료 안내
    ("QR code failed to load", [QR, BESIDE], True, "failed")])
def test_expired_qr_with_captcha_name_is_not_a_puzzle(monkeypatch, text, els, press, expiry):
    out = look(monkeypatch, tab(text, *els))
    assert (out["kind"], out["expired"], out["press"], out["expiry"]) == ("qr", True, press, expiry)
    assert "puzzle_by" not in out and "image" not in out


@needs_node
@pytest.mark.parametrize("text,els,by", [
    ("QR code has expired 拖动滑块完成拼图", [QR, BESIDE], "words"),
    ("QR code has expired", [QR, OVER], "captcha_class")])                               # 만료 안내가 아닌 것이 QR을 덮음
def test_real_puzzle_over_expired_qr_is_still_a_puzzle(monkeypatch, text, els, by):
    out = look(monkeypatch, tab(text, *els))
    assert (out["kind"], out["puzzle_by"], out["qr_too"]) == ("puzzle", by, True)


@needs_node
def test_unsure_expiry_is_not_pressed_and_says_why(monkeypatch):
    view = tab("Expired. Tap to refresh", QR, BESIDE, el("a", text="Refresh"))
    out = look(monkeypatch, view)
    assert (out["kind"], out["expired"], out["press"], out["expiry"]) == ("qr", False, False, "unsure")
    assert hold(monkeypatch, view)[1] == []


# ---------------------------------------------------------------- 진짜 QR 화면(2026-12-31 16:44 노트북에서 사람이 본 글과 차례)


GUIDE = ("1. Open the Pinduoduo app on the original device and tap in the upper-right corner\n"
         "2. Tap in the upper-right corner to scan the QR code below\n")
FAILED_TEXT = GUIDE + "QR code failed to load\nRefresh\nUser information security insured by China Life P&C Insurance"
ICONS = [el("img", size=20, y=200), el("img", size=20, y=230)]
REFRESH = el("div", text="Refresh", y=420, w=90, h=36)
FAINT = {"named": el("img", cls="qrcode-img", y=300, shot="FAINT"), "unnamed": el("img", y=300, shot="LOGO-FAINT")}


def failed_view(*buttons, faint="named", **kw) -> dict:
    return tab(FAILED_TEXT, LOGO, *ICONS, FAINT[faint], el("div", text="QR code failed to load", y=380, h=20), *buttons, **kw)


@needs_node
@pytest.mark.parametrize("els,qr_by", [([el("canvas", cls="qrcode-img", y=300)], "named"), ([el("img", y=300)], "only")])
def test_real_qr_screen_is_read(monkeypatch, els, qr_by):
    out = look(monkeypatch, tab(GUIDE, LOGO, *ICONS, *els))
    assert (out["kind"], out["expired"], out["qr_by"]) == ("qr", False, qr_by) and "expiry" not in out
    assert out["image"] == b64(PNG + SHOT.encode())


@needs_node
@pytest.mark.parametrize("faint", FAINT)
def test_failed_qr_is_not_sent_and_refreshed_once(monkeypatch, faint):
    """흐린 그림은 보내지 않고, [Refresh]를 한 번 눌러 선명한 QR이 나오면 그것만 보낸다."""
    out = look(monkeypatch, failed_view(REFRESH, faint=faint))
    assert (out["kind"], out["expired"], out["press"], out["expiry"]) == ("qr", True, True, "failed") and "image" not in out
    fresh = {"text": GUIDE, "els": [LOGO, *ICONS, {**QR, "y": 300}]}
    held, clicks = hold(monkeypatch, failed_view(REFRESH, faint=faint, after=fresh))
    assert clicks == ["Refresh"] and held["refreshes"] == 1 and held["state"] == "timeout"


@needs_node
@pytest.mark.parametrize("buttons,refreshes", [
    ([REFRESH], 7), ([REFRESH, {**REFRESH, "y": 500}], 0), ([], 0), ([{**REFRESH, "text": "Refresh the page"}], 0)])
def test_failed_to_the_end_is_told_apart_from_expired(admin, server, monkeypatch, buttons, refreshes):
    """계속 실패하면 7번까지만 누르고, [Refresh]가 둘이거나 없으면 누르지 않는다. 만료가 아니라 못 불러왔다고 말한다."""
    fake_clock(monkeypatch)
    admin.post("/api/pdd-login")
    opened = []

    def scene(step):
        opened.append(step == "qr_open")
        return failed_view(*buttons) if any(opened) else None

    browser = Browser(monkeypatch, scene)
    images = []
    real = pdd_jobs.QrRelay.tell
    monkeypatch.setattr(pdd_jobs.QrRelay, "tell", lambda self, state, image="", *a: images.append(image) or real(self, state, image, *a))
    serve(server)
    result = json.loads(all_jobs("pdd_qr_login")[0].result)
    assert browser.clicks == ["Refresh"] * refreshes and not any(images)
    assert (result["state"], result["expiry"], result["refreshes"]) == ("expired", "failed", refreshes)
    view = admin.get("/api/pdd-login").json()
    assert (view["state"], view["message"]) == ("failed", "QR을 불러오지 못했어요. 잠시 뒤 다시 눌러 주세요.")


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
    assert shown[:5] == [("loading", False)] * 4 + [("expired", True)]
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
