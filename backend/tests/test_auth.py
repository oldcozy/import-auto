from tests.conftest import PASSWORD, login, make_user


def test_setup_required_when_no_users(client):
    assert client.get("/api/session").json()["setup_required"] is True
    assert client.get("/api/me").status_code == 503
    assert client.post("/api/login", json={"username": "a", "password": "b"}).status_code == 503


def test_login_and_logout(client, user):
    assert client.get("/api/me").status_code == 401
    login(client, "mom")
    assert client.get("/api/me").json()["username"] == "mom"
    s = client.get("/api/session").json()
    assert s["authenticated"] is True and s["user"]["display_name"] == "mom"
    client.post("/api/logout")
    assert client.get("/api/me").status_code == 401


def test_wrong_password_and_rate_limit(client, user):
    for _ in range(5):
        r = client.post("/api/login", json={"username": "mom", "password": "nope-nope"})
        assert r.status_code == 401
    r = client.post("/api/login", json={"username": "mom", "password": PASSWORD})
    assert r.status_code == 429


def test_password_change_invalidates_cookie(client, user, db):
    from app import models, users

    login(client, "mom")
    u = db.get(models.User, user.id)
    u.password_hash = users.hash_password("another-pass-1")
    db.commit()
    assert client.get("/api/me").status_code == 401


def test_inactive_user_blocked(client, user, db):
    from app import models

    login(client, "mom")
    u = db.get(models.User, user.id)
    u.active = False
    db.commit()
    assert client.get("/api/me").status_code == 401


def test_tampered_cookie(client, user):
    from app.auth import COOKIE_NAME

    login(client, "mom")
    token = client.cookies.get(COOKIE_NAME)
    client.cookies.set(COOKIE_NAME, token[:-1] + ("0" if token[-1] != "0" else "1"))
    assert client.get("/api/me").status_code == 401


def test_second_account(client):
    make_user("mom")
    make_user("son", is_admin=True)
    login(client, "son")
    assert client.get("/api/me").json()["is_admin"] is True
