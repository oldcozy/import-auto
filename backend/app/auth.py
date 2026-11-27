"""로그인과 서명 쿠키, 현재 사용자. 인증 판단은 백엔드에서만 한다(프런트 proxy.ts는 /api/session만 묻는다).

쿠키: "v1.<user id>.<만료>.<난수>.<서명>". 서명 키는 SESSION_SECRET과 그 계정의 비밀번호 해시로 만들므로
비밀번호를 바꾸면 그 계정의 기존 세션이 모두 무효가 된다. 사용 중지 계정은 막는다.
계정이 하나도 없으면 모든 API를 막고 setup_required를 알린다(python -m app.users create).
"""

import hashlib
import hmac
import secrets
import time
from collections import deque
from threading import Lock

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models, users
from app.config import get_settings
from app.db import get_session

COOKIE_NAME = "import_auto_session"
COOKIE_VERSION = "v1"
FAILURE_LIMIT = 5
FAILURE_WINDOW = 60
_failures: dict[str, deque[float]] = {}
_failure_lock = Lock()

router = APIRouter(prefix="/api")

SETUP_MESSAGE = "아직 계정이 없어요. 서버에서 python -m app.users create --username <아이디> --admin 으로 만들어 주세요"
SECRET_MESSAGE = "서버의 SESSION_SECRET을 32바이트 이상으로 설정해야 로그인할 수 있어요"


def client_ip(request: Request) -> str:
    """로그인 제한에 쓸 접속자. Cloudflare Tunnel 뒤에서는 Cf-Connecting-Ip(설정으로 켤 때만)."""
    cf = request.headers.get("cf-connecting-ip", "").strip()
    if get_settings().trust_cf_connecting_ip and cf:
        return cf[:64]
    return request.client.host if request.client else "-"


def reset_failures() -> None:
    with _failure_lock:
        _failures.clear()


def _check_failures(key: str) -> None:
    with _failure_lock:
        now = time.monotonic()
        q = _failures.setdefault(key, deque())
        while q and now - q[0] > FAILURE_WINDOW:
            q.popleft()
        if len(q) >= FAILURE_LIMIT:
            raise HTTPException(429, "잠시 후 다시 시도해 주세요", headers={"Retry-After": str(FAILURE_WINDOW)})


def _record_failure(key: str) -> None:
    with _failure_lock:
        _failures.setdefault(key, deque()).append(time.monotonic())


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
    username: str
    password: str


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


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, session: Session = Depends(get_session)) -> dict:
    if not _secret_ok():
        raise HTTPException(503, SECRET_MESSAGE)
    if users.count_users(session) == 0:
        raise HTTPException(503, SETUP_MESSAGE)
    username = body.username.strip().lower()
    key = f"{client_ip(request)}|{username}"
    _check_failures(key)
    user = session.scalar(select(models.User).where(models.User.username == username))
    if user is None:
        users.dummy_verify(body.password)
    if user is None or not user.active or not users.verify_password(body.password, user.password_hash):
        _record_failure(key)
        raise HTTPException(401, "아이디나 비밀번호가 맞지 않아요")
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
