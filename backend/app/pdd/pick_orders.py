"""고르기 화면에 붙는 것: 산 물건(후보와 이어진 주문서), 금액 알림용 합계·환율, 옛 주문 고르기로 되돌리기.

결제는 사람이 핀둬둬 앱에서 한다(2026-11-30 사용자, docs/tasks/pdd-wishlist.md). 루다가 Aside로 Pay Now를 누르던
옛 [결제하기](승인 → pdd_pay 작업 → 연결기 허락)는 2026-12-02에 지웠다. 여기에는 결제 작업을 만들거나 허락하는 길이 없다.

화면
- GET /api/picks/current 의 pick.orders: 후보와 이어진 주문서(앱에서 사서 가져오기가 이은 것, 옛 [결제하기]로 만든 것)
- GET /api/picks/current 의 spend: 아직 에이셉에 신청하지 않은 개인용 합계와 환율(150달러는 알리기만 한다. 막지 않음)
- POST /api/orders/{id}/back-to-pick → 옛 [결제하기]에서 결제하지 않고 멈춘 주문(failed)을 고르기 목록으로 되돌린다.
  후보는 new로, 주문서는 cancelled.
"""

from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app import models
from app.agent import jobs
from app.asap.rules import DUTY_FREE_USD
from app.auth import current_user
from app.db import get_session
from app.pdd import common
from app.pdd import pick as pick_mod
from app.pdd.pick import CENT

router = APIRouter()

# 아직 에이셉에 신청하지 않은 개인용 주문(알림용). approved·paying·needs_check는 옛 [결제하기]가 남긴 주문서에만 있다.
UNSENT_STATUSES = ("approved", "paying", "paid", "needs_check")
UNSENT_BUNDLE_STATUSES = ("draft", "excel_made")


def _money(value: Decimal | None) -> str:
    return str(Decimal(value or 0).quantize(CENT))


def order_goods_cny(order: models.Order) -> Decimal:
    """물건값 + 중국 내 배송비."""
    goods = sum((i.unit_price_cny * i.qty for i in order.items), Decimal("0"))
    return goods + (order.local_shipping_cny or Decimal("0"))


def unsent_personal_cny(session: Session, user: models.User) -> Decimal:
    rows = session.scalars(
        select(models.Order)
        .outerjoin(models.Bundle, models.Order.bundle_id == models.Bundle.id)
        .where(
            models.Order.owner_id == user.id,
            models.Order.purpose == "personal",
            models.Order.status.in_(UNSENT_STATUSES),
            or_(models.Order.bundle_id.is_(None), models.Bundle.status.in_(UNSENT_BUNDLE_STATUSES)),
        )
    ).all()
    return sum((order_goods_cny(o) for o in rows), Decimal("0"))


def spend_out(session: Session, user: models.User) -> dict:
    return {
        "spend": {
            "unsent_personal_cny": _money(unsent_personal_cny(session, user)),
            "usd_per_cny": str(common.usd_per_cny()),
            "duty_free_usd": str(DUTY_FREE_USD),
            # 화면에 '약 ○원'을 보일 때만 쓴다. 설정에 없으면 0이고 화면은 원화를 숨긴다.
            "krw_per_cny": str(common.krw_per_cny()),
        }
    }


def _pick_orders(session: Session, pick: models.PickRequest) -> dict:
    ids = [c.order_id for c in pick.candidates if c.order_id]
    if not ids:
        return {"orders": []}
    orders = {o.id: o for o in session.scalars(select(models.Order).where(models.Order.id.in_(ids), common.NOT_DELETED))}
    out = []
    for c in pick.candidates:
        o = orders.get(c.order_id) if c.order_id else None
        if o is None:
            continue
        out.append(
            {
                "order_id": o.id,
                "candidate_id": c.id,
                "title": c.title,
                "name_ko": c.name_ko,
                "option": c.chosen_option,
                "qty": c.chosen_qty,
                "approved_total_cny": _money(o.approved_total_cny) if o.approved_total_cny is not None else None,
                "status": o.status,
                "pdd_order_no": o.pdd_order_no,
                "paid_total_cny": _money(o.paid_total_cny) if o.paid_total_cny is not None else None,
                # 옛 [결제하기]에서 결제하지 않고 멈춘 주문: [고르기로 되돌리기]만 보인다
                "can_back_to_pick": common.back_to_pick_ok(o),
            }
        )
    return {"orders": out}


pick_mod.pick_extras.append(_pick_orders)
pick_mod.state_extras.append(spend_out)


@router.post("/orders/{order_id}/back-to-pick")
def back_to_pick(order_id: int, user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    order = session.get(models.Order, order_id)
    if order is None or order.owner_id != user.id:
        raise HTTPException(404, "주문을 찾지 못했어요")
    # failed는 결제를 누르지 않은 주문뿐이다. 눌렀을 수 있는 주문은 needs_check라서 여기서 다루지 않는다.
    if not common.back_to_pick_ok(order):
        raise HTTPException(409, "결제하지 않고 멈춘 주문만 고르기로 되돌릴 수 있어요.")
    cand = session.scalar(select(models.Candidate).where(models.Candidate.order_id == order.id))
    if cand is None or cand.owner_id != user.id:
        raise HTTPException(409, "고르기 목록에서 온 주문이 아니에요.")
    cand.status = "new"
    cand.order_id = None
    order.status = "cancelled"
    order.note = f"{order.note}\n고르기로 되돌림({jobs.now():%m-%d %H:%M})".strip()
    session.commit()
    return {"ok": True, "pick_id": cand.pick_id}
