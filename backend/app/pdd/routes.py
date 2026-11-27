"""핀둬둬 쪽 API. 주소는 /api/orders/..., /api/pdd/... 를 쓴다.

구매 목록(주문서) = 핀둬둬 주문 1건. 1단계는 이미 결제한 주문을 사람이 적는다(status paid).
- 자기 주문만 본다. 다른 계정 주문은 404.
- bundle_id(묶음)는 asap 담당이 바꾼다. 이 API는 읽기만 한다.
- 묶음에 든 주문은 용도를 바꾸거나 지울 수 없다(한 묶음에 개인용·판매용이 섞이지 않게).
- 영문상품명·품목번호는 비어도 저장한다. 엑셀을 만들 때 asap가 막고, 목록에는 빈 칸을 알린다.
"""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import models
from app.auth import current_user
from app.db import get_session

router = APIRouter(prefix="/api")

Purpose = Literal["personal", "business"]
CENT = Decimal("0.01")

PURPOSE_LOCKED = "묶음에 들어간 주문은 용도를 바꿀 수 없어요. 묶음에서 먼저 빼 주세요."
DELETE_LOCKED = "묶음에 들어간 주문은 지울 수 없어요. 묶음에서 먼저 빼 주세요."
NOT_FOUND = "주문을 찾지 못했어요"


class ItemIn(BaseModel):
    title: str = Field("", max_length=300)
    name_en: str = Field("", max_length=200)
    hs_no: int | None = Field(None, gt=0)
    hs_name: str = Field("", max_length=100)
    unit_price_cny: Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)]
    qty: int = Field(1, ge=1, le=9999)
    url: str = Field("", max_length=500)
    image_url: str = Field("", max_length=500)
    color: str = Field("", max_length=100)
    size: str = Field("", max_length=100)
    option3: str = Field("", max_length=100)
    option4: str = Field("", max_length=100)
    memo: str = Field("", max_length=300)


class OrderIn(BaseModel):
    purpose: Purpose = "personal"
    pdd_order_no: str = Field("", max_length=50)
    carrier: str = Field("", max_length=50)
    tracking_no: str = Field("", max_length=50)
    local_shipping_cny: Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)] = Decimal("0")
    service_fee_cny: Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)] = Decimal("0")
    paid_total_cny: Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)] | None = None
    note: str = Field("", max_length=2000)
    items: list[ItemIn] = Field(min_length=1, max_length=100)


ITEM_FIELDS = list(ItemIn.model_fields)
STR_ITEM_FIELDS = [f for f in ITEM_FIELDS if f not in ("hs_no", "unit_price_cny", "qty")]


def _money(value: Decimal | None) -> str | None:
    return None if value is None else str(Decimal(value).quantize(CENT))


def _excel_missing(order: models.Order) -> list[str]:
    """에이셉 엑셀에 꼭 필요한데 빈 칸 이름."""
    missing = []
    if any(not item.name_en.strip() for item in order.items):
        missing.append("영문상품명")
    if any(item.hs_no is None for item in order.items):
        missing.append("품목번호")
    return missing


def _item_out(item: models.OrderItem) -> dict:
    out = {f: getattr(item, f) for f in ITEM_FIELDS}
    out["id"] = item.id
    out["unit_price_cny"] = _money(item.unit_price_cny)
    out["line_total_cny"] = _money(item.unit_price_cny * item.qty)
    return out


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _order_out(order: models.Order) -> dict:
    items_total = sum((i.unit_price_cny * i.qty for i in order.items), Decimal("0"))
    return {
        "id": order.id,
        "purpose": order.purpose,
        "status": order.status,
        "pdd_order_no": order.pdd_order_no,
        "carrier": order.carrier,
        "tracking_no": order.tracking_no,
        "local_shipping_cny": _money(order.local_shipping_cny),
        "service_fee_cny": _money(order.service_fee_cny),
        "paid_total_cny": _money(order.paid_total_cny),
        "note": order.note,
        "bundle_id": order.bundle_id,
        "bundle_no": order.bundle.bundle_no if order.bundle else None,
        "items": [_item_out(i) for i in order.items],
        "items_total_cny": _money(items_total),
        "total_cny": _money(items_total + (order.local_shipping_cny or Decimal("0"))),
        "excel_missing": _excel_missing(order),
        "created_at": _iso(order.created_at),
        "updated_at": _iso(order.updated_at),
    }


def _load_options():
    return (selectinload(models.Order.items), selectinload(models.Order.bundle))


def _get_own(session: Session, user: models.User, order_id: int) -> models.Order:
    order = session.scalar(
        select(models.Order)
        .where(models.Order.id == order_id, models.Order.owner_id == user.id)
        .options(*_load_options())
    )
    if order is None:
        raise HTTPException(404, NOT_FOUND)
    return order


def _apply(order: models.Order, body: OrderIn) -> None:
    """주문 칸과 물건 목록을 통째로 바꾼다. bundle_id와 status는 건드리지 않는다."""
    order.purpose = body.purpose
    order.pdd_order_no = body.pdd_order_no.strip()
    order.carrier = body.carrier.strip()
    order.tracking_no = body.tracking_no.strip()
    order.local_shipping_cny = body.local_shipping_cny
    order.service_fee_cny = body.service_fee_cny
    order.paid_total_cny = body.paid_total_cny
    order.note = body.note
    order.items.clear()
    for item in body.items:
        values = item.model_dump()
        for f in STR_ITEM_FIELDS:
            values[f] = values[f].strip()
        order.items.append(models.OrderItem(**values))


@router.get("/orders")
def list_orders(
    purpose: Purpose | None = None,
    status: str | None = Query(None, max_length=20),
    unbundled: bool = False,
    user: models.User = Depends(current_user),
    session: Session = Depends(get_session),
) -> list[dict]:
    query = select(models.Order).where(models.Order.owner_id == user.id).options(*_load_options())
    if purpose:
        query = query.where(models.Order.purpose == purpose)
    if status:
        query = query.where(models.Order.status == status)
    if unbundled:
        query = query.where(models.Order.bundle_id.is_(None))
    query = query.order_by(models.Order.created_at.desc(), models.Order.id.desc())
    return [_order_out(o) for o in session.scalars(query)]


@router.post("/orders", status_code=201)
def create_order(
    body: OrderIn, user: models.User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    order = models.Order(owner_id=user.id, status="paid")
    _apply(order, body)
    session.add(order)
    session.commit()
    return _order_out(_get_own(session, user, order.id))


@router.get("/orders/{order_id}")
def get_order(order_id: int, user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    return _order_out(_get_own(session, user, order_id))


@router.put("/orders/{order_id}")
def update_order(
    order_id: int,
    body: OrderIn,
    user: models.User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    order = _get_own(session, user, order_id)
    if order.bundle_id is not None and body.purpose != order.purpose:
        raise HTTPException(409, PURPOSE_LOCKED)
    _apply(order, body)
    session.commit()
    session.expire_all()
    return _order_out(_get_own(session, user, order_id))


@router.delete("/orders/{order_id}", status_code=204)
def delete_order(order_id: int, user: models.User = Depends(current_user), session: Session = Depends(get_session)):
    order = _get_own(session, user, order_id)
    if order.bundle_id is not None:
        raise HTTPException(409, DELETE_LOCKED)
    session.delete(order)
    session.commit()
    return Response(status_code=204)
