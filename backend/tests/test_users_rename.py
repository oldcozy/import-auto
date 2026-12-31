"""아이디 바꾸기 명령(python -m app.users rename)."""

import pytest
from sqlalchemy import select

from app import models, users
from app.db import SessionLocal
from tests.conftest import PASSWORD, login, make_user

OLD, NEW = "old-name", "new-name"


def rename(old=OLD, new=NEW, *more):
    users.main(["rename", "--username", old, "--new-username", new, *more])


def rows() -> list[dict]:
    """계정 표 전체(비밀번호 해시·권한·프로필·사용 중지까지)."""
    with SessionLocal() as session:
        return [dict(r) for r in session.execute(select(models.User.__table__).order_by(models.User.id)).mappings()]


def try_login(client, username):
    return client.post("/api/login", json={"username": username, "password": PASSWORD}).status_code


def test_old_cookie_stays_and_only_new_name_logs_in(client):
    user = make_user(OLD)
    login(client, OLD)
    rename()
    me = client.get("/api/me")
    assert me.status_code == 200
    assert (me.json()["id"], me.json()["username"]) == (user.id, NEW)
    client.cookies.clear()
    assert try_login(client, OLD) == 401
    assert try_login(client, NEW) == 200


def test_names_are_trimmed_and_lowered(client):
    make_user(OLD)
    rename("  OLD-Name ", "  New-NAME  ")
    assert rows()[0]["username"] == NEW
    assert try_login(client, NEW) == 200


def test_everything_else_stays(db):
    user = make_user(OLD, is_admin=True)
    other = make_user("other")
    row = db.get(models.User, user.id)
    row.aside_profile, row.active, row.display_name = "profile-1", False, "이름"
    db.add(models.Order(owner_id=user.id, pdd_order_no="ORDER-1"))
    db.add(models.PushSubscription(user_id=user.id, endpoint="https://push.example/1", p256dh="k", auth="a"))
    db.commit()
    before = rows()
    rename()
    assert rows() == [{**before[0], "username": NEW}, before[1]]
    assert before[1]["id"] == other.id
    db.expire_all()
    assert db.scalars(select(models.Order.owner_id)).all() == [user.id]
    assert db.scalars(select(models.PushSubscription.user_id)).all() == [user.id]


@pytest.mark.parametrize(
    ("display", "more", "expected"),
    [
        ("이름", [], "이름"),  # 안 적으면 그대로
        (OLD, [], NEW),  # 옛 아이디와 같으면 함께
        (OLD, ["--display-name", "새 이름"], "새 이름"),
        ("이름", ["--display-name", "새 이름"], "새 이름"),
        ("이름", ["--display-name", "  "], "이름"),  # 빈 이름은 안 적은 것과 같다
    ],
)
def test_display_name(db, display, more, expected):
    db.get(models.User, make_user(OLD).id).display_name = display
    db.commit()
    rename(OLD, NEW, *more)
    assert (rows()[0]["username"], rows()[0]["display_name"]) == (NEW, expected)


@pytest.mark.parametrize(
    ("old", "new", "more", "why"),
    [
        ("nobody", NEW, [], "그런 아이디가 없어요"),
        (OLD, "taken", [], "이미 있는 아이디예요"),
        (OLD, " STOPPED ", [], "이미 있는 아이디예요"),  # 사용 중지 계정
        (OLD, " Old-Name ", [], "지금과 같은 아이디예요"),
        (OLD, "n" * 51, [], "아이디가 너무 길어요"),
        (OLD, "   ", [], "아이디가 비어 있어요"),
        (OLD, NEW, ["--display-name", "이" * 51], "표시 이름이 너무 길어요"),
    ],
)
def test_refused_changes_nothing(db, capsys, old, new, more, why):
    make_user(OLD)
    make_user("taken")
    db.get(models.User, make_user("stopped").id).active = False
    db.commit()
    before = rows()
    with pytest.raises(SystemExit, match=why) as stop:
        rename(old, new, *(more or ["--display-name", "새 이름"]))
    # 글이 담긴 SystemExit은 그 글을 stderr에 찍고 1로 끝난다
    assert isinstance(stop.value.code, str)
    assert not [name for name in (old, new) if name.strip() and name.strip() in stop.value.code]
    assert capsys.readouterr().out == ""
    assert rows() == before


def test_longest_name_can_log_in(client):
    make_user(OLD)
    rename(OLD, "n" * 50)
    assert try_login(client, "n" * 50) == 200


def test_name_limit_fits_login_and_db():
    from app.auth import USERNAME_MAX

    columns = models.User.__table__.c
    assert users.NAME_MAX == columns.username.type.length == columns.display_name.type.length
    assert users.NAME_MAX <= USERNAME_MAX


def test_same_name_made_in_between(monkeypatch):
    """확인할 때는 없었는데 저장할 때는 있는 경우."""
    make_user(OLD)
    find = users._find

    def find_then_someone_takes_it(session, username):
        found = find(session, username)
        if username == NEW:
            session.rollback()  # SQLite에서 다른 연결이 쓸 수 있게 읽기를 놓는다
            monkeypatch.setattr(users, "_find", find)
            make_user(NEW)
        return found

    monkeypatch.setattr(users, "_find", find_then_someone_takes_it)
    with pytest.raises(SystemExit, match="이미 있는 아이디예요"):
        rename()
    assert [(r["username"], r["display_name"]) for r in rows()] == [(OLD, OLD), (NEW, NEW)]


def test_printed_text_has_no_names(capsys):
    make_user(OLD)
    rename()
    out = "".join(capsys.readouterr())
    assert "아이디를 바꿨어요" in out
    assert OLD not in out and NEW not in out
