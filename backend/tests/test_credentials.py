"""로그인 정보 저장(scripts/credentials.py)과 등록 창(scripts/login_setup.py). Windows 자격 증명 관리자는 가짜로 바꿔 쓴다.

진짜 Windows에서 저장·읽기가 되는지와 창 모양은 여기서 알 수 없다(노트북에서 확인).
"""

import ctypes
import importlib.util
import json
import socket
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
SECRET_ID, SECRET_PW = "fake-mom-id", "가짜-secret-pw"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


credentials = _load("credentials")
LOGIN = credentials.Login(SECRET_ID, SECRET_PW)


class FakeVault:
    """advapi32의 Cred* 흉내. fail에 오류 번호를 넣으면 모든 부르기가 그 오류로 끝난다."""

    def __init__(self):
        self.rows = {}
        self.fail = 0
        self.error = 0
        self.freed = 0

    def _no(self, code):
        self.error = self.fail or code
        return 0

    def CredWriteW(self, cred_ref, flags):
        if self.fail:
            return self._no(0)
        c = cred_ref._obj
        self.rows[c.TargetName] = (c.Type, c.Persist, c.UserName, ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize))
        return 1

    def CredReadW(self, target, kind, flags, out_ref):
        if self.fail or target not in self.rows:
            return self._no(credentials.ERROR_NOT_FOUND)
        _, _, username, blob = self.rows[target]
        self.held = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
        self.cred = credentials.CREDENTIALW(
            UserName=username, CredentialBlobSize=len(blob),
            CredentialBlob=ctypes.cast(self.held, ctypes.POINTER(ctypes.c_ubyte)))
        out_ref._obj.contents = self.cred
        return 1

    def CredDeleteW(self, target, kind, flags):
        if self.fail or target not in self.rows:
            return self._no(credentials.ERROR_NOT_FOUND)
        del self.rows[target]
        return 1

    def CredFree(self, pointer):
        self.freed += 1


@pytest.fixture
def vault(monkeypatch):
    fake = FakeVault()
    monkeypatch.setattr(credentials, "_api", lambda: fake)
    monkeypatch.setattr(credentials, "_last_error", lambda: fake.error)
    return fake


@pytest.fixture
def setup(vault, monkeypatch):
    monkeypatch.setitem(sys.modules, "credentials", credentials)
    return _load("login_setup")


def test_write_read_delete(vault):
    assert credentials.read("asap") is None
    credentials.write("asap", SECRET_ID, SECRET_PW)
    assert list(vault.rows) == ["ruda/asap"]
    assert vault.rows["ruda/asap"][:2] == (credentials.CRED_TYPE_GENERIC, credentials.CRED_PERSIST_LOCAL_MACHINE)
    assert credentials.read("asap") == LOGIN and vault.freed == 1
    assert credentials.read("pdd") is None  # 서비스마다 따로
    credentials.write("asap", SECRET_ID, "new-pw")
    assert credentials.read("asap").password == "new-pw"
    assert credentials.delete("asap") is True and credentials.delete("asap") is False
    assert credentials.read("asap") is None


def test_blank_or_broken_value_is_not_a_login(vault):
    for pair in (("", "x"), ("x", "")):
        with pytest.raises(credentials.CredentialError):
            credentials.write("asap", *pair)
    vault.rows["ruda/asap"] = (1, 2, SECRET_ID, b"\x00\xd8\x01")  # 이 앱이 저장한 모양이 아님
    assert credentials.read("asap") is None


def test_errors_and_repr_never_show_values(vault):
    assert SECRET_ID not in repr(LOGIN) and SECRET_PW not in repr(LOGIN)
    vault.fail = 5
    for call in (lambda: credentials.write("asap", SECRET_ID, SECRET_PW), lambda: credentials.read("asap"),
                 lambda: credentials.delete("asap")):
        with pytest.raises(credentials.CredentialError) as e:
            call()
        assert "5" in str(e.value) and SECRET_PW not in str(e.value) and SECRET_ID not in str(e.value)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows가 아닐 때만")
def test_import_is_fine_but_use_fails_outside_windows():
    with pytest.raises(credentials.CredentialError):
        credentials.read("asap")


# ---------------------------------------------------------------- 건네는 문


def get(url: str):
    """(상태, 글). 문이 닫혔으면 (None, "")."""
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=5) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()
    except (urllib.error.URLError, ConnectionError):
        return None, ""


def test_door_gives_once_then_closes(capfd):
    with credentials.hand_over(LOGIN) as url:
        assert url.startswith("http://127.0.0.1:") and len(url.rsplit("/", 1)[1]) >= 40
        assert SECRET_ID not in url and SECRET_PW not in url
        base = url.rsplit("/", 1)[0]
        for wrong in ("/", "/x", "/%ff"):  # 틀린 주소에는 주지 않고, 맞는 주소는 그대로 남는다
            assert get(base + wrong) == (404, "")
        status, text = get(url)
        assert status == 200 and json.loads(text) == {"id": SECRET_ID, "pw": SECRET_PW}
        assert get(url) in ((404, ""), (None, ""))
        time.sleep(0.5)
        assert get(url) == (None, "")  # 받아 간 뒤에는 문 자체가 닫힌다
    assert capfd.readouterr() == ("", "")  # 접속 기록을 남기지 않는다


def test_door_gives_once_even_when_asked_at_the_same_time():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    ready = Barrier(20)

    def ask(url):
        ready.wait(timeout=5)
        return get(url)

    for _ in range(5):
        with credentials.hand_over(LOGIN) as url, ThreadPoolExecutor(20) as pool:
            answers = list(pool.map(ask, [url] * 20))
        assert [text for _, text in answers if text] == [json.dumps({"id": SECRET_ID, "pw": SECRET_PW})]


def test_door_closes_by_itself():
    with credentials.hand_over(LOGIN, seconds=0.2) as url:
        time.sleep(0.8)
        assert get(url) == (None, "")
    assert 30 < credentials.HANDOVER_SECONDS < 180  # 켠 직후 느린 노트북도 되게, repl 제한 시간(asap_jobs.py)보다는 짧게


def test_door_closes_when_work_ends_and_addresses_differ(capfd):
    urls = []
    for _ in range(2):
        with pytest.raises(RuntimeError), credentials.hand_over(LOGIN) as url:
            urls.append(url)
            with socket.create_connection(("127.0.0.1", int(url.split(":")[2].split("/")[0]))) as s:
                s.sendall(b"garbage\r\n\r\n")
            raise RuntimeError
    assert urls[0].rsplit("/", 1)[1] != urls[1].rsplit("/", 1)[1]
    assert [get(u) for u in urls] == [(None, "")] * 2
    assert capfd.readouterr() == ("", "")


# ---------------------------------------------------------------- 등록 창


def test_setup_saves_and_never_shows_password(setup, vault):
    assert setup.status_text() == setup.NOT_SAVED
    assert setup.save(" " + SECRET_ID + " ", SECRET_PW) == (True, setup.SAVED)
    assert credentials.read("asap") == LOGIN
    assert setup.status_text() == setup.SAVED == "저장돼 있어요"
    assert setup.remove() == setup.NOT_SAVED and vault.rows == {}
    assert setup.remove() == setup.NOT_SAVED  # 없는 것을 지워도 괜찮다


def test_setup_shows_errors_without_values(setup, vault):
    assert setup.save(SECRET_ID, "")[0] is False and vault.rows == {}
    vault.fail = 5
    saved, text = setup.save(SECRET_ID, SECRET_PW)
    assert saved is False and "저장하지 못했어요" in text and SECRET_PW not in text
    assert "못했어요" in setup.status_text() and "못했어요" in setup.remove()


def test_setup_takes_no_arguments_env_or_files():
    text = (SCRIPTS / "login_setup.py").read_text(encoding="utf-8")
    for word in ("argv", "argparse", "environ", "getenv", "open("):
        assert word not in text
    assert 'show="●"' in text


def test_setup_cmd_is_crlf_and_opens_the_window():
    raw = (SCRIPTS / "server" / "login_setup.cmd").read_bytes()
    assert raw.count(b"\n") == raw.count(b"\r\n") and b"python scripts\\login_setup.py\r\n" in raw
