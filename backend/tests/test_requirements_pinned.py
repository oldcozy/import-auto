"""서버 부품 고정 확인: 배포로 이미지를 새로 만들 때 시험하지 않은 새 판이 들어오지 않게 한다(이슈 #65)."""

import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
PIN = re.compile(r"^([a-z0-9][a-z0-9-]*)==([^\s;*]+)(?: ; (.+))?$")


def pins(name: str) -> dict[str, tuple[str, str | None]]:
    """고정 파일의 {부품: (판, 조건)}. `==`가 아닌 줄이 있으면 실패한다."""
    found = {}
    for line in (BACKEND / name).read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = PIN.match(line)
        assert m, f"{name}: 판이 ==로 고정되지 않은 줄: {line}"
        found[m[1]] = (m[2], m[3])
    return found


def wanted(name: str) -> set[str]:
    """`.in`에 직접 적은 부품 이름."""
    lines = (BACKEND / name).read_text(encoding="utf-8").splitlines()
    return {re.split(r"[\[<>=!~; ]", line)[0].lower() for line in lines if re.match(r"[A-Za-z0-9]", line)}


def test_every_line_is_pinned_and_covers_in_files():
    assert wanted("requirements.in") <= pins("requirements.txt").keys()
    assert wanted("requirements-dev.in") <= pins("requirements-dev.txt").keys()


def test_dev_uses_same_versions_as_server():
    """CI는 dev 파일로 시험하고 이미지는 requirements.txt로 만든다. 둘의 판이 다르면 시험한 것과 다른 것이 올라간다."""
    dev = pins("requirements-dev.txt")
    server = pins("requirements.txt")
    assert {name: dev.get(name) for name in server} == server


def test_os_only_parts_have_markers():
    dev = pins("requirements-dev.txt")
    assert "sys_platform != 'win32'" in (dev["uvloop"][1] or "")  # Windows에는 설치할 수 없다
    assert "sys_platform == 'win32'" in (dev["colorama"][1] or "")
