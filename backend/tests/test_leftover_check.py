"""비밀번호와 QR이 기록에 남았는지 찾는 도구(scripts/leftover_check.py). 가짜 값과 임시 폴더로만 돌린다.

진짜 Windows에서만 알 수 있는 것(자격 증명 관리자, 다른 프로그램이 잠근 파일, 정션)은 노트북에서 확인한다.
"""

import base64
import importlib.util
import io
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import quote

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
PW = 'Zq7/가"짜\\Xw+9 vK'  # 한글, 따옴표, 역슬래시, 빗금, 더하기, 빈칸이 다 든 가짜 값
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 50


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # leftover_check가 credentials를 import하고, dataclass도 여기서 찾는다
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def tool(monkeypatch, tmp_path):
    for name in ("credentials", "leftover_check"):
        monkeypatch.setitem(sys.modules, name, None)  # 시험이 끝나면 원래대로
    credentials = _load("credentials")
    module = _load("leftover_check")
    monkeypatch.setattr(credentials, "read", lambda service: credentials.Login("fake-id", PW))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    for folder in ("home/.aside", "local/Aside", "local/import-auto"):
        (tmp_path / folder).mkdir(parents=True)
    return module


@pytest.fixture
def run(tool, capsys):
    """도구를 돌리고 (끝 번호, 화면 글)을 준다. 화면에 값의 일부가 하나라도 있으면 실패한다."""

    def go(*args: str, password: str = PW) -> tuple[int, str]:
        code = tool.main(list(args))
        seen = capsys.readouterr()
        assert seen.err == ""
        no_leak(tool, seen.out, password)
        return code, seen.out

    return go


def no_leak(tool, out: str, password: str = PW) -> None:
    for form in tool.text_forms(password):
        for at in range(len(form) - 2):
            assert form[at:at + 3] not in out, "화면에 값의 일부가 나왔다"


def put(tmp_path: Path, data: bytes, name: str = "home/.aside/run.log") -> Path:
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def old(path: Path, hours: float = 5) -> None:
    then = time.time() - hours * 3600
    os.utime(path, (then, then))


def section(out: str, title: str) -> str:
    return out[out.index(f"[{title}]"):].split("\n\n")[0]


FOUND, NOT_FOUND = "[에이셉 비밀번호] 남아 있음", "[에이셉 비밀번호] 못 찾음"
IN_JSON = json.dumps({"id": "x", "pw": PW})
SHAPES = {
    "utf-8": PW.encode(),
    "utf-16le": PW.encode("utf-16-le"),
    "json": IN_JSON.encode(),
    "json-hangul": json.dumps({"pw": PW}, ensure_ascii=False).encode(),
    "json-upper-hex": json.dumps(PW).replace("\\uac00", "\\uAC00").replace("\\uc9dc", "\\uC9DC").encode(),
    "json-slash": json.dumps(PW).replace("/", "\\/").encode(),
    "json-in-json": json.dumps({"out": IN_JSON}).encode(),
    "json-utf-16le": IN_JSON.encode("utf-16-le"),
    "url": quote(PW, safe="").encode(),
    "url-lower": quote(PW, safe="").replace("%EA%B0%80", "%ea%b0%80").replace("%EC%A7%9C", "%ec%a7%9c")
    .replace("%2F", "%2f").replace("%5C", "%5c").replace("%2B", "%2b").encode(),
    "url-form": quote(PW, safe=" ").replace(" ", "+").encode(),
    "url-encodeURI": quote(PW, safe="!'()*;,/?:@&=+$#").encode(),
    **{f"base64-{n}": base64.b64encode(b"u" * n + PW.encode() + b":tail") for n in range(3)},
    **{f"base64url-{n}": base64.urlsafe_b64encode(b"u" * n + PW.encode() + b":tail") for n in range(3)},
    **{f"base64-utf-16le-{n}": base64.b64encode(b"u" * n + PW.encode("utf-16-le")) for n in range(3)},
    "base64-json": base64.b64encode(IN_JSON.encode()),
    "base64-as-utf-16le": base64.b64encode(PW.encode()).decode().encode("utf-16-le"),
}


@pytest.mark.parametrize("shape", SHAPES)
def test_finds_every_shape(run, tmp_path, shape):
    put(tmp_path, b"before " + SHAPES[shape] + b" after")
    code, out = run()
    assert code == 0 and FOUND in out
    assert "%USERPROFILE%\\.aside\\run.log (1곳)" in out


@pytest.mark.parametrize("password", ["Zq7wXk42Vj", "1234567890"])
def test_plain_password_counts_each_place_once(tool, run, tmp_path, monkeypatch, password):
    monkeypatch.setattr(tool.credentials, "read", lambda service: tool.credentials.Login("fake-id", password))
    put(tmp_path, f"{password} {password}\n{password}".encode(), "local/import-auto/agent.log")
    _, out = run(password=password)
    assert "%LOCALAPPDATA%\\import-auto\\agent.log (3곳)" in out


def test_across_chunk_edges(tool, monkeypatch):
    """조각 크기와 자리를 바꿔 가며, 경계에 걸쳐도 놓치지 않고 두 번 세지도 않는다."""
    forms = tool.byte_forms(tool.text_forms(PW))
    text = PW.encode()
    for chunk in (1, 7, len(text), 64):
        monkeypatch.setattr(tool, "CHUNK", chunk)
        for before in range(0, 70, 3):
            counts = dict.fromkeys(forms, 0)
            tool.count_in(io.BytesIO(b"." * before + text + b"." * 5 + text), counts)
            assert sum(counts.values()) == counts[text] == 2


def test_real_chunk_edge(tool, run, tmp_path):
    put(tmp_path, b"." * (tool.CHUNK - 5) + PW.encode() + b"." * 10)
    assert "(1곳)" in run()[1]


def test_not_found_is_not_called_safe(run, tmp_path):
    path = put(tmp_path, b"nothing here " + PW.encode()[:-1])
    old(path)
    code, out = run()
    assert code == 0 and NOT_FOUND in out and "PNG 그림을 못 찾음" in out
    assert out.count("안전하다는 뜻은 아니에요") == 2
    assert "압축되거나 암호화된" in out and "Aside를 완전히 끈 뒤 한 번 더" in out


def test_nothing_saved_checks_only_pictures(tool, run, tmp_path, monkeypatch):
    monkeypatch.setattr(tool.credentials, "read", lambda service: None)
    put(tmp_path, PNG, "home/.aside/shot.png")
    _, out = run()
    assert "[에이셉 비밀번호] 확인하지 않음 - 저장된 로그인 정보가 없어요" in out
    assert "shot.png" in out and "못 찾음" not in out


def test_unreadable_store_is_not_reported_as_not_found(tool, run, monkeypatch):
    def broken(service):
        raise tool.credentials.CredentialError("저장된 로그인 정보를 읽지 못했어요(Windows 오류 5)")

    monkeypatch.setattr(tool.credentials, "read", broken)
    _, out = run()
    assert "확인하지 않음 - 저장된 로그인 정보를 읽지 못했어요(Windows 오류 5)" in out and NOT_FOUND not in out


def test_locked_files_are_counted(tool, run, tmp_path, monkeypatch):
    put(tmp_path, PW.encode(), "home/.aside/locked.db")
    put(tmp_path, b"ok", "home/.aside/ok.log")

    def locked(path, *args, **kwargs):
        if str(path).endswith("locked.db"):
            raise PermissionError(13, PW, str(path))  # 오류 글에 값이 있어도 나오면 안 된다
        return open(path, *args, **kwargs)

    monkeypatch.setattr(tool, "open", locked, raising=False)
    _, out = run()
    assert NOT_FOUND in out and "끝까지 못 읽은 파일 1개" in out and "끝까지 본 파일 1개" in out


def test_everything_locked_is_not_not_found(tool, run, tmp_path, monkeypatch):
    put(tmp_path, PW.encode())

    def locked(*args, **kwargs):
        raise PermissionError(13, "locked")

    monkeypatch.setattr(tool, "open", locked, raising=False)
    _, out = run()
    assert out.count("확인하지 못함 - 끝까지 본 파일이 하나도 없어요") == 2 and "못 찾음" not in out


def test_read_error_keeps_what_was_found(tool, run, tmp_path, monkeypatch):
    """읽다가 막혀도(일부만 잠긴 파일) 그 앞에서 찾은 것은 알린다."""
    put(tmp_path, PW.encode())
    real = tool.count_in

    def half(file, counts):
        real(file, counts)
        raise PermissionError(13, "locked")

    monkeypatch.setattr(tool, "count_in", half)
    _, out = run()
    assert FOUND in out and "run.log (1곳)" in out and "끝까지 못 읽은 파일 1개" in out


@pytest.mark.parametrize("where", ["read", "count_in", "place"])
def test_error_shows_only_its_kind(tool, run, tmp_path, monkeypatch, where):
    put(tmp_path, PW.encode())

    def broken(*args):
        raise ValueError(f"broken near {PW}")

    owner = {"read": tool.credentials, "count_in": tool, "place": tool.Checker}[where]
    monkeypatch.setattr(owner, where, broken)
    code, out = run()
    assert code == 1 and "(ValueError)" in out and "broken" not in out and "못 찾음" not in out


def test_stopped_by_hand(tool, run, monkeypatch):
    def stop(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(tool.Checker, "place", stop)
    code, out = run()
    assert code == 1 and "중간에 멈췄어요" in out


def test_password_in_names_is_masked(tool, run, tmp_path, monkeypatch):
    password = "Zq7wXk42Vj"
    monkeypatch.setattr(tool.credentials, "read", lambda service: tool.credentials.Login("fake-id", password))
    put(tmp_path, password.encode() + PNG, f"home/.aside/q={password}/in.txt")
    put(tmp_path, PNG, f"home/.aside/{base64.b64encode(password.encode()).decode()}.png")
    _, out = run(password=password)
    assert FOUND in out and out.count("(파일이나 폴더 이름)") == 2
    assert f"%USERPROFILE%\\.aside\\{tool.HIDDEN}\\in.txt (1곳)" in out


def test_password_split_over_folders_is_masked(tool, run, tmp_path, monkeypatch):
    password = "Zq7w/Xk42Vj"
    monkeypatch.setattr(tool.credentials, "read", lambda service: tool.credentials.Login("fake-id", password))
    put(tmp_path, password.encode(), f"home/.aside/{password}.txt")
    _, out = run(password=password)
    assert f".aside\\{tool.HIDDEN} (1곳)" in out


def test_pictures(run, tmp_path):
    put(tmp_path, PNG, "local/Aside/f_0001")  # 확장자가 없어도 내용으로 안다
    put(tmp_path, b'{"image": "' + base64.b64encode(PNG) + b'"}', "home/.aside/run.jsonl")
    put(tmp_path, base64.b64encode(PNG).decode().encode("utf-16-le"), "home/.aside/wide.log")
    put(tmp_path, b"key" + PNG, "local/Aside/cache_0")
    old(put(tmp_path, PNG, "local/Aside/old.png"))
    _, out = run()
    pictures = section(out, "핀둬둬 QR 그림")
    assert "최근 2시간" in pictures and "파일 4개" in pictures and "사람이 열어 확인" in pictures
    rows = {line.split(" | ")[0].rsplit("\\", 1)[1]: line for line in pictures.splitlines() if " | " in line}
    assert rows.keys() == {"f_0001", "run.jsonl", "wide.log", "cache_0"}
    assert rows["f_0001"].endswith(f"파일 크기 {len(PNG)}바이트 | PNG 그림 파일")
    assert rows["run.jsonl"].endswith("| 글자로 바뀐 PNG(base64)") and rows["wide.log"].endswith("| 글자로 바뀐 PNG(base64)")
    assert rows["cache_0"].endswith("| 파일 안에 든 PNG")
    assert "iVBOR" not in out
    assert "old.png" in run("--hours", "6")[1]


def test_old_files_are_still_checked_for_password(run, tmp_path):
    old(put(tmp_path, PW.encode()), hours=1000)
    assert FOUND in run()[1]


def test_links_are_not_followed(run, tmp_path):
    outside = put(tmp_path, PW.encode(), "outside/secret.txt")
    try:
        (tmp_path / "home/.aside/file-link").symlink_to(outside)
    except OSError:
        pytest.skip("이 Windows 계정은 심볼릭 링크를 만들 수 없다")
    (tmp_path / "home/.aside/folder-link").symlink_to(outside.parent, target_is_directory=True)
    (tmp_path / "local/Aside").rmdir()
    (tmp_path / "local/Aside").symlink_to(outside.parent, target_is_directory=True)
    put(tmp_path, b"ok")
    _, out = run()
    assert NOT_FOUND in out and "따라가지 않은 바로 가기 2개" in out
    assert "%LOCALAPPDATA%\\Aside: 다른 곳으로 가는 바로 가기라서" in out


def test_junctions_are_not_followed(tool, run, tmp_path, monkeypatch):
    put(tmp_path, PW.encode(), "local/Aside/x.log")
    monkeypatch.setattr(tool.os.path, "isjunction", lambda path: str(path).endswith("Aside"))
    _, out = run()
    assert "%LOCALAPPDATA%\\Aside: 다른 곳으로 가는 바로 가기라서" in out and FOUND not in out


def test_missing_folders_are_told(run, tmp_path, monkeypatch):
    (tmp_path / "home/.aside").rmdir()
    monkeypatch.delenv("LOCALAPPDATA")
    _, out = run()
    assert "%USERPROFILE%\\.aside: 폴더가 없어요" in out
    assert "%LOCALAPPDATA%\\Aside: 폴더가 어디인지 알 수 없어서" in out and "못 찾음" not in out


@pytest.mark.parametrize("args", [
    [PW], ["--password", PW], ["--hours", PW], ["--hours"], ["--hours", "nan"], ["--hours", "0"], ["--hours", "12345678"]])
def test_wrong_arguments_are_not_repeated(tool, run, args):
    code, out = run(*args)
    assert code == 1 and out.strip() == tool.USAGE


def test_changes_nothing(run, tmp_path):
    put(tmp_path, PW.encode())
    put(tmp_path, PNG, "local/Aside/shot.png")

    def state():
        return {str(p): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else b"") for p in tmp_path.rglob("*")}

    before = state()
    run()
    assert state() == before


def test_command_file():
    raw = (SCRIPTS / "server" / "leftover_check.cmd").read_bytes()
    lines = raw.decode().replace("\r\n", "\n").splitlines()
    assert lines.index("chcp 65001 >nul") < lines.index("set PYTHONUTF8=1") < lines.index("python -B scripts\\leftover_check.py %*")
    assert lines[-1] == "pause"
