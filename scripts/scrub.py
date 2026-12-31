"""기록·작업 결과에 남길 바깥 글(aside·화면 오류)에서 값이 될 수 있는 것을 지운다. 연결기 작업 코드가 함께 쓴다.

남기려는 것은 "usage limit reached", "connection reset" 같은 고장의 모양이다. 따옴표 없이 영어로 적힌 이름·주소는
가려낼 수 없으므로, 바깥 글은 이 함수를 거쳐도 짧게만 남긴다."""

import re

LIMIT = 120
_QUOTED = re.compile(r'"(?:\\.|[^"\\])*"|(?<![A-Za-z])\'.*?\'(?![A-Za-z])|`[^`]*`|“[^”]*”|‘[^’]*’|「[^」]*」|『[^』]*』')
_UNCLOSED = re.compile(r'["`“‘「『].*|(?<![A-Za-z])\'.*')  # 잘려서 닫히지 않은 따옴표는 끝까지 버린다
_ADDRESS = re.compile(r"\S*://\S*|\S+@\S+|\bwww\.\S+|\b[\w-]+(?:\.[\w-]+)*\.(?:com|cn|net|org|kr)\b\S*")
_NUMBERS = re.compile(r"\d(?:[ ().+\-/]{0,3}\d){4,}")  # 띄우거나 줄로 이은 숫자(전화번호 등)까지 5자리부터
_LONG = re.compile(r"(?<!\S)(?=(?:[^\s\d]*\d){5})\S+|\S{41,}")  # 숫자가 5개 넘게 섞인 낱말(통관번호 등), 아주 긴 덩어리


def scrub(text: object) -> str:
    """첫 줄만. 따옴표 안의 글, 주소, 영문·숫자·기호가 아닌 글자(한글·한자 등), 4자리 넘는 숫자를 지우고 120자까지."""
    lines = str(text or "").strip().splitlines()
    line = lines[0][:2000] if lines else ""
    line = _UNCLOSED.sub(" ", _QUOTED.sub(" ", line))
    line = _ADDRESS.sub(" ", line)
    line = " ".join(re.sub(r"[^\x20-\x7e]", " ", line).split())
    line = _LONG.sub(" ", line)  # 낱말째 먼저 지운다(P000…의 P가 남지 않게)
    line = " ".join(_NUMBERS.sub(" ", line).split())
    return line[:LIMIT].strip() if re.search(r"[A-Za-z]", line) else ""
