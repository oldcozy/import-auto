"""로그인 시도 제한, 요청 거르기, 관리자용 설정, 로그인 뒤 돌아갈 주소."""

import asyncio
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import httpx
import pytest

from app import auth, models, users
from app.config import get_settings
from app.main import app
from tests.conftest import PASSWORD, login, make_user

AGENT = {"Authorization": "Bearer test-agent-token"}


def attempt(client, username="mom", password="wrong", address=None):
    headers = {"Cf-Connecting-Ip": address} if address else {}
    return client.post("/api/login", json={"username": username, "password": password}, headers=headers)


@pytest.fixture
def by_visitor(monkeypatch):
    """접속자마다 주소가 다르게 보이는 운영 설정."""
    monkeypatch.setattr(get_settings(), "trust_cf_connecting_ip", True)


@pytest.fixture
def waits(monkeypatch):
    """로그인이 기다린 시간(실제로는 기다리지 않는다)."""
    seen = []
    real = asyncio.sleep

    async def fake(seconds, *args):
        seen.append(seconds)
        await real(0)

    monkeypatch.setattr(asyncio, "sleep", fake)
    return seen


# ---------------------------------------------------------------- 시도 제한


def test_name_limit_counts_every_address(client, user, by_visitor, waits):
    for i in range(20):
        assert attempt(client, address=f"192.0.2.{i}").status_code == 401
    assert waits[:5] == [0] * 5
    assert waits[5:9] == [1, 2, 3, 3] and max(waits) == auth.NAME_DELAY_MAX


def test_owner_gets_in_after_many_failures(client, user, by_visitor, waits):
    for i in range(50):
        attempt(client, address=f"192.0.2.{i}")
    waits.clear()
    assert attempt(client, password=PASSWORD, address="198.51.100.1").status_code == 200
    assert waits == [auth.NAME_DELAY_MAX] and auth.NAME_DELAY_MAX <= 3
    # 다른 아이디는 기다리지 않는다
    make_user("son")
    waits.clear()
    assert attempt(client, "son", PASSWORD, "198.51.100.1").status_code == 200
    assert waits == [0]


def test_missing_and_stopped_accounts_look_the_same(client, user, db, by_visitor, waits, monkeypatch):
    stopped = make_user("old")
    db.get(models.User, stopped.id).active = False
    db.commit()
    checks = []
    real = users.hashlib.scrypt
    users.dummy_verify("x")  # 견줄 값은 처음 한 번만 만든다
    monkeypatch.setattr(users.hashlib, "scrypt", lambda *a, **k: checks.append(1) or real(*a, **k))
    seen = {}
    for name in ("mom", "old", "nobody"):
        waits.clear()
        checks.clear()
        answers = [attempt(client, name, address=f"192.0.2.{i}") for i in range(8)]
        seen[name] = ([(r.status_code, r.text) for r in answers], list(waits), len(checks))
    assert seen["mom"] == seen["old"] == seen["nobody"]
    assert seen["mom"][2] == 8


async def _with_client(work):
    transport = httpx.ASGITransport(app=app, client=("192.0.2.200", 1))
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
        return await work(c)


def test_waiting_logins_do_not_hold_up_other_screens(client, logged_in, by_visitor, monkeypatch):
    monkeypatch.setattr(auth, "NAME_DELAY_MAX", 1.5)
    cookies = dict(logged_in.cookies)
    for _ in range(8):
        auth._by_name.add("mom")

    async def work(c):
        waiting = [
            asyncio.create_task(
                c.post("/api/login", json={"username": "mom", "password": "x"}, headers={"Cf-Connecting-Ip": f"ip-{i}"})
            )
            for i in range(60)  # 서버 스레드(40개)보다 많이
        ]
        await asyncio.sleep(0.2)
        start = time.monotonic()
        r = await c.get("/api/me", headers={"Cookie": "; ".join(f"{k}={v}" for k, v in cookies.items())})
        took = time.monotonic() - start
        still = sum(not t.done() for t in waiting)
        return r.status_code, took, still, [r.status_code for r in await asyncio.gather(*waiting)]

    status, took, still, codes = asyncio.run(_with_client(work))
    assert status == 200 and still == 60 and took < 1
    # 한꺼번에 보내도 비밀번호를 맞춰 보는 것은 정한 수까지만
    assert codes.count(401) == auth.NAME_WAITING and codes.count(429) == 60 - auth.NAME_WAITING
    assert auth._waiting == {}


# ---------------------------------------------------------------- 크기와 기록


def test_login_input_has_length_limits(client, user):
    assert attempt(client, "m" * (auth.USERNAME_MAX + 1)).status_code == 422
    assert attempt(client, password="p" * (auth.PASSWORD_MAX + 1)).status_code == 422


def test_long_password_still_works(client, db):
    # 터미널이 한 줄로 받는 가장 긴 비밀번호(4095바이트). 글자가 \uXXXX로 늘어나도 본문 제한에 걸리지 않는다
    for name, password in (("a", "p" * 4095), ("b", "가" * 1365), ("c", "😀" * 1023)):
        users.create_user(db, name, password)
        assert attempt(client, name, password).status_code == 200
        body = json.dumps({"username": name, "password": password}, ensure_ascii=True)
        assert client.post("/api/login", content=body, headers={"Content-Type": "application/json"}).status_code == 200


def test_big_login_body_is_refused(client, user):
    def parts():
        for _ in range(200):
            yield b" " * 1024

    for content in (b" " * 200_000, parts()):
        r = client.post("/api/login", content=content, headers={"Content-Type": "application/json"})
        assert r.status_code == 413 and isinstance(r.json()["detail"], str)


def test_records_stay_bounded_and_limit_holds_when_full(client, user, by_visitor, waits, monkeypatch):
    monkeypatch.setattr(auth, "FAILURE_SLOTS", 4)
    for i in range(6):
        attempt(client, address=f"192.0.2.{i}")
    for i in range(40):
        attempt(client, f"other-{i}", address=f"198.51.100.{i}")
    for records in (auth._by_address, auth._by_name):
        assert len(records.slots) <= 4
        assert all(len(times) <= records.keep for times in records.slots.values())
    waits.clear()
    attempt(client, address="203.0.113.1")
    assert waits in ([auth.NAME_DELAY_MAX], [])  # 겹친 칸이면 주소 제한이 먼저 막는다
    assert auth._by_name.count("mom") >= 6


def test_old_records_are_removed(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(auth.time, "monotonic", lambda: now[0])
    records = auth.Failures(window=60, keep=5)
    for i in range(30):
        records.add(f"name-{i}")
    now[0] += 61
    assert records.count("name-1") == 0
    records.add("new")
    assert list(records.slots) == [auth.slot_of("new")]


# ---------------------------------------------------------------- 다른 곳에서 보낸 쓰기 요청

HERE = "https://app.example.test"


@pytest.mark.parametrize(
    "headers",
    [
        {"Sec-Fetch-Site": "same-site", "Origin": "https://other.example.test"},
        {"Sec-Fetch-Site": "cross-site", "Origin": "https://example.org"},
        {"Origin": "https://other.example.test", "X-Forwarded-Host": "app.example.test"},
        {"Origin": "http://other.example.test"},
    ],
)
def test_write_from_other_site_is_refused(client, user, headers):
    login(client, "mom")
    for method, path in (("POST", "/api/logout"), ("PUT", "/api/asap/settings"), ("PATCH", "/api/x"), ("DELETE", "/api/x")):
        r = client.request(method, path, headers=headers)
        assert r.status_code == 403 and isinstance(r.json()["detail"], str)
    assert client.get("/api/me", headers=headers).status_code == 200


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Sec-Fetch-Site": "same-origin", "Origin": HERE, "Host": "backend:8100"},
        {"Sec-Fetch-Site": "none"},
        {"Origin": HERE, "Host": "backend:8100", "X-Forwarded-Host": "app.example.test"},
        {"Origin": "http://localhost:3000", "Host": "localhost:8000", "X-Forwarded-Host": "localhost:3000"},
        {"Origin": "https://pc.tail0000.ts.net", "Host": "localhost:8000", "X-Forwarded-Host": "pc.tail0000.ts.net"},
        {"Origin": "http://testserver"},
        {"Origin": "null"},
    ],
)
def test_own_and_unknown_writes_pass(client, user, headers):
    login(client, "mom")
    assert client.put("/api/asap/settings", json={"phone": "010-0000-0000"}, headers=headers).status_code == 200


def test_public_address_is_ours(client, user, monkeypatch):
    monkeypatch.setattr(get_settings(), "public_url", HERE)
    login(client, "mom")
    headers = {"Origin": HERE, "X-Forwarded-Host": "frontend:3100"}
    assert client.put("/api/asap/settings", json={"phone": "010-0000-0000"}, headers=headers).status_code == 200


def test_agent_and_watchdog_pass(client, user):
    r = client.post("/api/agent/jobs/claim", json={"kinds": ["pdd_pick"]}, headers=AGENT)
    assert r.status_code == 200
    assert client.get("/api/agent/status.txt", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 200


# ---------------------------------------------------------------- 관리자용 설정


def test_pick_settings_are_saved_by_admin_only(logged_in):
    assert logged_in.put("/api/pdd/settings", json={"pick_criteria": "후기 많은 곳"}).status_code == 403
    assert logged_in.get("/api/pdd/settings").json()["pick_criteria"] == ""
    make_user("son", is_admin=True)
    login(logged_in, "son")
    r = logged_in.put("/api/pdd/settings", json={"pick_criteria": "후기 많은 곳"})
    assert r.status_code == 200 and r.json()["pick_criteria"] == "후기 많은 곳"


def test_only_admin_turns_on_auto_submit(logged_in, user, db):
    r = logged_in.put("/api/asap/settings", json={"auto_submit": True, "phone": "010-0000-0000"})
    assert r.status_code == 403
    saved = logged_in.get("/api/asap/settings").json()
    assert saved["auto_submit"] is False and saved["phone"] == ""
    # 신청 정보 저장과 끄기는 주인도 된다
    assert logged_in.put("/api/asap/settings", json={"phone": "010-0000-0000"}).status_code == 200
    db.get(models.AsapSettings, user.id).auto_submit = True
    db.commit()
    r = logged_in.put("/api/asap/settings", json={"auto_submit": False})
    assert r.status_code == 200 and r.json()["auto_submit"] is False


# ---------------------------------------------------------------- 로그인 뒤 돌아갈 주소(화면 코드)

NODE = shutil.which("node")
if not NODE and os.environ.get("CI"):
    raise RuntimeError("CI에는 Node가 있어야 해요(이 시험이 조용히 빠지지 않게)")
API_TS = Path(__file__).resolve().parents[2] / "frontend" / "lib" / "api.ts"


@pytest.mark.skipif(not NODE, reason="Node가 없어요")
def test_return_destination_stays_in_app():
    source = API_TS.read_text(encoding="utf-8")
    found = re.search(r"export function returnDestination\(next: string \| null\): string (\{.*?\n\})", source, re.S)
    assert found
    keep = ["/", "/orders", "/orders?tab=1&q=a%20b", "/pick#c-3", "/bundles/3?next=//x#top", "/orders?u=https://example.org/"]
    home = [
        None, "", "orders", "https://example.org/", "//example.org", "/\\example.org", "/\t/example.org", "/\n\\example.org",
        "\\\\example.org", "/login", "/login?next=/orders", "/./login", "javascript:alert(1)",
    ]
    script = f"""
      const window = {{ location: new URL("https://app.example.test/login?next=x") }};
      function returnDestination(next) {found.group(1)}
      const go = (next) => [returnDestination(next), new URL(returnDestination(next), window.location.href).origin];
      console.log(JSON.stringify({json.dumps(keep + home)}.map(go)));
    """
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    results = json.loads(out.stdout)
    assert results == [[k, HERE] for k in keep] + [["/", HERE]] * len(home)
