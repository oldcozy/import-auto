"""처음 화면 할 일(pdd 몫, docs/tasks/launch.md C-16). 모듈을 불러올 때 push_routes.register_todo('pdd', ...)로 등록한다.

할 일 한 줄: {"title", "detail"(선택), "url", "level": "action"(할 일) | "warn"(확인 필요) | "wait"(기다림)}
- 고른 물건(action: 앱에서 찜하고 결제)
- 진행 중인 고르기·장바구니 불러오기·가져오기(wait)
- 결제 확인 필요(warn): 옛 [결제하기](2026-12-02에 지움)가 남긴 needs_check 주문서에만. 새로는 생기지 않는다
- 영문 이름·품목이 빈 주문(action, fill.needs_fields). 자동으로 채운 칸은 따로 확인하지 않는다(2026-11-29 사용자)
- 트래킹 넘버 없는 결제 주문(wait, 하루 3번 가져오기가 채움)
카드 주소는 그 물건이 보이는 거르기로 보낸다(구매 목록 기본 거르기는 '신청함'이라 /orders만 주면 안 보일 수 있다).
거르기 키는 frontend/app/orders/page.tsx의 FilterKey(all·tracking·missing·unbundled·applied·received). 맞는 것이 없으면 all.
화면 말은 어머니 말로 쓴다(docs/ui-guide.md 화면 말: 자동 도우미, 트래킹 넘버, 상자, 영문 이름·품목). 개인정보는 넣지 않는다.
"""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import models, push_routes
from app.agent import jobs
from app.auth import current_user
from app.db import get_session
from app.pdd import fill
from app.pdd.pick import CART_KIND, PICK_KIND

router = APIRouter()

IMPORT_KIND = "pdd_import"


def _active_kinds(session: Session, user: models.User) -> dict[str, int]:
    out: dict[str, int] = {}
    rows = session.scalars(
        select(models.Job.kind).where(
            models.Job.owner_id == user.id,
            models.Job.kind.in_((PICK_KIND, CART_KIND, IMPORT_KIND, fill.KIND)),
            models.Job.status.in_(jobs.ACTIVE),
        )
    ).all()
    for kind in rows:
        out[kind] = out.get(kind, 0) + 1
    return out


def pdd_todo(session: Session, user: models.User) -> list[dict]:
    items: list[dict] = []

    # 고르기 화면과 같은 기준: 가장 최근 고르기의 목록(new)만 센다. 예전 고르기에 남은 후보까지 세면
    # 화면은 10개인데 홈은 20개로 보였다(2026-12-01 사용자).
    latest_pick = session.scalar(
        select(models.PickRequest.id)
        .where(models.PickRequest.owner_id == user.id)
        .order_by(models.PickRequest.id.desc())
        .limit(1)
    )
    waiting = (
        session.scalars(
            select(models.Candidate).where(
                models.Candidate.owner_id == user.id,
                models.Candidate.pick_id == latest_pick,
                models.Candidate.status == "new",
            )
        ).all()
        if latest_pick
        else []
    )
    active = _active_kinds(session, user)
    picking = active.get(PICK_KIND, 0) + active.get(CART_KIND, 0)
    if waiting and not picking:
        items.append({
            "title": f"고른 물건 {len(waiting)}개",
            "detail": "살 것을 체크하고 앱에서 찜한 뒤, 앱 찜 목록에서 결제해요.",
            "url": "/pick",
            "level": "action",
            "priority": 30,
            "button": "고른 물건 보기",
        })
    if picking:
        items.append({"title": "자동 도우미가 물건을 고르는 중이에요", "detail": "끝나면 알림이 와요.", "url": "/pick",
                      "level": "wait"})
    if active.get(IMPORT_KIND):
        # 새로 산 물건은 아직 상자에 없으니 '전체'에서 보인다
        items.append({"title": "핀둬둬에서 산 물건을 확인하는 중이에요", "detail": "끝나면 알림이 와요.",
                      "url": "/orders?filter=all", "level": "wait"})

    orders = session.scalars(
        select(models.Order)
        .where(models.Order.owner_id == user.id)
        .options(selectinload(models.Order.items), selectinload(models.Order.bundle))
    ).all()
    check = [o for o in orders if o.status == "needs_check"]
    if check:
        items.append({
            "title": f"결제됐는지 확인할 물건 {len(check)}개",
            "detail": "결제됐는지 몰라요. 핀둬둬 내 주문에서 확인해 주세요.",
            "url": "/orders?filter=all",  # 이 물건만 거르는 단추는 없다
            "level": "warn",
        })
    empty = [o for o in orders if fill.needs_fields(o)]
    if empty and not active.get(fill.KIND):
        items.append({
            "title": f"영문 이름·품목이 빈 물건 {len(empty)}개",
            "detail": "채워야 배송신청을 할 수 있어요.",
            "url": "/orders?filter=missing",
            "level": "action",
            "priority": 45,
            "button": "채우러 가기",
        })
    # 트래킹 넘버는 하루 3번 저절로 채워지므로 어머니가 할 일이 아니라 기다림이다
    no_tracking = [o for o in orders if o.status == "paid" and not o.tracking_no and o.bundle_id is None]
    if no_tracking and not active.get(IMPORT_KIND):
        items.append({
            "title": f"트래킹 넘버를 기다리는 물건 {len(no_tracking)}개",
            "detail": "판매자가 보내면 저절로 채워져요.",
            "url": "/orders?filter=tracking",
            "level": "wait",
            "priority": 60,
        })
    return items


push_routes.register_todo("pdd", pdd_todo)


@router.get("/pdd/todo")
def get_todo(user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    return {"items": pdd_todo(session, user)}
