"""에이셉 배송대행 신청 묶음 검사.

- 한 묶음(신청서)에는 한 가지 용도만 넣는다. 섞이면 엑셀을 만들지 않는다.
- 판매용(사업자 통관)은 아직 만들지 않았다. 판매용을 개인통관부호로 신청하는 기능은 만들지 않는다.
- 개인통관 면세 한도(150달러)와 같은 물건 여러 개는 알리기만 한다.
  묶음을 쪼개거나 금액을 낮춰 적는 기능은 만들지 않는다.
"""

import re
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum


class Purpose(StrEnum):
    PERSONAL = "personal"  # 개인용: 개인통관고유부호
    BUSINESS = "business"  # 판매용: 사업자 통관(아직 안 만듦)


# 에이셉 운송방법 번호(양식 H열)
SHIP_INCHEON = 29  # 해운인천
SHIP_PYEONGTAEK = 31  # 평택해운
SHIP_METHODS = {
    29: "해운인천",
    28: "항공-CJ",
    36: "항공-한진",
    32: "LCL인천",
    31: "평택해운",
}

# 부가서비스 번호
SERVICE_GENERAL_CHECK = "113"  # 일반검수(사진 2매), 무료

DUTY_FREE_USD = Decimal("150")  # 중국발 개인통관 면세 한도
SAME_ITEM_WARN_QTY = 5  # 같은 물건을 이만큼 담으면 판매 목적으로 보일 수 있다

_PERSONAL_CUSTOMS_NO = re.compile(r"^P\d{12}$")
# 핀둬둬 트래킹 번호(중국 택배 운송장). 공백을 지운 뒤 검사한다. 예: SF…, JT…, YT…, DPK…
_TRACKING_NO = re.compile(r"^[A-Za-z0-9-]{8,40}$")
# 영문상품명: 통관에 쓰이므로 영문·숫자·흔한 기호만
_NAME_EN = re.compile(r"^[A-Za-z0-9 .,()\-/&+'%#:]+$")
# 신청 정보(받는 사람). 저장할 때 이번에 바꾼 칸만 본다(이미 저장된 옛 값은 엑셀·올리기를 막지 않는다)
_ZIPCODE = re.compile(r"[0-9]{5}")
_PHONE_DIGITS = re.compile(r"[0-9]{9,12}")
_RECIPIENT_NAME_EN = re.compile(r"[A-Za-z .'\-]*[A-Za-z][A-Za-z .'\-]*")


@dataclass
class Recipient:
    """수취인(계정 설정에 저장). 양식 AF~AM."""

    name: str
    name_en: str
    zipcode: str
    address: str
    address_detail: str
    phone: str
    address_en: str = ""
    address_detail_en: str = ""


@dataclass
class Item:
    """핀둬둬 주문 한 줄. 단가는 실제 결제 단가(위안)를 그대로 쓴다."""

    purpose: Purpose
    name_en: str  # O 영문상품명*
    hs_no: int  # Q 품목번호*(에이셉 품목번호 조회 결과)
    unit_price_cny: Decimal  # R 단가*
    qty: int  # S 수량*
    url: str = ""  # T 상세url
    tracking_no: str = ""  # U 현지트레킹번호
    order_no: str = ""  # V 현지주문번호
    image_url: str = ""  # W 이미지url
    color: str = ""  # X
    size: str = ""  # Y
    option3: str = ""  # Z
    option4: str = ""  # AA
    local_shipping_cny: Decimal = Decimal("0")  # AB 현지운송료
    memo: str = ""  # AE 입고메모(검수 때 볼 것)
    hs_name: str = ""  # P 품목(HS)
    order_label: str = ""  # 알림에 쓸 주문 이름(엑셀에는 안 적음). 비면 주문번호·상품명


@dataclass
class Bundle:
    """합배송 묶음 = 에이셉 신청서 1개."""

    bundle_no: str
    items: list[Item]
    ship_method: int | None = None  # 비우면 번갈아 정한다


@dataclass
class Check:
    errors: list[str] = field(default_factory=list)  # 있으면 엑셀을 만들지 않는다
    warnings: list[str] = field(default_factory=list)  # 알리기만 한다


def next_ship_method(previous: int | None) -> int:
    """바로 전 묶음과 다른 항구. 해운인천(29) ↔ 평택해운(31)."""
    return SHIP_PYEONGTAEK if previous == SHIP_INCHEON else SHIP_INCHEON


def assign_ship_methods(bundles: list[Bundle], previous: int | None) -> list[int]:
    """묶음마다 운송방법을 정한다. 사람이 정한 값은 그대로 두고, 다음 묶음은 그 값과 번갈아 간다."""
    methods = []
    for bundle in bundles:
        method = bundle.ship_method if bundle.ship_method is not None else next_ship_method(previous)
        methods.append(method)
        previous = method
    return methods


def bundle_goods_cny(bundle: Bundle) -> Decimal:
    """과세가격 기준(물품가격 + 중국 내 배송비), 위안."""
    return sum(
        (Decimal(i.unit_price_cny) * i.qty + Decimal(i.local_shipping_cny) for i in bundle.items),
        Decimal("0"),
    )


def check_personal_customs_no(customs_no: str) -> str | None:
    """개인통관고유부호 형식 확인. 오류 문구에 번호 자체는 넣지 않는다."""
    if not _PERSONAL_CUSTOMS_NO.match(customs_no or ""):
        return "개인통관고유부호 형식이 맞지 않아요(P와 숫자 12자리). 계정 설정을 확인해 주세요."
    return None


def check_setting_format(name: str, value: str) -> str | None:
    """신청 정보 한 칸의 형식. 비운 칸은 보지 않는다. 오류 문구에 적은 값을 넣지 않는다."""
    if not value:
        return None
    if name == "zipcode" and not _ZIPCODE.fullmatch(value):
        return "우편번호는 숫자 5자리로 적어 주세요."
    if name == "phone" and not _PHONE_DIGITS.fullmatch(re.sub(r"[\s-]", "", value)):
        return "휴대폰 번호는 숫자 9~12자리로 적어 주세요. -와 빈칸은 괜찮아요."
    if name == "recipient_name_en" and not _RECIPIENT_NAME_EN.fullmatch(value):
        return "영문 이름은 영어로 적어 주세요. 빈칸과 . - ' 는 괜찮아요. 예: HONG GILDONG"
    return None


def check_recipient(recipient: Recipient) -> list[str]:
    required = {
        "수취인": recipient.name,
        "수취인영문": recipient.name_en,
        "우편번호": recipient.zipcode,
        "주소": recipient.address,
        "상세주소": recipient.address_detail,
        "연락처": recipient.phone,
    }
    return [f"수취인 정보 '{label}'가 비어 있어요." for label, value in required.items() if not str(value).strip()]


def check_item(item: Item, where: str) -> list[str]:
    errors = []
    name = item.name_en.strip()
    if not name:
        errors.append(f"{where}: 영문상품명이 비어 있어요.")
    elif not _NAME_EN.match(name):
        errors.append(f"{where}: 영문상품명은 영어로 적어 주세요(지금: {name}).")
    if not isinstance(item.hs_no, int) or isinstance(item.hs_no, bool) or item.hs_no <= 0:
        errors.append(f"{where}: 품목번호가 없어요. 에이셉 품목번호 조회로 찾아 주세요.")
    if Decimal(item.unit_price_cny) <= 0:
        errors.append(f"{where}: 단가가 0 이하예요. 핀둬둬 실제 결제 단가를 적어 주세요.")
    if not isinstance(item.qty, int) or isinstance(item.qty, bool) or item.qty < 1:
        errors.append(f"{where}: 수량은 1 이상이어야 해요.")
    if Decimal(item.local_shipping_cny) < 0:
        errors.append(f"{where}: 현지운송료가 0보다 작아요.")
    return errors


def normalize_tracking_no(value: str) -> str:
    """공백을 지운 트래킹 번호."""
    return re.sub(r"\s+", "", value or "")


def tracking_problem(tracking_no: str) -> str | None:
    """트래킹 번호 검사. 문제가 없으면 None, 있으면 '없음'/'형식' 중 무엇인지 문구 꼬리."""
    value = normalize_tracking_no(tracking_no)
    if not value:
        return (
            "트래킹 넘버가 없어요. 에이셉은 이 번호로 물건을 찾아요. 구매 목록에서 적어 주세요."
        )
    if not _TRACKING_NO.match(value):
        return "트래킹 넘버 형식이 맞지 않아요(영문·숫자·- 8~40자). 구매 목록에서 고쳐 주세요."
    return None


def order_name(item: Item) -> str:
    """사람이 주문을 알아볼 이름: 핀둬둬 주문번호, 없으면 첫 물건 이름."""
    return item.order_label.strip() or item.order_no.strip() or item.name_en.strip() or "(이름 없음)"


def check_tracking(bundle: Bundle) -> list[str]:
    """에이셉은 핀둬둬 트래킹 번호로 입고된 물건을 신청서와 맞춘다. 없거나 틀리면 막는다.
    한 주문의 물건 줄은 같은 번호를 쓰므로 주문(주문번호)마다 한 번만 알린다."""
    problems = []
    for item in bundle.items:
        problem = tracking_problem(item.tracking_no)
        if problem:
            text = f"주문 {order_name(item)}: {problem}"
            if text not in problems:
                problems.append(text)
    return problems


def check_bundles(bundles: list[Bundle], usd_per_cny: Decimal) -> Check:
    """개인용 묶음 검사."""
    result = Check()
    if not bundles:
        result.errors.append("묶음이 없어요.")
        return result
    rate_ok = usd_per_cny is not None and Decimal(usd_per_cny) > 0
    if not rate_ok:
        result.errors.append("환율(1위안당 달러)이 없어요.")

    seen: set[str] = set()
    for bundle in bundles:
        label = "이 상자"  # 화면에 묶음번호를 보이지 않는다
        if not str(bundle.bundle_no).strip():
            result.errors.append("묶음번호가 비어 있어요.")
        elif bundle.bundle_no in seen:
            result.errors.append(f"{label}: 묶음번호가 겹쳐요. 같은 번호는 신청서 하나로 합쳐져요.")
        seen.add(bundle.bundle_no)

        if bundle.ship_method is not None and bundle.ship_method not in SHIP_METHODS:
            result.errors.append(f"{label}: 모르는 운송방법 번호예요({bundle.ship_method}).")

        if not bundle.items:
            result.errors.append(f"{label}: 물건이 없어요.")
            continue

        purposes = {item.purpose for item in bundle.items}
        if len(purposes) > 1:
            result.errors.append(f"{label}: 개인용과 판매용이 섞여 있어요. 용도마다 상자를 나눠 주세요.")
            continue
        if Purpose.BUSINESS in purposes:
            result.errors.append(
                f"{label}: 판매용은 사업자 통관 준비가 끝난 뒤에 만들어요. 지금은 개인용만 엑셀로 만들 수 있어요."
            )
            continue

        item_errors = []
        for n, item in enumerate(bundle.items, start=1):
            where = f"{label} {n}번째 물건"
            item_errors.extend(check_item(item, where))
        # 트래킹 번호 막힘은 주문마다 한 번만 알리고, 금액 알림은 그대로 보인다.
        result.errors.extend(check_tracking(bundle))
        if item_errors:
            result.errors.extend(item_errors)
            continue

        usd = bundle_goods_cny(bundle) * Decimal(usd_per_cny) if rate_ok else Decimal("0")
        if usd > DUTY_FREE_USD:
            result.warnings.append(
                f"{label}: 물건값과 중국 내 배송비가 약 {usd:.0f}달러예요. "
                f"{DUTY_FREE_USD:.0f}달러를 넘어서 관부가세가 붙어요."
            )

        qty_by_item: dict[str, int] = {}
        for item in bundle.items:
            key = item.url.strip() or item.name_en.strip().lower()
            qty_by_item[key] = qty_by_item.get(key, 0) + item.qty
        for item in bundle.items:
            key = item.url.strip() or item.name_en.strip().lower()
            if qty_by_item.pop(key, 0) >= SAME_ITEM_WARN_QTY:
                result.warnings.append(
                    f"{label}: '{item.name_en}'을 {SAME_ITEM_WARN_QTY}개 이상 담았어요. "
                    "에이셉이 간이통관(개인)으로 처리하고, 판매 목적으로 보일 수 있어요."
                )
    return result
