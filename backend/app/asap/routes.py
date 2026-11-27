"""에이셉 쪽 API: 신청 정보(/api/asap/settings)와 묶음(/api/bundles).

- 로그인한 사람의 것만 보고 바꾼다. 다른 계정의 묶음·주문은 '없음'(404)으로 답한다.
- 통관번호는 응답·오류 문구·로그에 넣지 않는다. 가린 값과 '적혀 있음' 여부만 준다.
- 판매용 묶음은 만들 수는 있지만 엑셀은 막는다(사업자 통관 준비 뒤). 판매용을 개인통관부호로 신청하는 길은 없다.
- 150달러를 넘어도 알리기만 한다. 묶음을 쪼개거나 금액을 낮추지 않는다.
- 주문서(orders)는 읽기만 하고, 묶음에 넣고 뺄 때 orders.bundle_id만 바꾼다.
"""

import re
from datetime import datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import models
from app.asap import service
from app.asap.excel import ExcelError, build_personal_ship_order
from app.asap.rules import SHIP_INCHEON, SHIP_PYEONGTAEK, Purpose, check_personal_customs_no
from app.auth import current_user
from app.db import get_session


class _QuietValidationRoute(APIRoute):
    """입력 형식 오류(422)에 보낸 값을 되돌려 주지 않는다(통관번호·주소가 응답에 남지 않게)."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def route(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError:
                raise HTTPException(422, "입력한 값을 다시 확인해 주세요.") from None

        return route


router = APIRouter(prefix="/api", route_class=_QuietValidationRoute)

EDITABLE_STATUSES = ("draft", "excel_made")  # 이 상태에서만 주문·항구를 바꾼다
LOCKED_MESSAGE = "에이셉에 이미 올린 묶음이라 바꿀 수 없어요."


# ---------------------------------------------------------------- 신청 정보


SETTING_FIELDS = (
    "recipient_name",
    "recipient_name_en",
    "zipcode",
    "address",
    "address_detail",
    "address_en",
    "address_detail_en",
    "phone",
)
FIELD_LIMITS = {
    "recipient_name": 50,
    "recipient_name_en": 100,
    "zipcode": 10,
    "address": 200,
    "address_detail": 200,
    "address_en": 200,
    "address_detail_en": 200,
    "phone": 30,
}


class SettingsIn(BaseModel):
    recipient_name: str | None = None
    recipient_name_en: str | None = None
    zipcode: str | None = None
    address: str | None = None
    address_detail: str | None = None
    address_en: str | None = None
    address_detail_en: str | None = None
    phone: str | None = None
    # 비어 오면 그대로 둔다. 형식 오류 문구에 번호를 넣지 않으려고 타입 검사도 직접 한다.
    personal_customs_no: Any = None


def _settings_out(row: models.AsapSettings | None) -> dict:
    data = {name: (getattr(row, name) if row else "") for name in SETTING_FIELDS}
    customs = row.personal_customs_no if row else ""
    business = row.business_no if row else ""
    data.update(
        personal_customs_no_masked=service.mask_number(customs),
        has_personal_customs_no=bool(customs),
        business_no_masked=service.mask_number(business),
        has_business_no=bool(business),
        last_ship_method=row.last_ship_method if row else None,
    )
    return data


@router.get("/asap/settings")
def get_asap_settings(
    user: models.User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    return _settings_out(session.get(models.AsapSettings, user.id))


@router.put("/asap/settings")
def put_asap_settings(
    body: SettingsIn, user: models.User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    row = session.get(models.AsapSettings, user.id)
    if row is None:
        row = models.AsapSettings(user_id=user.id)
        session.add(row)

    for name in SETTING_FIELDS:
        value = getattr(body, name)
        if value is None:
            continue
        value = value.strip()
        if len(value) > FIELD_LIMITS[name]:
            raise HTTPException(400, f"'{service.FIELD_LABELS[name]}'이 너무 길어요({FIELD_LIMITS[name]}자까지).")
        setattr(row, name, value)

    raw = body.personal_customs_no
    if raw is not None:
        if not isinstance(raw, str):
            raise HTTPException(400, "개인통관고유부호 형식이 맞지 않아요(P와 숫자 12자리).")
        customs = re.sub(r"[\s-]", "", raw).upper()
        if customs:
            if check_personal_customs_no(customs):
                raise HTTPException(400, "개인통관고유부호 형식이 맞지 않아요(P와 숫자 12자리).")
            row.personal_customs_no = customs

    session.commit()
    return _settings_out(row)


# ---------------------------------------------------------------- 묶음


class BundleIn(BaseModel):
    purpose: str = Purpose.PERSONAL.value


class BundleUpdate(BaseModel):
    ship_method: int | None = None
    note: str | None = Field(default=None, max_length=2000)
    status: str | None = None


class OrderIds(BaseModel):
    order_ids: list[int] = Field(min_length=1, max_length=200)


def _get_bundle(session: Session, user: models.User, bundle_id: int) -> models.Bundle:
    bundle = session.scalar(
        select(models.Bundle)
        .where(models.Bundle.id == bundle_id, models.Bundle.owner_id == user.id)
        .options(selectinload(models.Bundle.orders).selectinload(models.Order.items))
    )
    if bundle is None:
        raise HTTPException(404, "묶음을 찾을 수 없어요.")
    return bundle


def _require_editable(bundle: models.Bundle) -> None:
    if bundle.status not in EDITABLE_STATUSES:
        raise HTTPException(400, LOCKED_MESSAGE)


def _mark_changed(bundle: models.Bundle) -> None:
    """엑셀을 받은 뒤 내용이 바뀌면 다시 받게 한다."""
    if bundle.status == "excel_made":
        bundle.status = "draft"


def _next_bundle_no(session: Session, user: models.User) -> str:
    prefix = datetime.now().strftime("%y%m%d") + "-"
    existing = session.scalars(
        select(models.Bundle.bundle_no).where(
            models.Bundle.owner_id == user.id, models.Bundle.bundle_no.like(prefix + "%")
        )
    ).all()
    numbers = [int(no[len(prefix) :]) for no in existing if no[len(prefix) :].isdigit()]
    return f"{prefix}{max(numbers, default=0) + 1}"


@router.get("/bundles")
def list_bundles(user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> list[dict]:
    bundles = session.scalars(
        select(models.Bundle)
        .where(models.Bundle.owner_id == user.id)
        .options(selectinload(models.Bundle.orders).selectinload(models.Order.items))
        .order_by(models.Bundle.id.desc())
    ).all()
    return [service.bundle_summary(b) for b in bundles]


@router.post("/bundles", status_code=201)
def create_bundle(
    body: BundleIn, user: models.User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    if body.purpose not in (Purpose.PERSONAL, Purpose.BUSINESS):
        raise HTTPException(400, "용도는 개인용이나 판매용이어야 해요.")
    bundle = models.Bundle(owner_id=user.id, bundle_no=_next_bundle_no(session, user), purpose=body.purpose)
    session.add(bundle)
    session.commit()
    session.expire_all()
    return service.bundle_summary(_get_bundle(session, user, bundle.id))


def _detail(session: Session, user: models.User, bundle_id: int) -> dict:
    session.expire_all()  # 커밋 뒤에도 묶음에 든 주문 목록을 새로 읽는다(expire_on_commit=False)
    bundle = _get_bundle(session, user, bundle_id)
    settings = session.get(models.AsapSettings, user.id)
    available = session.scalars(
        select(models.Order)
        .where(
            models.Order.owner_id == user.id,
            models.Order.purpose == bundle.purpose,
            models.Order.bundle_id.is_(None),
            models.Order.status.in_(service.BUNDLEABLE_ORDER_STATUSES),
        )
        .options(selectinload(models.Order.items))
        .order_by(models.Order.id.desc())
    ).all()
    return service.bundle_detail(bundle, settings, list(available))


@router.get("/bundles/{bundle_id}")
def get_bundle(
    bundle_id: int, user: models.User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    return _detail(session, user, bundle_id)


@router.put("/bundles/{bundle_id}")
def update_bundle(
    bundle_id: int,
    body: BundleUpdate,
    user: models.User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    bundle = _get_bundle(session, user, bundle_id)
    fields = body.model_fields_set

    if "ship_method" in fields and body.ship_method != bundle.ship_method:
        _require_editable(bundle)
        if body.ship_method is not None and body.ship_method not in (SHIP_INCHEON, SHIP_PYEONGTAEK):
            raise HTTPException(400, "항구는 해운인천(29)이나 평택해운(31)만 고를 수 있어요.")
        bundle.ship_method = body.ship_method
        _mark_changed(bundle)

    if "note" in fields and body.note is not None:
        bundle.note = body.note.strip()

    if "status" in fields and body.status is not None and body.status != bundle.status:
        allowed = {("excel_made", "applied"), ("applied", "excel_made")}
        if (bundle.status, body.status) not in allowed:
            if body.status == "applied":
                raise HTTPException(400, "엑셀을 먼저 받아 주세요.")
            raise HTTPException(400, "지금은 그 상태로 바꿀 수 없어요.")
        bundle.status = body.status

    session.commit()
    return _detail(session, user, bundle_id)


@router.delete("/bundles/{bundle_id}")
def delete_bundle(
    bundle_id: int, user: models.User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    bundle = _get_bundle(session, user, bundle_id)
    if bundle.status != "draft":
        raise HTTPException(400, "엑셀을 받기 전(모으는 중)인 묶음만 지울 수 있어요.")
    for order in bundle.orders:
        order.bundle_id = None
    session.flush()
    session.delete(bundle)
    session.commit()
    return {"ok": True}


@router.post("/bundles/{bundle_id}/orders")
def add_orders(
    bundle_id: int,
    body: OrderIds,
    user: models.User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    bundle = _get_bundle(session, user, bundle_id)
    _require_editable(bundle)
    orders = session.scalars(
        select(models.Order).where(models.Order.id.in_(body.order_ids), models.Order.owner_id == user.id)
    ).all()
    if len(orders) != len(set(body.order_ids)):
        raise HTTPException(404, "주문을 찾을 수 없어요.")

    changed = False
    for order in orders:
        if order.bundle_id == bundle.id:
            continue
        if order.bundle_id is not None:
            raise HTTPException(400, f"주문 {service.order_label(order)}은 이미 다른 묶음에 들어 있어요.")
        if order.purpose != bundle.purpose:
            raise HTTPException(400, "용도가 다른 주문은 넣을 수 없어요. 개인용과 판매용은 묶음을 나눠 주세요.")
        if order.status not in service.BUNDLEABLE_ORDER_STATUSES:
            raise HTTPException(400, f"주문 {service.order_label(order)}은 아직 결제한 주문이 아니에요.")
        order.bundle_id = bundle.id
        changed = True
    if changed:
        _mark_changed(bundle)
    session.commit()
    return _detail(session, user, bundle_id)


@router.delete("/bundles/{bundle_id}/orders/{order_id}")
def remove_order(
    bundle_id: int,
    order_id: int,
    user: models.User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    bundle = _get_bundle(session, user, bundle_id)
    _require_editable(bundle)
    order = next((o for o in bundle.orders if o.id == order_id), None)
    if order is None:
        raise HTTPException(404, "이 묶음에 그 주문이 없어요.")
    order.bundle_id = None
    _mark_changed(bundle)
    session.commit()
    return _detail(session, user, bundle_id)


@router.post("/bundles/{bundle_id}/excel")
def download_excel(
    bundle_id: int, user: models.User = Depends(current_user), session: Session = Depends(get_session)
) -> Response:
    bundle = _get_bundle(session, user, bundle_id)
    _require_editable(bundle)
    if bundle.purpose != Purpose.PERSONAL:
        return _excel_error([service.BUSINESS_NOT_READY])

    settings = session.get(models.AsapSettings, user.id)
    previous = settings.last_ship_method if settings else None
    rule_bundle, problems = service.to_rule_bundle(bundle)
    if problems:
        return _excel_error(problems)
    try:
        result = build_personal_ship_order(
            [rule_bundle],
            recipient=service.recipient_of(settings),
            customs_no=settings.personal_customs_no if settings else "",
            usd_per_cny=service.usd_per_cny(),
            previous_ship_method=previous,
        )
    except ExcelError as e:
        return _excel_error(e.problems)

    method = result.ship_methods[bundle.bundle_no]
    if settings is None:  # build가 수취인 검사로 막으므로 여기 오지 않는다
        raise HTTPException(400, "신청 정보를 먼저 적어 주세요.")
    # 이 묶음의 항구를 고정해 두어 다시 받아도 같은 항구가 되게 하고, 다음 묶음은 다른 항구가 기본이 되게 한다.
    bundle.ship_method = method
    settings.last_ship_method = method
    if bundle.status == "draft":
        bundle.status = "excel_made"
    session.commit()

    return Response(
        content=result.content,
        media_type="application/vnd.ms-excel",
        headers={"Content-Disposition": f'attachment; filename="asap_{bundle.bundle_no}.xls"'},
    )


def _excel_error(problems: list[str]) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": "\n".join(problems), "problems": problems})
