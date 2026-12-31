"""핀둬둬 로그인 QR 보기(app/agent/qr_login.py, scripts/pdd_jobs.py pdd_qr_login).

가짜 로그인 화면(Screen)을 두고 연결기 작업 → 서버 API → 관리자 화면 API를 이어서 돌린다. 실제 Aside·핀둬둬·QR은 쓰지 않는다.
그림은 앞 바이트만 PNG/JPEG인 가짜 글이다.
"""

import base64
import json
import re
import subprocess
import threading
import time
import urllib.error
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
            out = {"stage": step, "pressed": self.pressed}
        elif step == "login_check":
            out = {"stage": step, "state": self.checked, "host": "mobile.pinduoduo.com"}
        text = "✔︎ Opened\n" + json.dumps(out)
        return agent.AsideRun(0, json.dumps({"run": {"content": [{"type": "text", "text": text}], "error": None}}), "")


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


def test_not_confirmed_login_does_not_resume(admin, server, monkeypatch):
    add_job("pdd_import", "failed", {"stage": "login"})
    admin.post("/api/pdd-login")
    Screen(monkeypatch, [QR1, "in"], checked="login")
    serve(server)
    assert all_jobs("pdd_qr_login")[0].status == "failed" and len(all_jobs("pdd_import")) == 1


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
        return agent.AsideRun(0, json.dumps({"run": {"content": [{"type": "text", "text": json.dumps(out)}]}}), "")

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
            out = {"stage": step, "pressed": True}
        else:
            view = admin.post("/api/pdd-login").json()  # 관리자가 그사이 [QR 보기]를 눌러도
            r = admin.get("/api/pdd-login/image")
            shown.append((view["state"], view["for_pick"], r.content if r.status_code == 200 else None))
            out = {"stage": "check", **views.pop(0)}
        return agent.AsideRun(0, json.dumps({"run": {"content": [{"type": "text", "text": json.dumps(out)}]}}), "")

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
    for text in ("二维码3分钟后失效", "请在二维码过期前扫码"):  # 안내 글을 만료로 보지 않는다
        assert not re.search(page["expired_words"], text, re.I)
    assert re.search(page["expired_words"], "二维码已失效", re.I)
