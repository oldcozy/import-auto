"""후보 사진 더 가져오기(pdd_images). 장바구니 화면에는 작은 사진 한 장뿐이라, 사진이 1장 이하인 후보의 상품 페이지를
열어 큰 사진 줄을 최대 10장 모은다(읽기만). 사진은 서버에 저장하지 않고 주소만 둔다.

화면
- POST /api/picks/{pick_id}/images → 그 목록의 사진 1장 이하 후보로 작업을 만든다. 진행 중이면 그 작업(공용 중복 합치기)
연결기
- POST /api/agent/pdd/images/{job_id} {images: {후보 id: [주소...]}} → clean_images로 검사해 저장. 이미 여러 장이면 덮지 않는다.
장바구니 불러오기가 끝나면 enqueue_for_pick()으로 자동으로 줄 세운다.
"""

import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models
from app.agent import jobs
from app.agent.routes import require_agent
from app.auth import current_user
from app.db import get_session
from app.pdd import common, pick

router = APIRouter()

KIND = "pdd_images"
MAX_ITEMS = 40


def image_count(c: models.Candidate) -> int:
    return len(pick._image_list(c))


def needs_images(c: models.Candidate) -> bool:
    return c.status == "new" and image_count(c) <= 1


def active_job(session: Session, owner_id: int) -> models.Job | None:
    return session.scalar(
        select(models.Job)
        .where(models.Job.owner_id == owner_id, models.Job.kind == KIND, models.Job.status.in_(jobs.ACTIVE))
        .order_by(models.Job.id.desc())
        .limit(1)
    )


def pending_ids(session: Session, owner_id: int) -> list[int]:
    """사진을 가져오는 중인 후보 id(화면 카드에 '사진 가져오는 중')."""
    job = active_job(session, owner_id)
    if job is None:
        return []
    items = jobs.loads(job.payload).get("items")
    return [i["candidate_id"] for i in items if isinstance(i, dict) and isinstance(i.get("candidate_id"), int)] if isinstance(items, list) else []


def enqueue_for_pick(session: Session, owner: models.User, pick_req: models.PickRequest) -> models.Job | None:
    """사진 1장 이하 후보로 pdd_images 작업을 만든다. 대상이 없으면 None. 진행 중이면 그 작업."""
    existing = active_job(session, owner.id)
    if existing is not None:
        return existing
    cands = session.scalars(
        select(models.Candidate)
        .where(models.Candidate.pick_id == pick_req.id, models.Candidate.owner_id == owner.id)
        .order_by(models.Candidate.id)
    ).all()
    items = [{"candidate_id": c.id, "url": c.url} for c in cands if needs_images(c)][:MAX_ITEMS]
    if not items:
        return None
    return jobs.enqueue(session, owner, KIND, {"pick_id": pick_req.id, "items": items})


@router.post("/picks/{pick_id}/images")
def start_images(pick_id: int, user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    """[사진 더 가져오기]."""
    jobs.mark_stale(session)
    pick_req = pick._own_pick(session, user, pick_id)
    if not user.aside_profile:
        common.notify_admins_once(session, "자동 도우미 프로필이 없어요", f"{user.display_name or user.username} 계정")
        session.commit()
        raise HTTPException(400, common.PROFILE_MISSING_SENT)
    job = enqueue_for_pick(session, user, pick_req)
    if job is None:
        raise HTTPException(400, "사진을 더 가져올 물건이 없어요.")
    session.commit()
    return pick.state(session, user, pick._own_pick(session, user, pick_id))


def images_state(session: Session, user: models.User) -> dict:
    job = active_job(session, user.id)
    return {"images_pending": pending_ids(session, user.id), "images_job_active": job is not None}


pick.state_extras.append(images_state)


class ImagesIn(BaseModel):
    images: dict[str, list] = Field(default_factory=dict)


def save_images(session: Session, job: models.Job, images: object) -> dict:
    allowed = {i["candidate_id"] for i in jobs.loads(job.payload).get("items", []) if isinstance(i, dict)}
    saved = skipped = 0
    for key, urls in (images.items() if isinstance(images, dict) else []):
        try:
            cid = int(key)
        except (TypeError, ValueError):
            skipped += 1
            continue
        c = session.get(models.Candidate, cid)
        if c is None or c.owner_id != job.owner_id or cid not in allowed:
            skipped += 1
            continue
        if image_count(c) > 1:  # 이미 여러 장이면 덮지 않는다
            skipped += 1
            continue
        found = pick.clean_images(None, urls)
        if not found:
            skipped += 1
            continue
        # 장바구니의 작은 사진은 큰 사진 줄에 없을 때만 뒤에 남긴다(같은 주소면 중복으로 빠짐)
        merged = pick.clean_images(found[0], found[1:] + ([c.image_url] if c.image_url else []))
        c.images_json = json.dumps(merged, ensure_ascii=False)
        c.image_url = merged[0]
        saved += 1
    session.flush()
    return {"saved": saved, "skipped": skipped}


@router.post("/agent/pdd/images/{job_id}", dependencies=[Depends(require_agent)])
def receive_images(job_id: int, body: ImagesIn, session: Session = Depends(get_session)) -> dict:
    job = session.get(models.Job, job_id)
    if job is None or job.kind != KIND:
        raise HTTPException(404, "사진 작업이 없어요")
    if job.status != "running":
        raise HTTPException(409, "진행 중인 작업이 아니에요")
    summary = save_images(session, job, body.images)
    session.commit()
    return summary
