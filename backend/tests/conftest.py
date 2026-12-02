"""테스트 공통. DB는 임시 폴더의 SQLite 파일이고, 테스트마다 표를 비운다."""

import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="import-auto-test-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["SESSION_SECRET"] = "test-secret-" + "x" * 32
os.environ["AGENT_TOKEN"] = "test-agent-token"
# 이 PC의 .env 값(알림 키, Cloudflare 설정 등)이 테스트에 섞이지 않게 비운다
for _key in ("VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY", "PUBLIC_URL"):
    os.environ[_key] = ""
os.environ["TRUST_CF_CONNECTING_IP"] = "false"
os.environ["COOKIE_SECURE"] = "false"
os.environ["SCHEDULE_ENABLED"] = "false"
os.environ["SCHEDULE_STATE"] = ""  # 테스트는 돈 시각을 파일에 남기지 않는다(필요한 테스트만 reset_for_tests(path))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import auth, users  # noqa: E402
from app.db import Base, SessionLocal, engine, init_db  # noqa: E402
from app.main import app  # noqa: E402

init_db()

PASSWORD = "password-1234"


@pytest.fixture(autouse=True)
def clean_db():
    with engine.begin() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            conn.execute(table.delete())
    auth.reset_failures()
    yield


@pytest.fixture
def db():
    with SessionLocal() as session:
        yield session


def make_user(username: str = "mom", is_admin: bool = False):
    with SessionLocal() as session:
        return users.create_user(session, username, PASSWORD, display_name=username, is_admin=is_admin)


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def login(client: TestClient, username: str) -> TestClient:
    r = client.post("/api/login", json={"username": username, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return client


@pytest.fixture
def user():
    return make_user("mom", is_admin=False)


@pytest.fixture
def logged_in(client, user):
    """'mom' 계정으로 로그인한 클라이언트."""
    return login(client, "mom")
