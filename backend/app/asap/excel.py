"""에이셉 배송대행 엑셀대량등록 파일(set_ship_order_new3.xls) 만들기. 개인용(개인통관)만.

양식은 진짜 .xls(BIFF8)다. 양식 파일을 xlrd로 열어 xlutils로 복사하고(1줄 안내문·2줄 제목 유지),
3줄부터 물건을 한 줄씩 적는다. 같은 합배송 묶음번호는 에이셉에서 신청서 하나가 된다.
양식 안내 5번에 따라 모든 줄에 수취인·부가서비스·통관번호를 적는다.

아직 뜻을 모르는 칸(A 그룹번호, F 신청인, G 해외총구매비, AD 제품상태 등)은 비워 둔다.
"""

import io
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

import xlrd
from xlutils.copy import copy as copy_workbook

from app.asap.rules import (
    SERVICE_GENERAL_CHECK,
    Bundle,
    Recipient,
    assign_ship_methods,
    check_bundles,
    check_personal_customs_no,
    check_recipient,
    normalize_tracking_no,
)

TEMPLATE_PATH = Path(__file__).resolve().parent / "template" / "set_ship_order_new3.xls"
FIRST_DATA_ROW = 2  # 0부터 센 줄 번호(엑셀 3줄)
HEADER_ROW = 1


def col(letters: str) -> int:
    """'A' → 0, 'AN' → 39."""
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch.upper()) - ord("A") + 1)
    return n - 1


class ExcelError(Exception):
    """엑셀을 만들 수 없을 때. problems에 사람에게 보여 줄 문구가 있다."""

    def __init__(self, problems: list[str]):
        super().__init__("\n".join(problems))
        self.problems = problems


@dataclass
class ShipOrderExcel:
    content: bytes
    warnings: list[str] = field(default_factory=list)
    ship_methods: dict[str, int] = field(default_factory=dict)  # 묶음번호 → 운송방법


# 숫자 칸도 모두 글자로 쓴다(2026-11-29 실제): 에이셉은 [신청하기] 뒤 서버에서 엑셀을 읽는데, xlwt로 쓴 숫자 칸
# (서식 General)을 값 대신 서식 이름 'General'로 읽어 '3행 품목번호[General] 입력오류'로 신청서를 거절했다.
def _money(value: Decimal) -> str:
    """돈은 소수 둘째 자리까지 글자로: '68.00'."""
    return f"{Decimal(value):.2f}"


def _int_text(value) -> str:
    """정수 칸(운송방법·부가서비스·품목번호·수량)을 글자로. 비면 빈 글자(쓰지 않음)."""
    return "" if value is None or value == "" else str(int(value))


def build_personal_ship_order(
    bundles: list[Bundle],
    recipient: Recipient,
    customs_no: str,
    usd_per_cny: Decimal,
    previous_ship_method: int | None = None,
    template_path: Path = TEMPLATE_PATH,
) -> ShipOrderExcel:
    """개인용 묶음으로 에이셉 배송대행 엑셀을 만든다.

    - customs_no: 개인통관고유부호(계정 설정에서 받는다. 코드·로그에 남기지 않는다).
    - usd_per_cny: 150달러 면세 한도 알림에 쓰는 환율.
    - previous_ship_method: 바로 전 묶음의 운송방법. 첫 묶음은 이와 다른 항구가 된다.
    문제가 있으면 ExcelError를 낸다. 트래킹 번호가 없거나 틀려도 막는다. 알림(150달러, 같은 물건 여러 개)은 warnings로 준다.
    """
    problems = []
    customs_problem = check_personal_customs_no(customs_no)
    if customs_problem:
        problems.append(customs_problem)
    problems.extend(check_recipient(recipient))
    check = check_bundles(bundles, usd_per_cny)
    problems.extend(check.errors)
    if problems:
        raise ExcelError(problems)

    methods = assign_ship_methods(bundles, previous_ship_method)

    book = xlrd.open_workbook(str(template_path), formatting_info=True)
    out = copy_workbook(book)
    sheet = out.get_sheet(0)

    row = FIRST_DATA_ROW
    for bundle, method in zip(bundles, methods, strict=True):
        for item in bundle.items:
            values = {
                "B": str(bundle.bundle_no),
                "H": _int_text(method),
                "L": _int_text(SERVICE_GENERAL_CHECK),
                "O": item.name_en.strip(),
                "P": item.hs_name,
                "Q": _int_text(item.hs_no),
                "R": _money(item.unit_price_cny),
                "S": _int_text(item.qty),
                "T": item.url,
                "U": normalize_tracking_no(item.tracking_no),
                "V": item.order_no,
                "W": item.image_url,
                "X": item.color,
                "Y": item.size,
                "Z": item.option3,
                "AA": item.option4,
                "AB": _money(item.local_shipping_cny),
                "AE": item.memo,
                "AF": recipient.name,
                "AG": recipient.name_en,
                "AH": recipient.zipcode,  # 글자로 적어야 앞자리 0이 남는다
                "AI": recipient.address,
                "AJ": recipient.address_detail,
                "AK": recipient.address_en,
                "AL": recipient.address_detail_en,
                "AM": recipient.phone,
                "AN": customs_no,
            }
            for letters, value in values.items():
                if value != "":
                    sheet.write(row, col(letters), value)
            row += 1

    buf = io.BytesIO()
    out.save(buf)
    return ShipOrderExcel(
        content=buf.getvalue(),
        warnings=check.warnings,
        ship_methods={b.bundle_no: m for b, m in zip(bundles, methods, strict=True)},
    )
