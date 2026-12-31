"""다시 고르기와 고르기 목록 삭제(docs/tasks/pdd-pick-pay.md 0-2, 사용자 2026-11-27).

다시 고르기
- POST /api/picks/repick {prompt, max_count, keep_candidate_ids}
  - 체크한 후보(keep)는 남기고, 체크하지 않은 new 후보는 removed로 바꾼다(되살리기 가능).
  - 새 pdd_pick은 (최대 개수 - 남긴 수)만큼 고른다. 이미 본 상품(내 후보 전부: 남김·뺌·지움·주문됨, 최근 결제한 상품)의
    goods_id를 payload exclude_goods_ids로 넘기고, 결과에서도 서버가 거른다.
  - 실패·확인 필요·취소로 끝나거나 새 후보가 없으면 이번에 뺀 후보를 되돌린다.
  - 목록은 하나: 남긴 후보를 새 고르기로 옮긴다(id가 앞이라 위에 보인다).
삭제
- DELETE /api/candidates/{id}, POST /api/candidates/delete {ids}, POST /api/picks/clear
  - status='deleted': 화면에서 완전히 사라지고 '뺀 물건'에도 안 나온다. goods_id는 남아 다시 고르기에서 빠진다.
  - 결제 진행 중(ordered) 후보는 지울 수 없다. 내 후보만 지운다.
"""

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import models
from app.agent import jobs
from app.auth import current_user
from app.db import get_session
from app.pdd import pick

router = APIRouter()

MAX_EXCLUDE = 500
RECENT_ORDERS = 200
DELETABLE = ("new", "removed")
ORDERED_LOCKED = "결제가 진행 중이거나 주문서가 된 물건은 지울 수 없어요."


def exclude_goods_ids(session: Session, user: models.User) -> list[str]:
    """이미 본 상품: 내 후보 전부(남김·뺌·지움·주문됨)와 최근 결제한 주문의 상품."""
    ids: list[str] = []
    seen: set[str] = set()

    def add(goods_id: str) -> None:
        if goods_id and goods_id not in seen and len(ids) < MAX_EXCLUDE:
            seen.add(goods_id)
            ids.append(goods_id)

    for goods_id in session.scalars(
        select(models.Candidate.goods_id)
        .where(models.Candidate.owner_id == user.id)
        .order_by(models.Candidate.id.desc())
    ):
        add(goods_id or "")
    orders = session.scalars(
        select(models.Order)
        .where(models.Order.owner_id == user.id, models.Order.status.in_(("paid", "paying", "approved", "needs_check")))
        .options(selectinload(models.Order.items))
        .order_by(models.Order.id.desc())
        .limit(RECENT_ORDERS)
    ).all()
    for order in orders:
        for item in order.items:
            link = pick.goods_url(item.url)
            if link:
                add(link[1])
    return ids


class RepickIn(BaseModel):
    prompt: str = Field(min_length=1, max_length=2000)
    max_count: int = Field(10, ge=1, le=pick.MAX_CANDIDATES)
    keep_candidate_ids: list[int] = Field(default_factory=list, max_length=pick.MAX_CANDIDATES)


@router.post("/picks/repick", status_code=201)
def repick(body: RepickIn, user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    """[다시 고르기(체크한 N개는 남겨요)]."""
    jobs.mark_stale(session)
    pick.check_can_start(session, user)
    prompt = body.prompt.strip()
    if not prompt:
        raise HTTPException(400, "요청사항을 적어 주세요.")
    keep_ids = list(dict.fromkeys(body.keep_candidate_ids))
    keep = [session.get(models.Candidate, cid) for cid in keep_ids]
    if any(c is None or c.owner_id != user.id for c in keep):
        raise HTTPException(404, "남길 물건을 찾지 못했어요")
    if any(c.status != "new" for c in keep):
        raise HTTPException(409, "남길 물건 중에 이미 빠졌거나 주문서가 된 것이 있어요. 화면을 새로 읽어 주세요.")
    new_count = body.max_count - len(keep)
    if new_count < 1:
        raise HTTPException(400, "남긴 물건이 최대 개수만큼이에요. 최대 개수를 늘리거나 체크를 줄여 주세요.")

    # 체크하지 않은 new 후보는 뺀다(되살리기 가능). 새로 고른 것 없이 끝나면 pick.restore_repicked가 되돌린다
    removed_ids: list[int] = []
    for c in session.scalars(
        select(models.Candidate).where(models.Candidate.owner_id == user.id, models.Candidate.status == "new")
    ):
        if c.id not in keep_ids:
            c.status = "removed"
            removed_ids.append(c.id)
    exclude = exclude_goods_ids(session, user)

    settings = pick.get_settings(session, user)
    settings.pick_prompt = prompt
    new_pick = models.PickRequest(owner_id=user.id, prompt=prompt, max_count=new_count, purpose="personal")
    session.add(new_pick)
    session.flush()
    for c in keep:  # 목록은 하나: 남긴 후보를 새 고르기로 옮긴다
        c.pick_id = new_pick.id
    job = jobs.enqueue(
        session,
        user,
        pick.PICK_KIND,
        {
            "pick_id": new_pick.id,
            "criteria": pick.effective_criteria(settings),
            "prompt": prompt,
            "max_count": new_count,
            "exclude_goods_ids": exclude,
            pick.REPICK_REMOVED: removed_ids,
        },
    )
    new_pick.job_id = job.id
    session.commit()
    session.expire_all()
    return pick.state(session, user, pick._own_pick(session, user, new_pick.id))


# ---------------------------------------------------------------- 삭제


def _delete(session: Session, user: models.User, ids: list[int]) -> int:
    cands = [session.get(models.Candidate, cid) for cid in dict.fromkeys(ids)]
    if any(c is None or c.owner_id != user.id or c.status == "deleted" for c in cands):
        raise HTTPException(404, "후보를 찾지 못했어요")
    if any(c.status not in DELETABLE for c in cands):
        raise HTTPException(409, ORDERED_LOCKED)
    for c in cands:
        c.status = "deleted"
    session.commit()
    return len(cands)


class DeleteIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=pick.MAX_CANDIDATES * 3)


@router.delete("/candidates/{candidate_id}", status_code=204)
def delete_candidate(
    candidate_id: int, user: models.User = Depends(current_user), session: Session = Depends(get_session)
):
    _delete(session, user, [candidate_id])
    return Response(status_code=204)


@router.post("/candidates/delete")
def delete_candidates(body: DeleteIn, user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    """[선택 삭제(N개)]. 하나라도 지울 수 없으면 아무것도 지우지 않는다."""
    return {"deleted": _delete(session, user, body.ids)}


@router.post("/picks/clear")
def clear_list(user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    """[모두 비우기]: 목록(new)과 뺀 물건(removed)을 모두 지운다. 결제한 주문(ordered)은 그대로."""
    rows = session.scalars(
        select(models.Candidate).where(models.Candidate.owner_id == user.id, models.Candidate.status.in_(DELETABLE))
    ).all()
    for c in rows:
        c.status = "deleted"
    session.commit()
    return {"deleted": len(rows)}
