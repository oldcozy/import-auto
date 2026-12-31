"""로그인과 서명 쿠키, 현재 사용자. 인증 판단은 백엔드에서만 한다(프런트 proxy.ts는 /api/session만 묻는다).

쿠키: "v1.<user id>.<만료>.<난수>.<서명>". 서명 키는 SESSION_SECRET과 그 계정의 비밀번호 해시로 만들므로
비밀번호를 바꾸면 그 계정의 기존 세션이 모두 무효가 된다. 사용 중지 계정은 막는다.
계정이 하나도 없으면 모든 API를 막고 setup_required를 알린다(python -m app.users create).

로그인 시도 제한은 둘이고 따로 센다.
- 접속 주소+아이디: 1분에 5번 틀리면 잠깐 429.
- 아이디: 주소와 상관없이 센다. 잠그지 않고, 최근에 여러 번 틀린 아이디는 확인 전에 최대 NAME_DELAY_MAX초 기다리게 한다.
  맞는 비밀번호도 똑같이 기다리므로 이 값이 곧 주인이 더 기다리는 가장 긴 시간이다. 길게 잡지 않는다.
이미 로그인한 기기(쿠키)는 어느 쪽과도 상관없다.
"""

import asyncio
import hashlib
import hmac
import random
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from threading import Lock

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models, users
from app.config import get_settings
from app.db import get_session

COOKIE_NAME = "import_auto_session"
COOKIE_VERSION = "v1"
FAILURE_LIMIT = 5
FAILURE_WINDOW = 60
NAME_FREE = 5  # 이만큼 틀릴 때까지는 기다리지 않는다
NAME_WINDOW = 15 * 60
NAME_DELAY_MAX = 3  # 초
NAME_WAITING = 10  # 한 아이디로 한꺼번에 기다릴 수 있는 요청 수
FAILURE_SLOTS = 8192
USERNAME_MAX = 200  # 화면은 50자까지
PASSWORD_MAX = 4096  # 계정 명령이 터미널에서 받을 수 있는 가장 긴 줄보다 길다(app/users.py에는 길이 제한이 없다)

router = APIRouter(prefix="/api")

SETUP_MESSAGE = "아직 계정이 없어요. 서버에서 python -m app.users create --username <아이디> --admin 으로 만들어 주세요"
SECRET_MESSAGE = "서버의 SESSION_SECRET을 32바이트 이상으로 설정해야 로그인할 수 있어요"


def client_ip(request: Request) -> str:
    """로그인 제한에 쓸 접속자. Cloudflare Tunnel 뒤에서는 Cf-Connecting-Ip(설정으로 켤 때만)."""
    cf = request.headers.get("cf-connecting-ip", "").strip()
    if get_settings().trust_cf_connecting_ip and cf:
        return cf[:64]
    return request.client.host if request.client else "-"


class Failures:
    """틀린 시각 기록. 열쇠를 정해진 수의 칸에 나눠 담아서 아무리 많은 열쇠가 와도 기록이 더 늘지 않고,
    자리가 모자라 남의 기록을 지우는 일도 없다(칸이 겹치면 함께 센다). 때가 지난 기록은 지운다."""

    def __init__(self, window: float, keep: int):
        self.window, self.keep = window, keep
        self.slots: dict[int, list[float]] = {}
        self._swept = time.monotonic()
        self._lock = Lock()

    def _recent(self, slot: int, now: float) -> list[float]:
        return [t for t in self.slots.get(slot, ()) if now - t <= self.window]

    def count(self, key: str) -> int:
        with self._lock:
            return len(self._recent(slot_of(key), time.monotonic()))

    def add(self, key: str) -> None:
        with self._lock:
            now, slot = time.monotonic(), slot_of(key)
            self.slots[slot] = [*self._recent(slot, now), now][-self.keep :]
            if now - self._swept > self.window:
                self._swept = now
                self.slots = {s: kept for s in self.slots if (kept := self._recent(s, now))}

    def clear(self) -> None:
        with self._lock:
            self.slots.clear()


def slot_of(key: str) -> int:
    return hash(key) % FAILURE_SLOTS  # 글자 해시는 서버를 켤 때마다 달라진다


_by_address = Failures(FAILURE_WINDOW, FAILURE_LIMIT)
_by_name = Failures(NAME_WINDOW, NAME_FREE + NAME_DELAY_MAX)
_waiting: dict[int, list[object]] = {}  # 아이디 칸마다 기다리는 요청(이벤트 루프에서만 만진다)
# 비밀번호 확인은 무거워서 따로 둔 스레드로만 한다. 로그인이 몰려도 다른 화면이 쓰는 스레드는 그대로다
_checkers = ThreadPoolExecutor(max_workers=4, thread_name_prefix="login")


def reset_failures() -> None:
    _by_address.clear()
    _by_name.clear()
    _waiting.clear()


def _too_many(retry_after: int) -> HTTPException:
    return HTTPException(429, "잠시 후 다시 시도해 주세요", headers={"Retry-After": str(retry_after)})


@asynccontextmanager
async def _turn(username: str):
    """최근에 여러 번 틀린 아이디면 잠깐 기다렸다가 확인하게 한다. 아직 확인 중인 요청도 틀린 것처럼 센다.
    있는 아이디인지는 보지 않는다(기다리는 시간으로 드러나지 않게)."""
    slot = slot_of(username)
    line = _waiting.setdefault(slot, [])
    delay = max(0, min(NAME_DELAY_MAX, _by_name.count(username) + len(line) - NAME_FREE + 1))
    if len(line) >= NAME_WAITING:
        # 먼저 온 쪽이 자리를 다 차지하지 못하게 아무나 하나를 뺀다. 빠진 요청도 제 시간을 다 기다린 뒤에 답한다
        line.pop(random.randrange(len(line)))
    ticket = object()
    line.append(ticket)
    try:
        await asyncio.sleep(delay)
        if ticket not in line:
            raise _too_many(NAME_DELAY_MAX)
        yield
    finally:
        if ticket in line:
            line.remove(ticket)
        if not line and _waiting.get(slot) is line:
            del _waiting[slot]


def _secret_ok() -> bool:
    return len(get_settings().session_secret.encode()) >= 32


def _signature(user: models.User, payload: str) -> str:
    key = hmac.digest(get_settings().session_secret.encode(), b"user-session:" + user.password_hash.encode(), "sha256")
    return hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()


def create_session(user: models.User) -> str:
    expires = int(time.time()) + get_settings().session_days * 86400
    payload = f"{COOKIE_VERSION}.{user.id}.{expires}.{secrets.token_hex(16)}"
    return f"{payload}.{_signature(user, payload)}"


def user_from_cookie(session: Session, token: str | None) -> models.User | None:
    if not token or len(token) > 300 or not _secret_ok():
        return None
    parts = token.split(".")
    if len(parts) != 5 or parts[0] != COOKIE_VERSION or not parts[1].isdigit() or not parts[2].isdigit():
        return None
    if int(parts[2]) < time.time():
        return None
    user = session.get(models.User, int(parts[1]))
    if not user or not user.active:
        return None
    payload = ".".join(parts[:4])
    if not hmac.compare_digest(_signature(user, payload), parts[4]):
        return None
    return user


def current_user(request: Request, session: Session = Depends(get_session)) -> models.User:
    """로그인한 사용자. 모든 기능 API는 이것으로 막는다."""
    user = user_from_cookie(session, request.cookies.get(COOKIE_NAME))
    if user:
        return user
    if users.count_users(session) == 0:
        raise HTTPException(503, SETUP_MESSAGE)
    raise HTTPException(401, "로그인해 주세요")


def require_admin(user: models.User = Depends(current_user)) -> models.User:
    if not user.is_admin:
        raise HTTPException(403, "관리자만 할 수 있어요")
    return user


class LoginIn(BaseModel):
    username: str = Field(max_length=USERNAME_MAX)
    password: str = Field(max_length=PASSWORD_MAX)


def _user_out(user: models.User) -> dict:
    return {"id": user.id, "username": user.username, "display_name": user.display_name, "is_admin": user.is_admin}


@router.get("/session")
def get_session_state(request: Request, session: Session = Depends(get_session)) -> dict:
    user = user_from_cookie(session, request.cookies.get(COOKIE_NAME))
    return {
        "authenticated": user is not None,
        "setup_required": user is None and users.count_users(session) == 0,
        "user": _user_out(user) if user else None,
    }


def _check_login(session: Session, username: str, password: str, address_key: str) -> models.User:
    if users.count_users(session) == 0:
        raise HTTPException(503, SETUP_MESSAGE)
    user = session.scalar(select(models.User).where(models.User.username == username))
    # 없는 아이디나 사용 중지 계정도 같은 시간이 걸리게 확인은 늘 한 번 한다
    if user is None:
        users.dummy_verify(password)
    matched = user is not None and users.verify_password(password, user.password_hash)
    if not matched or not user.active:
        _by_address.add(address_key)
        _by_name.add(username)
        raise HTTPException(401, "아이디나 비밀번호가 맞지 않아요")
    return user


@router.post("/login")
async def login(
    body: LoginIn, request: Request, response: Response, session: Session = Depends(get_session)
) -> dict:
    # async인 까닭: 기다리는 동안 서버 스레드를 붙잡지 않는다. DB와 비밀번호 확인은 _checkers 스레드에서 한다
    if not _secret_ok():
        raise HTTPException(503, SECRET_MESSAGE)
    username = body.username.strip().lower()
    address_key = f"{client_ip(request)}|{username}"
    if _by_address.count(address_key) >= FAILURE_LIMIT:
        raise _too_many(FAILURE_WINDOW)
    async with _turn(username):
        user = await asyncio.get_running_loop().run_in_executor(
            _checkers, _check_login, session, username, body.password, address_key
        )
    settings = get_settings()
    response.set_cookie(
        COOKIE_NAME,
        create_session(user),
        max_age=settings.session_days * 86400,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )
    return {"user": _user_out(user)}


@router.post("/logout")
def logout(response: Response) -> dict:
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True}


@router.get("/me")
def me(user: models.User = Depends(current_user)) -> dict:
    return _user_out(user)
