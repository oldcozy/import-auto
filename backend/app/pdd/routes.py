"""핀둬둬 쪽 API. 주소는 /api/orders/..., /api/pdd/... 를 쓴다.

구매 목록(주문서) = 핀둬둬 주문 1건. 1단계는 이미 결제한 주문을 사람이 적는다(status paid).
- 자기 주문만 본다. 다른 계정 주문은 404.
- bundle_id(묶음)는 asap 담당이 바꾼다. 이 API는 읽기만 한다.
- 묶음에 든 주문은 용도를 바꾸거나 지울 수 없다(한 묶음에 개인용·판매용이 섞이지 않게).
- 영문상품명·품목번호는 비어도 저장한다. 엑셀을 만들 때 asap가 막고, 목록에는 빈 칸을 알린다.
"""

import json
import re
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import models
from app.agent import jobs
from app.auth import current_user
from app.config import get_settings as app_settings
from app.db import get_session
from app.pdd import common, fill

router = APIRouter(prefix="/api")

Purpose = Literal["personal", "business"]
CENT = Decimal("0.01")

NO_TRACKING = "no_tracking"  # imports.NO_TRACKING_STATUS와 같다(배송 완료인데 트래킹을 끝내 못 읽은 주문)
PURPOSE_LOCKED ="상자에 들어간 물건은 용도를 바꿀 수 없어요. 상자에서 먼저 빼 주세요."
DELETE_LOCKED = "상자에 들어간 물건은 지울 수 없어요. 상자에서 먼저 빼 주세요."
PAY_LOCKED = "결제 진행 중이거나 결과 확인이 필요한 주문은 고칠 수 없어요"
# 결제(고르기 → 승인)에서 온 주문서 중 고치기·지우기를 막는 상태. Aside 결제 작업이 대조하는 내용이 바뀌지 않게 한다.
PAY_LOCKED_STATUSES = ("approved", "paying", "needs_check")
NOT_FOUND = "주문을 찾지 못했어요"
TRACKING_INVALID = "트래킹 넘버는 영문과 숫자로 적어요(예: SF1234567890)"
# 에이셉은 핀둬둬 운송장 번호로 입고를 찾는다. 창고 메모(괄호)는 에이셉이 붙이므로 우리는 번호만 적는다.
TRACKING_RE = re.compile(r"^[A-Za-z0-9-]{8,40}$")


def normalize_tracking(value: str) -> str:
    """앞뒤·가운데 공백을 지우고 모양을 확인한다. 비어 있으면 그대로 둔다(발송 전 주문)."""
    cleaned = re.sub(r"\s+", "", value)
    if cleaned and not TRACKING_RE.fullmatch(cleaned):
        raise HTTPException(400, TRACKING_INVALID)
    return cleaned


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
    # 짧은 한국어 이름(어머니 화면용). 도우미가 채우고 사람이 고칠 수 있다(고치면 edited_fields라 다시 덮지 않음)
    name_ko: str = Field("", max_length=100)


class OrderIn(BaseModel):
    purpose: Purpose = "personal"
    pdd_order_no: str = Field("", max_length=50)
    carrier: str = Field("", max_length=50)
    tracking_no: str = Field("", max_length=100)  # 공백을 지운 뒤 40자 이하인지 따로 본다
    local_shipping_cny: Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)] = Decimal("0")
    service_fee_cny: Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)] = Decimal("0")
    paid_total_cny: Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)] | None = None
    note: str = Field("", max_length=2000)
    items: list[ItemIn] = Field(min_length=1, max_length=100)


ITEM_FIELDS = list(ItemIn.model_fields)
STR_ITEM_FIELDS = [f for f in ITEM_FIELDS if f not in ("hs_no", "unit_price_cny", "qty")]


def _krw(cny: Decimal) -> int | None:
    """위안 → 원(10원 단위). config.krw_per_cny가 없거나 0이면 None."""
    try:
        rate = Decimal(str(app_settings().krw_per_cny or 0))
    except (InvalidOperation, ValueError, AttributeError):
        return None
    if rate <= 0 or cny <= 0:
        return None
    return int((cny * rate / 10).quantize(Decimal("1"))) * 10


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


ORDER_FIELDS = [f for f in OrderIn.model_fields if f != "items"]


def _load_list(text: str | None) -> list[str]:
    try:
        value = json.loads(text or "[]")
    except ValueError:
        return []
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def _dump_list(values) -> str:
    return json.dumps(sorted(set(values)), ensure_ascii=False)


def _norm(value):
    return str(Decimal(value).quantize(CENT)) if isinstance(value, Decimal) else value


def _item_out(item: models.OrderItem) -> dict:
    out = {f: getattr(item, f) for f in ITEM_FIELDS}
    out["id"] = item.id
    out["ai_filled"] = _load_list(item.ai_filled)
    out["unit_price_cny"] = _money(item.unit_price_cny)
    out["line_total_cny"] = _money(item.unit_price_cny * item.qty)
    return out


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


TRACKING_LATE_DAYS = 5


def _tracking_late(order: models.Order) -> bool:
    if order.tracking_no or order.status != "paid":
        return False
    paid_at = order.approved_at or order.created_at
    return bool(paid_at) and jobs.now() - paid_at > timedelta(days=TRACKING_LATE_DAYS)


def paying_order_ids(session: Session, owner_id: int) -> set[int]:
    """pdd_pay 작업이 queued/running인 주문서 id."""
    out: set[int] = set()
    for job in session.scalars(
        select(models.Job).where(
            models.Job.owner_id == owner_id, models.Job.kind == "pdd_pay", models.Job.status.in_(jobs.ACTIVE)
        )
    ):
        order_id = jobs.loads(job.payload).get("order_id")
        if isinstance(order_id, int):
            out.add(order_id)
    return out


def _pay_locked(order: models.Order, paying: set[int]) -> bool:
    return order.status in PAY_LOCKED_STATUSES or order.id in paying


def _order_out(order: models.Order, paying: set[int] | frozenset = frozenset()) -> dict:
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
        # 묶음 상태(draft…received)와 에이셉 신청서 번호(GR…). 카드의 '신청함(GR…)'·'받음' 배지에 쓴다.
        "bundle_status": order.bundle.status if order.bundle else None,
        "asap_request_no": order.bundle.asap_request_no if order.bundle else "",
        # 에이셉에 신청한 묶음에 든 주문(세관 신고가 끝남). '묶음 안 됨'·'영문 이름·품목 비었음'에서 빠진다.
        "applied": common.is_applied(order),
        "tracking_missing": not order.tracking_no,
        # 결제하고 5일이 지나도 운송장 번호가 없음(판매자가 안 보냈을 수 있음). 그 전에는 '운송장 기다림'(정상)
        "tracking_late": _tracking_late(order),
        "items": [_item_out(i) for i in order.items],
        "items_total_cny": _money(items_total),
        "total_cny": _money(items_total + (order.local_shipping_cny or Decimal("0"))),
        # 화면의 '약 ○원'(10원 단위, 환율 설정이 없으면 None). 막는 데는 쓰지 않는다
        "total_krw": _krw(items_total + (order.local_shipping_cny or Decimal("0"))),
        "excel_missing": _excel_missing(order),
        "source": order.source,
        "delivery_status": order.delivery_status,
        "synced_at": _iso(order.synced_at),
        # 자동으로 채운 칸이 있는가(물건 줄의 ai_filled). 사람이 따로 확인하지 않아도 된다(2026-11-29 사용자)
        "needs_review": any(_load_list(i.ai_filled) for i in order.items),
        # 영문 이름·품목이 비어 채워야 신청할 수 있다(fill.needs_fields). 화면 '영문 이름·품목이 비었어요'
        "needs_fields": fill.needs_fields(order),
        # 비어 있지 않으면 고치기·지우기를 막는다(화면은 이 문구를 보인다).
        "locked_reason": PAY_LOCKED if _pay_locked(order, paying) else "",
        # 결제를 누르지 않고 멈춘 고르기 주문(checkout.pay_retryable과 같은 규칙): [다시 결제하기]·[고르기로 되돌리기]
        "can_retry_pay": order.status == "failed" and order.source == "pick" and order.approved_total_cny is not None,
        # 배송 완료인데 트래킹 넘버를 끝내 못 읽음(imports.NO_TRACKING_STATUS). 관리자 화면에 '트래킹 없음, 확인 필요'
        "no_tracking": order.status == NO_TRACKING,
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
    tracking_no = normalize_tracking(body.tracking_no)  # 틀리면 아무것도 바꾸기 전에 400
    order.purpose = body.purpose
    order.pdd_order_no = body.pdd_order_no.strip()
    order.carrier = body.carrier.strip()
    order.tracking_no = tracking_no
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
    tracking: Literal["missing"] | None = None,
    missing: Literal["fields"] | None = None,
    sent: Literal["applied", "received"] | None = None,
    limit: int | None = Query(None, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: models.User = Depends(current_user),
    session: Session = Depends(get_session),
) -> list[dict]:
    """구매 목록. limit을 주면 거른 뒤 offset부터 limit건(화면 '더 보기'). 건수는 /orders/counts가 같은 기준으로 센다."""
    query = select(models.Order).where(models.Order.owner_id == user.id).options(*_load_options())
    if purpose:
        query = query.where(models.Order.purpose == purpose)
    if status:
        query = query.where(models.Order.status == status)
    else:  # [고르기로 되돌리기]로 취소한 주문서는 목록에 보이지 않는다
        query = query.where(models.Order.status != "cancelled")
        if not user.is_admin:  # 트래킹 없음(확인 필요)은 관리자에게만
            query = query.where(models.Order.status != NO_TRACKING)
    if unbundled:
        # 묶음이 없는 주문만. 이미 신청한 주문은 asap_match가 찾아 묶음(applied 이후)에 넣으므로 여기서 빠진다
        query = query.where(models.Order.bundle_id.is_(None), models.Order.status != NO_TRACKING)
    if tracking == "missing":  # 트래킹 없음(확인 필요)은 기다리는 것이 아니라서 뺀다
        query = query.where(models.Order.tracking_no == "", models.Order.status != NO_TRACKING)
    query = query.order_by(models.Order.created_at.desc(), models.Order.id.desc())
    paying = paying_order_ids(session, user.id)
    rows = [_order_out(o, paying) for o in session.scalars(query)]
    if missing == "fields":
        rows = [o for o in rows if o["needs_fields"]]
    if sent:
        rows = [o for o in rows if _sent_of(o) == sent]
    if limit is not None:
        rows = rows[offset : offset + limit]
    return rows


@router.post("/orders", status_code=201)
def create_order(
    body: OrderIn, user: models.User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    order = models.Order(owner_id=user.id, status="paid")
    _apply(order, body)
    session.add(order)
    session.commit()
    return _order_out(_get_own(session, user, order.id))


def _sent_of(row: dict) -> str | None:
    """_order_out 결과로 sent_state와 같은 값."""
    if row.get("bundle_status") == "received":
        return "received"
    return "applied" if row.get("applied") else None


def sent_state(order: models.Order) -> str | None:
    """거르기 '받음'(묶음 received)·'신청함'(에이셉에 신청한 뒤, 받기 전). 카드 배지와 같은 기준."""
    if order.bundle is not None and order.bundle.status == "received":
        return "received"
    if common.is_applied(order):
        return "applied"
    return None


@router.get("/orders/counts")
def order_counts(user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    """거르기 단추 건수(목록 거르기와 같은 기준): 전체, 운송장 기다림, 영문 이름·품목 비었음(fill.needs_fields), 묶음 안 됨."""
    rows = session.scalars(
        select(models.Order)
        .where(
            models.Order.owner_id == user.id,
            models.Order.status.not_in(("cancelled",) if user.is_admin else ("cancelled", NO_TRACKING)),
        )
        .options(*_load_options())
    ).all()
    return {
        "all": len(rows),
        "tracking": sum(1 for o in rows if not o.tracking_no and o.status != NO_TRACKING),
        "missing": sum(1 for o in rows if fill.needs_fields(o)),
        "unbundled": sum(1 for o in rows if o.bundle_id is None and o.status != NO_TRACKING),
        "applied": sum(1 for o in rows if sent_state(o) == "applied"),
        "received": sum(1 for o in rows if sent_state(o) == "received"),
    }


@router.get("/orders/{order_id}")
def get_order(order_id: int, user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    return _order_out(_get_own(session, user, order_id), paying_order_ids(session, user.id))


def _mark_edited(order: models.Order, before: dict, old_items: list) -> None:
    """사람이 바꾼 칸을 edited_fields에 넣는다(가져오기가 덮어쓰지 않게). AI 칸을 바꾸면 ai_filled에서 뺀다(확인됨).

    물건 줄은 통째로 바뀌므로 같은 차례의 옛 줄과 비교한다. 새로 더한 줄은 적은 칸 모두가 사람이 고친 칸이다.
    """
    changed = [f for f in ORDER_FIELDS if _norm(getattr(order, f)) != before[f]]
    order.edited_fields = _dump_list(_load_list(order.edited_fields) + changed)
    for index, item in enumerate(order.items):
        now = {f: _norm(getattr(item, f)) for f in ITEM_FIELDS}
        if index < len(old_items):
            old, edited, ai = old_items[index]
            diff = [f for f in ITEM_FIELDS if now[f] != old[f]]
            item.edited_fields = _dump_list(edited + diff)
            item.ai_filled = _dump_list(f for f in ai if f not in diff)
        else:
            item.edited_fields = _dump_list(f for f in ITEM_FIELDS if now[f] not in ("", None))
            item.ai_filled = "[]"


@router.post("/orders/{order_id}/confirm-ai")
def confirm_ai(order_id: int, user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    """[확인했어요]: AI가 채운 칸을 사람이 확인했다. 그 칸은 사람이 고친 칸처럼 다룬다(가져오기가 덮어쓰지 않음)."""
    order = _get_own(session, user, order_id)
    for item in order.items:
        ai = _load_list(item.ai_filled)
        if ai:
            item.edited_fields = _dump_list(_load_list(item.edited_fields) + ai)
            item.ai_filled = "[]"
    session.commit()
    session.expire_all()
    return _order_out(_get_own(session, user, order_id), paying_order_ids(session, user.id))


@router.put("/orders/{order_id}")
def update_order(
    order_id: int,
    body: OrderIn,
    user: models.User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    order = _get_own(session, user, order_id)
    if _pay_locked(order, paying_order_ids(session, user.id)):
        raise HTTPException(409, PAY_LOCKED)
    if order.bundle_id is not None and body.purpose != order.purpose:
        raise HTTPException(409, PURPOSE_LOCKED)
    before = {f: _norm(getattr(order, f)) for f in ORDER_FIELDS}
    old_items = [
        ({f: _norm(getattr(i, f)) for f in ITEM_FIELDS}, _load_list(i.edited_fields), _load_list(i.ai_filled))
        for i in order.items
    ]
    _apply(order, body)
    _mark_edited(order, before, old_items)
    session.commit()
    session.expire_all()
    return _order_out(_get_own(session, user, order_id))


@router.delete("/orders/{order_id}", status_code=204)
def delete_order(order_id: int, user: models.User = Depends(current_user), session: Session = Depends(get_session)):
    order = _get_own(session, user, order_id)
    if _pay_locked(order, paying_order_ids(session, user.id)):
        raise HTTPException(409, PAY_LOCKED)
    if order.bundle_id is not None:
        raise HTTPException(409, DELETE_LOCKED)
    session.delete(order)
    session.commit()
    return Response(status_code=204)


# 고르기·설정(pick.py)과 승인·결제(checkout.py)도 이 라우터로 함께 낸다.
from app.pdd import pick as _pick  # noqa: E402

router.include_router(_pick.router)
from app.pdd import checkout as _checkout  # noqa: E402

router.include_router(_checkout.router)
from app.pdd import imports as _imports  # noqa: E402

router.include_router(_imports.router)
from app.pdd import todo as _todo  # noqa: E402  (불러올 때 처음 화면 할 일을 등록한다)

router.include_router(_todo.router)
from app.pdd import images as _images  # noqa: E402

router.include_router(_images.router)
from app.pdd import repick as _repick  # noqa: E402

router.include_router(_repick.router)
from app.pdd import fill as _fill  # noqa: E402  (영문 이름·품목 채우기, 가져오기 뒤)

router.include_router(_fill.router)
from app.pdd import wish as _wish  # noqa: E402  (앱 찜으로 사기)

router.include_router(_wish.router)
