"""서비스 로그인 정보를 이 PC의 Windows 자격 증명 관리자에 두고 쓰기(이슈 #9). Python 3.12 표준 라이브러리만 쓴다.

    write("asap", "아이디", "비밀번호")   # 등록 창(scripts/login_setup.py)만 부른다
    login = read("asap")                   # Login 또는 None(저장된 것 없음)
    with hand_over(login) as url: ...      # repl 코드가 url에서 한 번만 받아 간다

- 연결기가 도는 Windows 사용자의 것이고, 이 PC에만 남는다(CRED_PERSIST_LOCAL_MACHINE). 이름은 'ruda/<서비스>'.
- 값은 파일·환경 변수·명령 인자·기록에 두지 않는다. 오류 글에는 Windows 오류 번호만 적는다.
- Windows가 아니어도 import는 된다. 읽고 쓰면 CredentialError가 난다.
"""

import contextlib
import ctypes
import hmac
import http.server
import json
import secrets
import socket
import socketserver
import threading
import time
from collections.abc import Iterator
from ctypes import wintypes
from dataclasses import dataclass, field

TARGET_PREFIX = "ruda/"
CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2  # 이 PC에만(다른 PC로 옮겨 가지 않음)
ERROR_NOT_FOUND = 1168
HANDOVER_SECONDS = 90  # Aside를 띄우고 로그인 화면을 여는 시간까지. repl 제한 시간(asap_jobs.py)보다 짧게


class CredentialError(Exception):
    """저장소를 쓰지 못함. 글에 값을 넣지 않는다."""


@dataclass(frozen=True)
class Login:
    username: str = field(repr=False)
    password: str = field(repr=False)


class CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


def _api():
    """advapi32의 Cred* 함수들. Windows가 아니면 CredentialError."""
    if not hasattr(ctypes, "WinDLL"):
        raise CredentialError("Windows에서만 쓸 수 있어요")
    api = ctypes.WinDLL("advapi32", use_last_error=True)
    api.CredReadW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(CREDENTIALW))]
    api.CredReadW.restype = wintypes.BOOL
    api.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIALW), wintypes.DWORD]
    api.CredWriteW.restype = wintypes.BOOL
    api.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    api.CredDeleteW.restype = wintypes.BOOL
    api.CredFree.argtypes = [ctypes.c_void_p]
    api.CredFree.restype = None
    return api


def _last_error() -> int:
    return ctypes.get_last_error()


def _target(service: str) -> str:
    return TARGET_PREFIX + service


def read(service: str) -> Login | None:
    api = _api()
    found = ctypes.POINTER(CREDENTIALW)()
    if not api.CredReadW(_target(service), CRED_TYPE_GENERIC, 0, ctypes.byref(found)):
        code = _last_error()
        if code == ERROR_NOT_FOUND:
            return None
        raise CredentialError(f"저장된 로그인 정보를 읽지 못했어요(Windows 오류 {code})")
    try:
        cred = found.contents
        blob = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize) if cred.CredentialBlobSize else b""
        username = cred.UserName or ""
    finally:
        api.CredFree(found)
    try:
        password = blob.decode("utf-16-le")
    except UnicodeDecodeError:  # 이 앱이 저장한 것이 아님. 원래 오류에는 값이 들어 있어 잇지 않는다
        password = ""
    return Login(username, password) if username and password else None


def write(service: str, username: str, password: str) -> None:
    if not username or not password:
        raise CredentialError("아이디와 비밀번호를 모두 적어 주세요")
    api = _api()
    raw = password.encode("utf-16-le")
    blob = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
    cred = CREDENTIALW(
        Type=CRED_TYPE_GENERIC,
        TargetName=_target(service),
        CredentialBlobSize=len(raw),
        CredentialBlob=ctypes.cast(blob, ctypes.POINTER(ctypes.c_ubyte)),
        Persist=CRED_PERSIST_LOCAL_MACHINE,
        UserName=username,
    )
    try:
        if not api.CredWriteW(ctypes.byref(cred), 0):
            raise CredentialError(f"저장하지 못했어요(Windows 오류 {_last_error()})")
    finally:
        ctypes.memset(blob, 0, len(raw))


def delete(service: str) -> bool:
    """지웠으면 True, 원래 없었으면 False."""
    if _api().CredDeleteW(_target(service), CRED_TYPE_GENERIC, 0):
        return True
    code = _last_error()
    if code == ERROR_NOT_FOUND:
        return False
    raise CredentialError(f"지우지 못했어요(Windows 오류 {code})")


# ---------------------------------------------------------------- 건네기


class _Door(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = False

    def server_bind(self) -> None:
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)  # Windows: 다른 프로그램이 같은 포트를 가로채지 못하게
        if exclusive is not None:
            self.socket.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        super().server_bind()

    def handle_error(self, request, client_address) -> None:
        pass  # 기본은 오류를 화면(연결기 기록)에 찍는다. 남기지 않는다


@contextlib.contextmanager
def hand_over(login: Login, seconds: float = HANDOVER_SECONDS) -> Iterator[str]:
    """이 PC 안(127.0.0.1)에서만 열리는 주소를 잠깐 열고 그 주소를 준다. 거기서 {"id", "pw"}를 한 번만 받아 갈 수 있다.
    받아 갔거나 seconds가 지났거나 with가 끝나면 닫는다. 접속 기록은 남기지 않는다."""
    path = "/" + secrets.token_urlsafe(32)
    deadline = time.monotonic() + seconds
    left = [json.dumps({"id": login.username, "pw": login.password}).encode()]
    lock = threading.Lock()
    closing = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        timeout = 5

        def do_GET(self) -> None:
            with lock:
                right = hmac.compare_digest(self.path.encode(), path.encode())
                body = left.pop() if right and left and time.monotonic() < deadline else None
            if body is not None:
                closing.set()
            self.send_response(404 if body is None else 200)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body or b"")))
            self.end_headers()
            self.wfile.write(body or b"")

        def log_message(self, *args) -> None:
            pass

    with _Door(("127.0.0.1", 0), Handler) as door:

        def close_later() -> None:
            closing.wait(seconds)
            door.shutdown()
            door.socket.close()  # 더는 새로 접속할 수 없다

        threads = [threading.Thread(target=door.serve_forever, args=(0.1,), daemon=True),
                   threading.Thread(target=close_later, daemon=True)]
        for thread in threads:
            thread.start()
        try:
            yield f"http://127.0.0.1:{door.server_address[1]}{path}"
        finally:
            closing.set()
            for thread in threads:
                thread.join(timeout=5)
            left.clear()
