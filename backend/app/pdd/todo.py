"""처음 화면 할 일(pdd 몫, docs/tasks/launch.md C-16). 모듈을 불러올 때 push_routes.register_todo('pdd', ...)로 등록한다.

할 일 한 줄: {"title", "detail"(선택), "url", "level": "action"(할 일) | "warn"(확인 필요) | "wait"(기다림)}
- 결제를 기다리는 고르기 후보(action)
- 진행 중인 고르기·장바구니 불러오기·결제·가져오기(wait)
- 결제 확인 필요(warn)
- 세관용 정보(영문상품명·품목번호) 확인 필요(action). 에이셉에 신청한 묶음에 든 주문은 뺀다
- 운송장 번호 없는 결제 주문(action, 가져오기로 채움)
화면 말은 어머니 말로 쓴다(자동 도우미, 운송장 번호, 세관용 정보). 개인정보는 넣지 않는다.
"""

import json

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import models, push_routes
from app.agent import jobs
from app.auth import current_user
from app.db import get_session
from app.pdd import common
from app.pdd.pick import CART_KIND, PAY_KIND, PICK_KIND

router = APIRouter()

IMPORT_KIND = "pdd_import"


def _active_kinds(session: Session, user: models.User) -> dict[str, int]:
    out: dict[str, int] = {}
    rows = session.scalars(
        select(models.Job.kind).where(
            models.Job.owner_id == user.id,
            models.Job.kind.in_((PICK_KIND, CART_KIND, PAY_KIND, IMPORT_KIND)),
            models.Job.status.in_(jobs.ACTIVE),
        )
    ).all()
    for kind in rows:
        out[kind] = out.get(kind, 0) + 1
    return out


def _has_ai(order: models.Order) -> bool:
    for item in order.items:
        try:
            if json.loads(item.ai_filled or "[]"):
                return True
        except ValueError:
            continue
    return False


def pdd_todo(session: Session, user: models.User) -> list[dict]:
    items: list[dict] = []

    waiting = session.scalars(
        select(models.Candidate).where(models.Candidate.owner_id == user.id, models.Candidate.status == "new")
    ).all()
    active = _active_kinds(session, user)
    picking = active.get(PICK_KIND, 0) + active.get(CART_KIND, 0)
    if waiting and not picking:
        items.append({
            "title": f"결제를 기다리는 물건 {len(waiting)}개",
            "detail": "뺄 것을 빼고 [결제하기]를 눌러요.",
            "url": "/pick",
            "level": "action",
        })
    if picking:
        items.append({"title": "자동 도우미가 물건을 고르는 중이에요", "detail": "끝나면 알림이 와요.", "url": "/pick",
                      "level": "wait"})
    if active.get(PAY_KIND):
        items.append({"title": f"자동 도우미가 결제하는 중이에요({active[PAY_KIND]}건)", "detail": "끝나면 알림이 와요.",
                      "url": "/pick", "level": "wait"})
    if active.get(IMPORT_KIND):
        items.append({"title": "핀둬둬에서 주문을 가져오는 중이에요", "detail": "끝나면 알림이 와요.", "url": "/orders",
                      "level": "wait"})

    orders = session.scalars(
        select(models.Order)
        .where(models.Order.owner_id == user.id)
        .options(selectinload(models.Order.items), selectinload(models.Order.bundle))
    ).all()
    check = [o for o in orders if o.status == "needs_check"]
    if check:
        items.append({
            "title": f"결제 확인이 필요한 주문 {len(check)}건",
            "detail": "결제됐는지 몰라요. 핀둬둬 주문 목록에서 확인해 주세요.",
            "url": "/orders",
            "level": "warn",
        })
    review = [o for o in orders if _has_ai(o) and not common.is_applied(o)]
    if review:
        items.append({
            "title": f"세관용 정보 확인이 필요한 주문 {len(review)}건",
            "detail": "자동 도우미가 채운 영문 이름·품목번호가 맞는지 봐요.",
            "url": "/orders?filter=review",
            "level": "action",
        })
    no_tracking = [o for o in orders if o.status == "paid" and not o.tracking_no and o.bundle_id is None]
    if no_tracking and not active.get(IMPORT_KIND):
        items.append({
            "title": f"운송장 번호가 없는 주문 {len(no_tracking)}건",
            "detail": "[핀둬둬에서 가져오기]를 누르면 채워져요. 아직 발송 전일 수도 있어요.",
            "url": "/orders?filter=tracking",
            "level": "action",
        })
    return items


push_routes.register_todo("pdd", pdd_todo)


@router.get("/pdd/todo")
def get_todo(user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    return {"items": pdd_todo(session, user)}
