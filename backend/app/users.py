"""계정과 비밀번호. 계정은 서버에서 명령으로 만든다.

    python -m app.users create --username mom --display-name 엄마 [--admin]
    python -m app.users passwd --username mom
    python -m app.users rename --username <옛 아이디> --new-username <새 아이디> [--display-name <이름>]

비밀번호는 명령이 직접 묻는다(명령줄·로그에 남기지 않는다).
"""

import argparse
import getpass
import hashlib
import hmac
import secrets
import sys

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models

_N, _R, _P = 2**14, 8, 1
_DUMMY_HASH: str | None = None
MIN_PASSWORD = 1  # 길이 제한 없음(2026-11-29 사용자), 빈 값만 막는다
NAME_MAX = 50  # DB 칸(models.User)과 로그인 화면 입력칸의 길이. auth.USERNAME_MAX(서버가 받는 길이)보다 짧다
TAKEN = "이미 있는 아이디예요"


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_N}${_R}${_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_hex, digest_hex = stored.split("$")
        if scheme != "scrypt":
            raise ValueError
        n, r, p = int(n), int(r), int(p)
        salt, expected = bytes.fromhex(salt_hex), bytes.fromhex(digest_hex)
        if not (2 <= n <= 2**20 and 1 <= r <= 32 and 1 <= p <= 16 and expected):
            raise ValueError
    except ValueError:
        dummy_verify(password)
        return False
    actual = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=len(expected))
    return hmac.compare_digest(actual, expected)


def dummy_verify(password: str) -> None:
    """없는 아이디로 로그인할 때도 같은 시간을 쓰게 한다."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password(secrets.token_hex(8))
    _, n, r, p, salt_hex, digest_hex = _DUMMY_HASH.split("$")
    hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=int(n), r=int(r), p=int(p), dklen=32)


def count_users(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(models.User)) or 0


def clean_username(username: str) -> str:
    """저장하고 찾을 때 쓰는 모양. 로그인(auth.login)도 똑같이 다듬는다."""
    username = username.strip().lower()
    if not username:
        raise ValueError("아이디가 비어 있어요")
    return username


def _find(session: Session, username: str) -> models.User | None:
    return session.scalar(select(models.User).where(models.User.username == username))


def create_user(session: Session, username: str, password: str, display_name: str = "", is_admin: bool = False):
    username = clean_username(username)
    if len(password) < MIN_PASSWORD:
        raise ValueError("비밀번호를 적어 주세요")
    if _find(session, username):
        raise ValueError(TAKEN)
    user = models.User(
        username=username,
        display_name=display_name or username,
        password_hash=hash_password(password),
        is_admin=is_admin,
    )
    session.add(user)
    session.commit()
    return user


def rename_user(session: Session, username: str, new_username: str, display_name: str = "") -> models.User:
    """아이디만 바꾼다. 쿠키와 주문·알림 기기는 users.id로 이어져 그대로다. 안 되면 ValueError(아무것도 안 바뀜)."""
    old, new, display_name = clean_username(username), clean_username(new_username), display_name.strip()
    user = _find(session, old)
    if not user:
        raise ValueError("그런 아이디가 없어요")
    if new == old:
        raise ValueError("지금과 같은 아이디예요")
    if len(new) > NAME_MAX:
        raise ValueError(f"아이디가 너무 길어요({NAME_MAX}자까지)")
    if len(display_name) > NAME_MAX:
        raise ValueError(f"표시 이름이 너무 길어요({NAME_MAX}자까지)")
    if _find(session, new):  # 사용 중지 계정도 센다
        raise ValueError(TAKEN)
    if display_name:
        user.display_name = display_name
    elif user.display_name == old:  # 만들 때 이름을 안 적은 계정. 두면 옛 아이디가 화면과 알림에 남는다
        user.display_name = new
    user.username = new
    try:
        session.commit()
    except IntegrityError as e:  # 확인한 뒤 저장하기 전에 같은 아이디가 생김
        session.rollback()
        raise ValueError(TAKEN) from e
    return user


def _ask_password() -> str:
    first = getpass.getpass("비밀번호: ")
    if first != getpass.getpass("한 번 더: "):
        raise SystemExit("비밀번호가 서로 달라요")
    return first


def main(argv: list[str] | None = None) -> None:
    from app.db import SessionLocal, init_db

    parser = argparse.ArgumentParser(prog="python -m app.users")
    sub = parser.add_subparsers(dest="cmd", required=True)
    create = sub.add_parser("create")
    create.add_argument("--username", required=True)
    create.add_argument("--display-name", default="")
    create.add_argument("--admin", action="store_true")
    passwd = sub.add_parser("passwd")
    passwd.add_argument("--username", required=True)
    prof = sub.add_parser("set-profile", help="이 계정의 Aside 브라우저 프로필 id(aside host profiles로 확인)")
    prof.add_argument("--username", required=True)
    prof.add_argument("--profile", required=True, help="빈 값이면 지운다")
    rename = sub.add_parser("rename", help="있는 계정의 아이디만 바꾼다(주문·비밀번호·로그인한 기기는 그대로)")
    rename.add_argument("--username", required=True, help="지금 아이디")
    rename.add_argument("--new-username", required=True, help="새 아이디")
    rename.add_argument("--display-name", default="", help="안 적으면 그대로 둔다(옛 아이디와 같으면 새 아이디로)")
    args = parser.parse_args(argv)

    init_db()
    with SessionLocal() as session:
        if args.cmd == "create":
            try:
                user = create_user(session, args.username, _ask_password(), args.display_name, args.admin)
            except ValueError as e:
                raise SystemExit(str(e)) from e
            print(f"만들었어요: {user.username}")
        elif args.cmd == "rename":
            try:
                rename_user(session, args.username, args.new_username, args.display_name)
            except ValueError as e:
                raise SystemExit(str(e)) from e
            # 아이디는 찍지 않는다(화면·기록에 남지 않게)
            print("아이디를 바꿨어요. 다음 로그인부터 새 아이디를 쓰세요. 이미 로그인한 기기는 그대로예요")
        elif args.cmd == "set-profile":
            user = session.scalar(select(models.User).where(models.User.username == args.username.strip().lower()))
            if not user:
                raise SystemExit("그런 아이디가 없어요")
            user.aside_profile = args.profile.strip()
            session.commit()
            print("Aside 프로필을 정했어요" if user.aside_profile else "Aside 프로필을 지웠어요")
        else:
            user = session.scalar(select(models.User).where(models.User.username == args.username.strip().lower()))
            if not user:
                raise SystemExit("그런 아이디가 없어요")
            password = _ask_password()
            if len(password) < MIN_PASSWORD:
                raise SystemExit("비밀번호를 적어 주세요")
            user.password_hash = hash_password(password)
            session.commit()
            print("바꿨어요")


if __name__ == "__main__":
    sys.exit(main())
