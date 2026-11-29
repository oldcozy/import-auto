"""승인(checkout) → 주문서 → pdd_pay 작업. 계약은 docs/tasks/pdd-pick-pay.md 3·3-1, 결제 안전장치는 docs/PLAN.md.

화면
- POST /api/picks/{id}/checkout {candidate_ids, options, qtys} → 사람의 승인. 후보마다 주문서(approved)와 pdd_pay 작업
  - 옵션 빠짐·가격 모름·개인용 이번 결제 150달러 이상이면 400이고 아무것도 만들지 않는다.
  - 결제 금액 한도(한 건·하루·한 달)는 없다(2026-11-27 사용자). 남는 안전장치는 사람 승인, 개인용 150달러 미만,
    결제 화면 대조(총액은 승인 총액 이하), 한 번만 결제, auto_pay 스위치다.
  - 아직 에이셉에 신청하지 않은 개인용 주문과 합친 금액은 알리기만 한다(state의 spend.unsent_personal_cny).
연결기
- POST /api/agent/pdd/pay/{job_id}/start → Pay Now를 누르기 바로 전에 부른다. 서버가 허락해야만 누른다.
  허락하면 pay_attempted_at을 적고 주문서를 paying으로 바꾼다. 같은 주문서는 두 번 허락하지 않는다.

결제는 한 번만
- 작업을 만들 때 pay_attempted_at·진행 중 작업을 보고 막는다(enqueue_pay).
- 주문서마다 작업을 만들므로 jobs.enqueue(dedupe=False)를 쓰고, 중복 막기는 주문서 단위로 여기서 한다.
"""

from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app import models
from app.agent import jobs
from app.agent.routes import require_agent
from app.asap.rules import DUTY_FREE_USD
from app.auth import current_user
from app.config import get_settings as app_settings
from app.db import get_session
from app.pdd import common
from app.pdd import pick as pick_mod
from app.pdd.pick import CENT, MAX_QTY, PAY_KIND, get_settings

router = APIRouter()

# 아직 에이셉에 신청하지 않은 개인용 주문(알림용)
UNSENT_STATUSES = ("approved", "paying", "paid", "needs_check")
UNSENT_BUNDLE_STATUSES = ("draft", "excel_made")


def _money(value: Decimal | None) -> str:
    return str(Decimal(value or 0).quantize(CENT))


def usd_per_cny() -> Decimal:
    try:
        return Decimal(str(app_settings().usd_per_cny))
    except (InvalidOperation, ValueError):
        return Decimal("0")


def krw_per_cny() -> Decimal:
    """원화 환산(화면 표시용). config에 krw_per_cny가 없으면 0(메인에 칸 추가 요청)."""
    try:
        return Decimal(str(getattr(app_settings(), "krw_per_cny", 0) or 0))
    except (InvalidOperation, ValueError):
        return Decimal("0")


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
            "usd_per_cny": str(usd_per_cny()),
            "duty_free_usd": str(DUTY_FREE_USD),
            # 화면에 '약 ○원'을 보일 때만 쓴다(막는 데 쓰지 않음). 설정에 없으면 0이고 화면은 원화를 숨긴다.
            "krw_per_cny": str(krw_per_cny()),
        }
    }


# ---------------------------------------------------------------- 결제 작업


def pay_jobs_for(session: Session, owner_id: int) -> dict[int, models.Job]:
    """주문서 id → 가장 최근 pdd_pay 작업."""
    out: dict[int, models.Job] = {}
    for job in session.scalars(
        select(models.Job).where(models.Job.owner_id == owner_id, models.Job.kind == PAY_KIND).order_by(models.Job.id)
    ):
        order_id = jobs.loads(job.payload).get("order_id")
        if isinstance(order_id, int):
            out[order_id] = job
    return out


def enqueue_pay(session: Session, user: models.User, order: models.Order, pay: bool, payload: dict) -> models.Job:
    """주문서 하나의 결제 작업. 한 번 시도했거나 진행 중이면 만들지 않는다."""
    if order.pay_attempted_at is not None:
        raise HTTPException(409, "이 주문서는 이미 결제를 시도했어요. 다시 누르지 않아요.")
    if order.status != "approved":
        raise HTTPException(409, "승인된 주문서만 결제할 수 있어요.")
    existing = pay_jobs_for(session, user.id).get(order.id)
    if existing is not None and existing.status in jobs.ACTIVE:
        raise HTTPException(409, "이 주문서의 결제 작업이 이미 진행 중이에요.")
    # 주문서마다 따로 도는 작업이라 공용 중복 합치기는 끄고(dedupe=False), 위에서 주문서 단위로 막는다.
    return jobs.enqueue(session, user, PAY_KIND, {**payload, "order_id": order.id, "pay": bool(pay)}, dedupe=False)


def _pick_orders(session: Session, pick: models.PickRequest) -> dict:
    ids = [c.order_id for c in pick.candidates if c.order_id]
    if not ids:
        return {"orders": []}
    orders = {o.id: o for o in session.scalars(select(models.Order).where(models.Order.id.in_(ids)))}
    pay_jobs = pay_jobs_for(session, pick.owner_id)
    out = []
    for c in pick.candidates:
        o = orders.get(c.order_id) if c.order_id else None
        if o is None:
            continue
        job = pay_jobs.get(o.id)
        payload = jobs.loads(job.payload) if job else {}
        result = jobs.loads(job.result) if job else {}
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
                # 결제를 누르지 않고 멈춘 주문: [다시 결제하기]·[고르기로 되돌리기]를 보인다
                "can_retry": pay_retryable(o),
                "pay_job": {
                    "id": job.id,
                    "status": job.status,
                    "stage": str(result.get("stage") or ""),
                    "message": job.message,
                    "pay": bool(payload.get("pay")),
                    # 결제 화면 탭이 Aside 브라우저에 남아 있음(화면에는 관리자에게만 보인다)
                    "tab_left": bool(result.get("tab_left")),
                }
                if job
                else None,
            }
        )
    return {"orders": out}


pick_mod.pick_extras.append(_pick_orders)
pick_mod.state_extras.append(spend_out)


# ---------------------------------------------------------------- 승인


class CheckoutIn(BaseModel):
    candidate_ids: list[int] = Field(min_length=1, max_length=30)
    options: dict[str, str] = Field(default_factory=dict)
    qtys: dict[str, int] = Field(default_factory=dict)


def _names(cands: list[models.Candidate]) -> str:
    shown = [c.title or c.goods_id for c in cands[:3]]
    more = f" 외 {len(cands) - 3}개" if len(cands) > 3 else ""
    return ", ".join(shown) + more


@router.post("/picks/{pick_id}/checkout")
def checkout(
    pick_id: int, body: CheckoutIn, user: models.User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    pick = pick_mod._own_pick(session, user, pick_id)
    if len(set(body.candidate_ids)) != len(body.candidate_ids):
        raise HTTPException(400, "같은 물건이 두 번 들어 있어요.")
    by_id = {c.id: c for c in pick.candidates}
    chosen = [by_id.get(cid) for cid in body.candidate_ids]
    if any(c is None for c in chosen):
        raise HTTPException(404, "이 고르기에 없는 물건이 있어요.")
    if any(c.status != "new" for c in chosen):
        raise HTTPException(409, "이미 주문서가 됐거나 뺀 물건이 있어요. 화면을 새로 읽어 주세요.")
    if not user.aside_profile:
        raise HTTPException(400, "이 계정의 Aside 브라우저 프로필이 정해지지 않았어요. 관리자에게 알려 주세요.")

    lines = []
    no_option, bad_qty, no_price = [], [], []
    for c in chosen:
        options = pick_mod.candidate_out(c)["options"]
        option = (body.options.get(str(c.id)) or "").strip()
        if options and option not in options:
            no_option.append(c)
        if not options:
            option = option[:200]
        qty = body.qtys.get(str(c.id), c.chosen_qty)
        if not isinstance(qty, int) or not 1 <= qty <= MAX_QTY:
            bad_qty.append(c)
        if c.price_cny is None or c.price_cny <= 0:
            no_price.append(c)
        lines.append((c, option, qty))
    if no_option:
        raise HTTPException(400, f"색상·사이즈를 골라 주세요: {_names(no_option)}")
    if bad_qty:
        raise HTTPException(400, f"수량을 1~{MAX_QTY}로 적어 주세요: {_names(bad_qty)}")
    if no_price:
        raise HTTPException(400, f"가격을 모르는 물건은 결제할 수 없어요: {_names(no_price)}")

    settings = get_settings(session, user)
    totals = [(c, option, qty, (c.price_cny * qty).quantize(CENT)) for c, option, qty in lines]
    total = sum((t for *_, t in totals), Decimal("0"))
    now = jobs.now()
    rate = usd_per_cny()
    # 고르기 결제는 항상 개인용이다(2026-11-27 사용자). 예전 고르기가 판매용이어도 개인용으로 처리한다.
    purpose = "personal"
    if purpose == "personal":
        if rate <= 0:
            raise HTTPException(400, "환율 설정이 없어 150달러 한도를 확인할 수 없어요. 관리자에게 알려 주세요.")
        usd = total * rate
        if usd >= DUTY_FREE_USD:
            raise HTTPException(
                400,
                f"개인용은 한 번 결제가 {DUTY_FREE_USD:.0f}달러 미만이어야 해요. "
                f"이번 결제는 약 ${usd:.2f}예요(추정).",
            )

    # 여기부터 만든다. 위 검사를 모두 통과해야만 온다.
    for c, option, qty, line_total in totals:
        order = models.Order(
            owner_id=user.id,
            purpose=purpose,
            source="pick",
            status="approved",
            approved_total_cny=line_total,
            approved_at=now,
            note=f"고르기 #{pick.id}에서 승인",
        )
        order.items.append(
            models.OrderItem(
                title=c.title,
                name_ko=c.name_ko,
                unit_price_cny=c.price_cny,
                qty=qty,
                url=c.url,
                image_url=c.image_url,
                color=option,
            )
        )
        session.add(order)
        session.flush()
        c.status = "ordered"
        c.chosen_option = option
        c.chosen_qty = qty
        c.order_id = order.id
        enqueue_pay(
            session,
            user,
            order,
            settings.auto_pay,
            {
                "url": c.url,
                "goods_id": c.goods_id,
                "title": c.title,
                "option": option,
                "qty": qty,
                "unit_price_cny": _money(c.price_cny),
                "approved_total_cny": _money(line_total),
                "purpose": purpose,
                "usd_per_cny": str(rate),
                "duty_free_usd": str(DUTY_FREE_USD),
            },
        )
    session.commit()
    session.expire_all()
    return pick_mod.state(session, user, pick_mod._own_pick(session, user, pick.id))


# ---------------------------------------------------------------- 멈춘 결제 다시 하기(2026-11-29 실제 시험에서 찾은 빈틈)
#
# 결제 대조에서 멈춘 주문(status=failed)은 결제를 누르지 않은 것만이다(_apply_pay_result: 허락 전 실패, 또는 허락 뒤
# 누르기 전 재대조에서 clicked=false). 눌렀을 수 있는 주문은 needs_check라서 여기서 절대 다루지 않는다.
# - POST /api/orders/{id}/retry-pay   → 같은 승인 내용(상품·옵션·수량·승인 총액)으로 새 pdd_pay. 150달러·설정은 다시 본다.
# - POST /api/orders/{id}/back-to-pick → 후보를 다시 고르기 목록(new)으로, 주문서는 cancelled.


def pay_retryable(order: models.Order) -> bool:
    """결제를 누르지 않고 멈춘 고르기 주문인가(needs_check·paid·진행 중은 아님)."""
    return order.status == "failed" and order.source == "pick" and order.approved_total_cny is not None


def _own_retryable(session: Session, user: models.User, order_id: int) -> models.Order:
    order = session.get(models.Order, order_id)
    if order is None or order.owner_id != user.id:
        raise HTTPException(404, "주문을 찾지 못했어요")
    if not pay_retryable(order):
        raise HTTPException(409, "결제를 누르지 않고 멈춘 주문만 다시 할 수 있어요.")
    existing = pay_jobs_for(session, user.id).get(order.id)
    if existing is not None and existing.status in jobs.ACTIVE:
        raise HTTPException(409, "이 주문서의 결제 작업이 이미 진행 중이에요.")
    return order


@router.post("/orders/{order_id}/retry-pay")
def retry_pay(order_id: int, user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    order = _own_retryable(session, user, order_id)
    last = pay_jobs_for(session, user.id).get(order.id)
    before = jobs.loads(last.payload) if last else {}
    approved = order.approved_total_cny
    if not before.get("url") or not before.get("goods_id") or _money(approved) != before.get("approved_total_cny"):
        raise HTTPException(409, "처음 승인한 내용을 찾지 못했어요. [고르기로 되돌리기]로 다시 골라 주세요.")
    if not user.aside_profile:
        raise HTTPException(400, "이 계정의 Aside 브라우저 프로필이 정해지지 않았어요. 관리자에게 알려 주세요.")
    rate = usd_per_cny()
    if order.purpose == "personal":  # 150달러 규칙을 지금 환율로 다시 본다
        if rate <= 0:
            raise HTTPException(400, "환율 설정이 없어 150달러 한도를 확인할 수 없어요. 관리자에게 알려 주세요.")
        if approved * rate >= DUTY_FREE_USD:
            raise HTTPException(400, f"개인용은 한 번 결제가 {DUTY_FREE_USD:.0f}달러 미만이어야 해요.")
    # status=failed는 결제를 누르지 않았다는 뜻이다(위 설명). 한 번만 결제 표시를 지우고 승인 상태로 되돌린다.
    order.pay_attempted_at = None
    order.status = "approved"
    order.note = f"{order.note}\n다시 결제하기({jobs.now():%m-%d %H:%M})".strip()
    keep = {k: before[k] for k in ("url", "goods_id", "title", "option", "qty", "unit_price_cny", "approved_total_cny",
                                    "purpose") if k in before}
    enqueue_pay(session, user, order, get_settings(session, user).auto_pay,
                {**keep, "usd_per_cny": str(rate), "duty_free_usd": str(DUTY_FREE_USD)})
    session.commit()
    return {"ok": True, "order_id": order.id}


@router.post("/orders/{order_id}/back-to-pick")
def back_to_pick(order_id: int, user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    order = _own_retryable(session, user, order_id)
    cand = session.scalar(select(models.Candidate).where(models.Candidate.order_id == order.id))
    if cand is None or cand.owner_id != user.id:
        raise HTTPException(409, "고르기 목록에서 온 주문이 아니에요.")
    cand.status = "new"
    cand.order_id = None
    order.status = "cancelled"
    order.note = f"{order.note}\n고르기로 되돌림({jobs.now():%m-%d %H:%M})".strip()
    session.commit()
    return {"ok": True, "pick_id": cand.pick_id}


# ---------------------------------------------------------------- 연결기: Pay Now 직전 허락


@router.post("/agent/pdd/pay/{job_id}/start", dependencies=[Depends(require_agent)])
def pay_start(job_id: int, session: Session = Depends(get_session)) -> dict:
    job = session.get(models.Job, job_id)
    if job is None or job.kind != PAY_KIND:
        raise HTTPException(404, "결제 작업이 없어요")
    if job.status != "running":
        raise HTTPException(409, "진행 중인 작업이 아니에요")
    payload = jobs.loads(job.payload)
    if payload.get("pay") is not True:
        raise HTTPException(409, "결제 직전까지만 하는 작업이에요")
    order = session.get(models.Order, payload.get("order_id")) if isinstance(payload.get("order_id"), int) else None
    if order is None or order.owner_id != job.owner_id:
        raise HTTPException(409, "주문서가 없어요")
    if order.pay_attempted_at is not None:
        raise HTTPException(409, "이미 결제를 시도한 주문서예요")
    if order.status != "approved":
        raise HTTPException(409, "승인 상태가 아닌 주문서예요")
    if order.approved_total_cny is None or _money(order.approved_total_cny) != payload.get("approved_total_cny"):
        raise HTTPException(409, "승인 총액이 작업과 달라요")
    settings = session.get(models.PddSettings, job.owner_id)
    if settings is None or not settings.auto_pay:
        raise HTTPException(409, "설정에서 Aside 결제가 꺼져 있어요")
    order.pay_attempted_at = jobs.now()
    order.status = "paying"
    session.commit()
    return {"ok": True}


# ---------------------------------------------------------------- 결과


def _decimal(value: object) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        d = Decimal(str(value).replace("¥", "").replace("￥", "").replace(",", "").strip()).quantize(CENT)
    except (InvalidOperation, ValueError):
        return None
    return d if d > 0 else None


def _pay_title(order: models.Order) -> str:
    """알림에 쓸 짧은 상품 이름(개인정보 없음)."""
    item = order.items[0] if order.items else None
    title = (item.name_ko or item.name_en or item.title if item else "") or "주문"  # 화면 이름 순서와 같게
    return title[:30]


def handle_pay_result(session: Session, job: models.Job, status: str, result: dict) -> None:
    _apply_pay_result(session, job, status, result)
    order_id = jobs.loads(job.payload).get("order_id")
    order = session.get(models.Order, order_id) if isinstance(order_id, int) else None
    if order is None or order.owner_id != job.owner_id:
        return
    name = _pay_title(order)
    stage = result.get("stage")
    if order.status == "paid" and status == "done" and stage == "paid":
        common.tell(session, job.owner_id, "결제됐어요", f"{name} · ¥{_money(order.paid_total_cny)}", "/pick")
    elif status == "done" and stage == "ready":
        common.tell(
            session, job.owner_id, "결제 준비됐어요",
            f"{name}: 핀둬둬 앱 내 주문에서 결제해 주세요. 두면 저절로 취소돼요.", "/pick",
        )
    elif result.get("need_admin"):
        common.tell(session, job.owner_id, "결제를 멈췄어요", common.NEED_ADMIN, "/pick")
    elif order.status == "needs_check":
        common.tell(
            session, job.owner_id, "결제 확인이 필요해요",
            f"{name}: 결제됐는지 몰라요. 관리자(아들)에게 알렸어요.", "/pick",
        )
    elif order.status == "failed":
        # 원문(작업 메시지)은 관리자에게만 보낸다. 어머니에게는 '아들에게 알렸어요'까지만(docs/ui-guide.md)
        common.tell(session, job.owner_id, "결제를 멈췄어요", f"{name}: {common.STOPPED}", "/pick")
        common.notify_admins_once(session, "결제가 멈췄어요", f"{name}: {job.message or job.kind}")


def _apply_pay_result(session: Session, job: models.Job, status: str, result: dict) -> None:
    order_id = jobs.loads(job.payload).get("order_id")
    order = session.get(models.Order, order_id) if isinstance(order_id, int) else None
    if order is None or order.owner_id != job.owner_id or order.status == "paid":
        return
    stage = result.get("stage")
    reason = (job.message or "").strip()
    if status == "done" and stage == "paid":
        order_no = str(result.get("order_no") or "").strip()[:50]
        paid = _decimal(result.get("paid_total_cny"))
        if order_no and paid is not None and order.approved_total_cny is not None and paid <= order.approved_total_cny:
            order.status = "paid"
            order.pdd_order_no = order_no
            order.paid_total_cny = paid
            return
        order.status = "needs_check"
        order.note = f"{order.note}\n결제 결과가 승인과 맞는지 확인 필요".strip()
        return
    if status == "done" and stage == "ready":
        return  # 대조 맞음, 결제 직전에서 멈춤. approved 그대로.
    if status == "failed" and order.pay_attempted_at is None:
        order.status = "failed"
        if reason:
            order.note = f"{order.note}\n결제 멈춤: {reason}".strip()
        return
    if status == "failed":
        # 결제를 허락받은 뒤의 실패는 누르기 전 재대조에서 멈춘 경우뿐이다(연결기가 그렇게 보낸다).
        order.status = "failed" if result.get("clicked") is False else "needs_check"
        if reason:
            order.note = f"{order.note}\n결제 멈춤: {reason}".strip()
        return
    order.status = "needs_check"
    if reason:
        order.note = f"{order.note}\n확인 필요: {reason}".strip()


jobs.on_result(PAY_KIND, handle_pay_result)
