"""에이셉 비밀번호와 핀둬둬 QR 그림이 이 PC의 기록에 남았는지 찾아보기(이슈 #26). Python 3.12 표준 라이브러리만 쓴다.

서버 노트북에서 scripts\\server\\leftover_check.cmd를 더블클릭한다. QR을 볼 시간은 --hours 5처럼 바꾼다(기본 2시간).

- 읽기만 한다. 파일을 고치거나 지우거나 만들지 않고, 인터넷에 접속하지 않는다. 그림을 열거나 복사하지 않는다.
- 비밀번호는 Windows 자격 증명 관리자에서 메모리로만 읽는다(scripts/credentials.py). 명령 인자·환경 변수로 받지 않는다.
- 값, 값의 일부, 길이, 앞뒤 글은 화면에 내지 않는다. 어떤 모양(JSON, URL 등)으로 찾았는지도 말하지 않는다
  (특수문자가 있는지 드러난다). 오류는 종류 이름만 적는다.
"""

import base64
import json
import math
import os
import re
import stat
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import quote, quote_plus

import credentials

SERVICE = "asap"
PLACES = (("USERPROFILE", ".aside"), ("LOCALAPPDATA", "Aside"), ("LOCALAPPDATA", "import-auto"))
CHUNK = 4 * 1024 * 1024
DEFAULT_HOURS = 2.0
MAX_HOURS = 24 * 31
PROGRESS_S = 10
HIDDEN = "(비밀번호가 들어 있어 가린 이름)"
USAGE = "쓰는 법: leftover_check.cmd 를 더블클릭하거나, 뒤에 --hours 5 처럼 QR을 볼 시간만 적어요."

PNG_HEAD = b"\x89PNG\r\n\x1a\n"
PNG_TEXTS = (b"iVBORw0KGgo", "iVBORw0KGgo".encode("utf-16-le"))


# ---------------------------------------------------------------- 찾을 모양


def _json_forms(text: str) -> set[str]:
    """JSON 글자열 안에 적히는 모양들(따옴표는 뺀다). 한글을 그대로 두는 것과 \\uXXXX로 바꾸는 것, '/' 앞에 \\를 붙이는 것."""
    escaped = json.dumps(text)[1:-1]
    forms = {json.dumps(text, ensure_ascii=False)[1:-1], escaped,
             re.sub(r"\\u[0-9a-f]{4}", lambda m: "\\u" + m[0][2:].upper(), escaped)}
    return forms | {form.replace("/", "\\/") for form in forms}


def _url_forms(text: str) -> set[str]:
    """Python·폼, encodeURIComponent, encodeURI가 만드는 모양과 %xx를 소문자로 적은 모양."""
    forms = {quote(text, safe=""), quote_plus(text), quote(text), quote(text, safe="!'()*"), quote(text, safe="!'()*;,/?:@&=+$#")}
    return forms | {re.sub(r"%[0-9A-F]{2}", lambda m: m[0].lower(), form) for form in forms}


def _base64_forms(raw: bytes) -> set[str]:
    """앞에 다른 글이 0·1·2바이트 붙어도 같은 가운데 부분(시작 위치 세 가지). 앞뒤 글에 따라 달라지는 글자는 뺀다."""
    forms = set()
    for before, drop in ((0, 0), (1, 2), (2, 3)):
        end = (before + len(raw)) * 8 // 6
        part = base64.b64encode(b"\0" * before + raw).decode()[drop:end]
        forms |= {part, part.replace("+", "-").replace("/", "_")}
    return forms


def text_forms(password: str) -> set[str]:
    once = _json_forms(password)
    twice = set().union(*map(_json_forms, once))  # 실행 기록은 JSON 안에 JSON을 글로 넣기도 한다
    plain = {password} | once | twice
    # base64는 JSON 한 겹까지만(특수문자가 많으면 모양이 수백 개로 늘어 느려진다)
    encoded = {form for text in {password} | once for raw in (text.encode(), text.encode("utf-16-le")) for form in _base64_forms(raw)}
    return (plain | _url_forms(password) | encoded) - {""}


def byte_forms(texts: set[str]) -> set[bytes]:
    return {text.encode(encoding) for text in texts for encoding in ("utf-8", "utf-16-le")}


# ---------------------------------------------------------------- 파일 보기


def count_in(file, counts: dict[bytes, int]) -> None:
    """파일을 나눠 읽으며 counts의 모양마다 개수를 더한다. 읽다가 오류가 나도 그때까지 센 것은 counts에 남는다."""
    keep = max(map(len, counts)) - 1
    tail = b""
    while chunk := file.read(CHUNK):
        data = tail + chunk
        for form in counts:
            at = data.find(form, max(0, len(tail) - len(form) + 1))  # tail 안에서 끝나는 것은 앞에서 이미 셌다
            while at >= 0:
                counts[form] += 1
                at = data.find(form, at + len(form))
        tail = data[-keep:]


@dataclass
class Picture:
    where: str
    changed: float
    size: int
    kinds: list[str]


@dataclass
class Report:
    notes: list[str] = field(default_factory=list)              # 못 본 폴더
    passwords: list[tuple[str, int]] = field(default_factory=list)  # (위치, 개수)
    names: list[str] = field(default_factory=list)              # 파일·폴더 이름에 비밀번호가 든 것
    pictures: list[Picture] = field(default_factory=list)
    files: int = 0          # 끝까지 본 파일
    unread_files: int = 0
    unread_folders: int = 0
    links: int = 0


class Checker:
    def __init__(self, password: str, since: float, say=print):
        self.texts = text_forms(password) if password else set()
        self.forms = byte_forms(self.texts)
        self.since = since
        self.say = say
        self.report = Report()
        self.told = time.monotonic()

    def in_name(self, name: str) -> bool:
        return any(text in name for text in self.texts)

    def shown(self, label: str, parts: tuple[str, ...]) -> str:
        """화면에 낼 위치. 이름에 비밀번호가 들어 있으면 그 이름을 가린다."""
        rest = "\\".join(HIDDEN if self.in_name(part) else part for part in parts)
        if self.in_name(rest) or self.in_name(rest.replace("\\", "/")):
            rest = HIDDEN
        return label + "\\" + "".join(c if c.isprintable() else "?" for c in rest)

    def place(self, variable: str, name: str) -> None:
        label = f"%{variable}%\\{name}"
        base = os.environ.get(variable)
        if not base:
            self.report.notes.append(f"{label}: 폴더가 어디인지 알 수 없어서 못 봤어요")
            return
        root = os.path.join(os.path.abspath(base), name)
        if os.name == "nt" and not root.startswith("\\\\"):
            root = "\\\\?\\" + root  # 260자가 넘는 긴 위치도 열리게
        if os.path.islink(root) or os.path.isjunction(root):
            self.report.notes.append(f"{label}: 다른 곳으로 가는 바로 가기라서 보지 않았어요")
        elif not os.path.isdir(root):
            self.report.notes.append(f"{label}: 폴더가 없어요")
        else:
            self.say(f"보는 중: {label}")
            self.folder(root, label)

    def folder(self, root: str, label: str) -> None:
        waiting: list[tuple[str, tuple[str, ...]]] = [(root, ())]
        while waiting:
            path, parts = waiting.pop()
            try:
                with os.scandir(path) as found:
                    entries = list(found)
            except OSError:
                self.report.unread_folders += 1
                continue
            for entry in entries:
                here = (*parts, entry.name)
                if self.in_name(entry.name):
                    self.report.names.append(self.shown(label, here))
                try:
                    if entry.is_symlink() or entry.is_junction():
                        self.report.links += 1
                    elif entry.is_dir(follow_symlinks=False):
                        waiting.append((entry.path, here))
                    elif entry.is_file(follow_symlinks=False):
                        self.file(entry.path, label, here)
                except OSError:
                    self.report.unread_files += 1

    def file(self, path: str, label: str, parts: tuple[str, ...]) -> None:
        if time.monotonic() - self.told >= PROGRESS_S:
            self.told = time.monotonic()
            self.say(f"  ... 파일 {self.report.files:,}개를 봤어요")
        counts: dict[bytes, int] = {}
        info, head = None, b""
        try:
            with open(path, "rb", buffering=0) as file:
                info = os.fstat(file.fileno())  # 폴더 목록에 적힌 시각은 쓰는 중인 파일이면 옛것일 수 있다
                if not stat.S_ISREG(info.st_mode):
                    return
                recent = info.st_mtime >= self.since
                counts = dict.fromkeys(self.forms | ({PNG_HEAD, *PNG_TEXTS} if recent else set()), 0)
                if counts:
                    head = file.read(len(PNG_HEAD))
                    file.seek(0)
                    count_in(file, counts)
            self.report.files += 1
        except OSError:
            self.report.unread_files += 1  # 여기까지 찾은 것은 아래에서 그대로 알린다
        hits = sum(counts.get(form, 0) for form in self.forms)
        if hits:
            self.report.passwords.append((self.shown(label, parts), hits))
        whole = head == PNG_HEAD
        kinds = [text for text, yes in (
            ("PNG 그림 파일", whole),
            ("글자로 바뀐 PNG(base64)", any(counts.get(form) for form in PNG_TEXTS)),
            ("파일 안에 든 PNG", counts.get(PNG_HEAD, 0) > whole),
        ) if yes]
        if info and kinds and info.st_mtime >= self.since:
            self.report.pictures.append(Picture(self.shown(label, parts), info.st_mtime, info.st_size, kinds))


# ---------------------------------------------------------------- 화면에 내기


def _when(changed: float) -> str:
    try:
        return datetime.fromtimestamp(changed).strftime("%m-%d %H:%M")
    except (ValueError, OSError, OverflowError):
        return "시각 모름"


def password_lines(report: Report, problem: str) -> list[str]:
    if problem:
        return [f"[에이셉 비밀번호] 확인하지 않음 - {problem}"]
    if report.passwords or report.names:
        return ["[에이셉 비밀번호] 남아 있음",
                *(f"  - {where} ({count:,}곳)" for where, count in sorted(report.passwords)),
                *(f"  - {where} (파일이나 폴더 이름)" for where in sorted(report.names)),
                "  비밀번호가 짧으면 우연히 같은 글자일 수도 있어요. 파일 내용을 채팅이나 이슈에 붙이지 마세요."]
    if not report.files:
        return ["[에이셉 비밀번호] 확인하지 못함 - 끝까지 본 파일이 하나도 없어요"]
    return ["[에이셉 비밀번호] 못 찾음",
            "  안전하다는 뜻은 아니에요. 아래 '못 보는 것'도 읽어 주세요."]


def picture_lines(report: Report, hours: float) -> list[str]:
    title = f"[핀둬둬 QR 그림] 최근 {hours:g}시간 안에 바뀐 파일에서 PNG 그림을"
    if report.pictures:
        return [f"{title} 찾음 - 파일 {len(report.pictures):,}개",
                *(f"  - {p.where} | {_when(p.changed)} | 파일 크기 {p.size:,}바이트 | {', '.join(p.kinds)}"
                  for p in sorted(report.pictures, key=lambda p: -p.changed)),
                "  QR이 아니라 Aside가 원래 남기는 다른 그림일 수 있어요. 사람이 열어 확인해 주세요."]
    if not report.files:
        return ["[핀둬둬 QR 그림] 확인하지 못함 - 끝까지 본 파일이 하나도 없어요"]
    return [f"{title} 못 찾음", "  안전하다는 뜻은 아니에요."]


def coverage_lines(report: Report) -> list[str]:
    lines = [f"[본 것] 끝까지 본 파일 {report.files:,}개", *(f"  - {note}" for note in report.notes)]
    if report.unread_files:
        lines.append(f"  - 쓰는 중이거나 그새 없어져서 못 열었거나 끝까지 못 읽은 파일 {report.unread_files:,}개")
    if report.unread_folders:
        lines.append(f"  - 못 연 폴더 {report.unread_folders:,}개")
    if report.links:
        lines.append(f"  - 따라가지 않은 바로 가기 {report.links:,}개")
    return [*lines,
            "[못 보는 것]",
            "  - 압축되거나 암호화된 파일 안은 볼 수 없어요(브라우저 저장소에 많아요).",
            "  - 지금 저장된 에이셉 비밀번호만 찾아요. 전에 쓰던 비밀번호와 PNG가 아닌 그림은 찾지 않아요.",
            "[다음에 할 일]",
            "  - Aside를 완전히 끈 뒤 한 번 더 돌려 주세요. 켜져 있으면 못 여는 파일이 있고, 끌 때 새로 적히기도 해요."]


def check(hours: float, say=print) -> None:
    since = time.time() - hours * 3600
    password, problem = "", ""
    try:
        login = credentials.read(SERVICE)
        if login:
            password = login.password
        else:
            problem = "저장된 로그인 정보가 없어요. QR만 봤어요"
    except credentials.CredentialError as e:  # 글에 값이 없다(credentials.py의 약속)
        problem = f"{e}. QR만 봤어요"
    checker = Checker(password, since, say)
    for variable, name in PLACES:
        checker.place(variable, name)
    for lines in (password_lines(checker.report, problem), picture_lines(checker.report, hours), coverage_lines(checker.report)):
        say("")
        for line in lines:
            say(line)


def parse_hours(args: list[str]) -> float | None:
    """잘못 적은 인자는 None. 무엇을 적었는지는 화면에 되풀이하지 않는다(비밀번호를 적었을 수도 있다)."""
    if not args:
        return DEFAULT_HOURS
    try:
        option, value = args
        hours = float(value)
    except ValueError:
        return None
    return hours if option == "--hours" and math.isfinite(hours) and 0 < hours <= MAX_HOURS else None


def main(args: list[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # 화면이 못 쓰는 글자 때문에 멈추지 않게
    hours = parse_hours(args)
    if hours is None:
        print(USAGE)
        return 1
    try:
        check(hours, lambda text: print(text, flush=True))
    except KeyboardInterrupt:
        print("중간에 멈췄어요. 끝까지 보지 않았으니 다시 돌려 주세요.")
        return 1
    except Exception as e:  # 오류 글과 traceback에는 값이 섞일 수 있어 종류 이름만 적는다
        print(f"확인하다가 멈췄어요({type(e).__name__}). 끝까지 보지 못했으니 이 결과로 판단하지 마세요.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
