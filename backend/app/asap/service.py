"""묶음 API가 쓰는 변환과 계산. DB 표 → rules의 Bundle/Item/Recipient, 응답 모양 만들기."""

import json
from decimal import Decimal

from app import models
from app.asap.rules import (
    SHIP_METHODS,
    Bundle,
    Item,
    Purpose,
    Recipient,
    check_bundles,
    check_personal_customs_no,
    check_recipient,
    next_ship_method,
    normalize_tracking_no,
    tracking_problem,
)
from app.asap.excel import ExcelError, ShipOrderExcel, build_personal_ship_order
from app.config import get_settings

# 묶음에 넣을 수 있는 주문 상태. 1단계는 이미 결제한 주문(paid)만 적는다.
BUNDLEABLE_ORDER_STATUSES = ("paid",)

BUSINESS_NOT_READY = "판매용은 사업자 통관 준비가 끝난 뒤에 엑셀로 만들어요. 지금은 개인용만 받을 수 있어요."
NO_CUSTOMS_NO = "개인통관고유부호가 없어요. 신청 정보에서 적어 주세요."

FIELD_LABELS = {
    "recipient_name": "수취인",
    "recipient_name_en": "수취인영문",
    "zipcode": "우편번호",
    "address": "주소",
    "address_detail": "상세주소",
    "address_en": "영문주소",
    "address_detail_en": "영문상세주소",
    "phone": "연락처",
}


def mask_number(value: str) -> str:
    """통관번호·사업자번호를 끝 3자리만 남기고 가린다. P000000000123 → P*********123."""
    value = value or ""
    if not value:
        return ""
    if len(value) <= 4:
        return "*" * len(value)
    if value[0].isalpha():
        return value[0] + "*" * (len(value) - 4) + value[-3:]
    return "*" * (len(value) - 3) + value[-3:]


def usd_per_cny() -> Decimal:
    return Decimal(str(get_settings().usd_per_cny))


def money(value: Decimal | None) -> str:
    return f"{Decimal(value or 0):.2f}"


def order_label(order: models.Order) -> str:
    """사람이 주문을 알아볼 이름: 핀둬둬 주문번호, 없으면 첫 물건 이름."""
    if order.pdd_order_no.strip():
        return order.pdd_order_no.strip()
    first = order.items[0] if order.items else None
    name = (first.name_en or first.title).strip() if first else ""
    return name or f"#{order.id}"


def order_tracking_problem(order: models.Order) -> str | None:
    """트래킹 번호가 없거나 형식이 틀리면 'missing' / 'invalid'."""
    if not normalize_tracking_no(order.tracking_no):
        return "missing"
    if tracking_problem(order.tracking_no):
        return "invalid"
    return None


def order_goods_cny(order: models.Order) -> Decimal:
    """물건값 + 중국 내 배송비(위안). 150달러 알림과 같은 기준."""
    goods = sum((Decimal(i.unit_price_cny) * i.qty for i in order.items), Decimal("0"))
    return goods + Decimal(order.local_shipping_cny or 0)


def bundle_total_cny(bundle: models.Bundle) -> Decimal:
    return sum((order_goods_cny(o) for o in bundle.orders), Decimal("0"))


RECIPIENT_FIELDS = (
    "recipient_name",
    "recipient_name_en",
    "zipcode",
    "address",
    "address_detail",
    "address_en",
    "address_detail_en",
    "phone",
)


def uses_saved_address(settings: models.AsapSettings | None) -> bool:
    """에이셉에 저장된 배송지를 쓰는가(기본). 수취인 칸을 하나도 적지 않았으면 그렇다.
    직접 적기를 고르면(한 칸이라도 적으면) 지금처럼 모든 칸이 있어야 한다."""
    if settings is None:
        return True
    return not any((getattr(settings, name) or "").strip() for name in RECIPIENT_FIELDS)


def recipient_for_excel(settings: models.AsapSettings | None) -> Recipient | None:
    """엑셀에 적을 수취인. 저장된 배송지를 쓰면 None(AF~AM 비움)."""
    return None if uses_saved_address(settings) else recipient_of(settings)


def recipient_problems(settings: models.AsapSettings | None) -> list[str]:
    return [] if uses_saved_address(settings) else check_recipient(recipient_of(settings))


def recipient_of(settings: models.AsapSettings | None) -> Recipient:
    s = settings
    return Recipient(
        name=s.recipient_name if s else "",
        name_en=s.recipient_name_en if s else "",
        zipcode=s.zipcode if s else "",
        address=s.address if s else "",
        address_detail=s.address_detail if s else "",
        phone=s.phone if s else "",
        address_en=s.address_en if s else "",
        address_detail_en=s.address_detail_en if s else "",
    )


def _purpose(value: str) -> Purpose:
    try:
        return Purpose(value)
    except ValueError:
        return Purpose.BUSINESS  # 모르는 용도는 개인통관으로 보내지 않는다


def to_rule_bundle(bundle: models.Bundle) -> tuple[Bundle, list[str]]:
    """DB 묶음 → 엑셀용 묶음. 주문의 운송장·주문번호는 그 주문의 모든 물건 줄에,
    중국 내 배송비는 첫 물건 줄에만 적어 두 번 세지 않는다."""
    problems = []
    items: list[Item] = []
    for order in sorted(bundle.orders, key=lambda o: o.id):
        if not order.items:
            problems.append(f"주문 {order_label(order)}에 물건이 없어요.")
            continue
        for n, row in enumerate(order.items):
            items.append(
                Item(
                    purpose=_purpose(order.purpose),
                    name_en=row.name_en or "",
                    hs_no=row.hs_no,  # type: ignore[arg-type]  # 비었으면 검사에서 막는다
                    hs_name=row.hs_name or "",
                    unit_price_cny=Decimal(row.unit_price_cny),
                    qty=row.qty,
                    url=row.url or "",
                    tracking_no=order.tracking_no or "",
                    order_no=order.pdd_order_no or "",
                    image_url=row.image_url or "",
                    color=row.color or "",
                    size=row.size or "",
                    option3=row.option3 or "",
                    option4=row.option4 or "",
                    local_shipping_cny=Decimal(order.local_shipping_cny or 0) if n == 0 else Decimal("0"),
                    memo=row.memo or "",
                    order_label=order_label(order),
                )
            )
    return Bundle(bundle_no=bundle.bundle_no, items=items, ship_method=bundle.ship_method), problems


def effective_ship_method(bundle: models.Bundle, settings: models.AsapSettings | None) -> int:
    if bundle.ship_method is not None:
        return bundle.ship_method
    return next_ship_method(settings.last_ship_method if settings else None)


def bundle_check(bundle: models.Bundle, settings: models.AsapSettings | None) -> dict:
    """엑셀을 받기 전 검사. errors가 있으면 엑셀을 받을 수 없다."""
    errors: list[str] = []
    warnings: list[str] = []
    missing: list[str] = []

    if bundle.purpose != Purpose.PERSONAL:
        errors.append(BUSINESS_NOT_READY)
    else:
        customs = settings.personal_customs_no if settings else ""
        if not customs:
            missing.append(NO_CUSTOMS_NO)
        elif check_personal_customs_no(customs):
            missing.append(check_personal_customs_no(customs) or "")
        missing.extend(recipient_problems(settings))

        rule_bundle, problems = to_rule_bundle(bundle)
        errors.extend(problems)
        if rule_bundle.items:
            check = check_bundles([rule_bundle], usd_per_cny())
            errors.extend(check.errors)
            warnings.extend(check.warnings)
        elif not problems:
            errors.append("묶음에 주문이 없어요. 아래에서 주문을 넣어 주세요.")

    return {
        "errors": errors,
        "warnings": warnings,
        "missing": missing,
        "can_download": not errors and not missing and bundle.status in ("draft", "excel_made"),
    }


def ai_unreviewed(row: models.OrderItem) -> bool:
    """AI가 채우고 사람이 아직 확인하지 않은 세관용 칸(영문상품명·품목번호 등)이 있는가. 엑셀을 막지는 않는다."""
    try:
        value = json.loads(row.ai_filled or "[]")
    except ValueError:
        return False
    return bool(value) if isinstance(value, list) else False


def item_out(row: models.OrderItem) -> dict:
    return {
        "id": row.id,
        "title": row.title,
        "name_en": row.name_en,
        "hs_no": row.hs_no,
        "hs_name": row.hs_name,
        "unit_price_cny": money(row.unit_price_cny),
        "qty": row.qty,
        "color": row.color,
        "size": row.size,
        "image_url": row.image_url,
        "ai_unreviewed": ai_unreviewed(row),
    }


def order_out(order: models.Order) -> dict:
    return {
        "id": order.id,
        "purpose": order.purpose,
        "status": order.status,
        "pdd_order_no": order.pdd_order_no,
        "carrier": order.carrier,
        "tracking_no": normalize_tracking_no(order.tracking_no),
        "tracking_problem": order_tracking_problem(order),
        "local_shipping_cny": money(order.local_shipping_cny),
        "total_cny": money(order_goods_cny(order)),
        "note": order.note,
        "items": [item_out(i) for i in order.items],
    }


def bundle_summary(bundle: models.Bundle) -> dict:
    total = bundle_total_cny(bundle)
    return {
        "id": bundle.id,
        "bundle_no": bundle.bundle_no,
        "purpose": bundle.purpose,
        "status": bundle.status,
        "ship_method": bundle.ship_method,
        "note": bundle.note,
        "order_count": len(bundle.orders),
        "item_count": sum(len(o.items) for o in bundle.orders),
        # 트래킹 번호가 없거나 틀린 주문 수. 있으면 엑셀을 받을 수 없다.
        "tracking_problem_count": sum(1 for o in bundle.orders if order_tracking_problem(o)),
        "total_cny": money(total),
        "approx_usd": f"{total * usd_per_cny():.0f}",
        "created_at": bundle.created_at.isoformat() if bundle.created_at else None,
    }


def bundle_detail(
    bundle: models.Bundle, settings: models.AsapSettings | None, available: list[models.Order]
) -> dict:
    method = effective_ship_method(bundle, settings)
    data = bundle_summary(bundle)
    data.update(
        orders=[order_out(o) for o in sorted(bundle.orders, key=lambda o: o.id)],
        available_orders=[order_out(o) for o in available],
        effective_ship_method=method,
        ship_method_name=SHIP_METHODS.get(method, str(method)),
        ship_method_auto=bundle.ship_method is None,
        last_ship_method=settings.last_ship_method if settings else None,
        check=bundle_check(bundle, settings),
        # 세관용 정보를 AI가 채우고 아직 확인하지 않은 물건 수(알림만, 막지 않음)
        unreviewed_item_count=sum(1 for o in bundle.orders for i in o.items if ai_unreviewed(i)),
    )
    return data


def build_excel(bundle: models.Bundle, settings: models.AsapSettings | None) -> tuple[ShipOrderExcel, int]:
    """그 묶음의 엑셀과 운송방법. DB는 바꾸지 않는다. 막히면 ExcelError."""
    if bundle.purpose != Purpose.PERSONAL:
        raise ExcelError([BUSINESS_NOT_READY])
    rule_bundle, problems = to_rule_bundle(bundle)
    if problems:
        raise ExcelError(problems)
    result = build_personal_ship_order(
        [rule_bundle],
        recipient=recipient_for_excel(settings),
        customs_no=settings.personal_customs_no if settings else "",
        usd_per_cny=usd_per_cny(),
        previous_ship_method=settings.last_ship_method if settings else None,
    )
    return result, result.ship_methods[bundle.bundle_no]
