"""작업 만들기·결과 처리. 기능 모듈은 아래 두 함수만 쓴다.

    from app.agent import jobs
    job = jobs.enqueue(session, owner, "asap_upload", {"bundle_id": 3}, bundle_id=3)
    jobs.on_result("asap_upload", handle)   # handle(session, job, status, result) — 같은 트랜잭션 안에서 부른다

규칙
- 같은 사람·같은 kind·같은 묶음의 작업이 이미 queued/running이면 새로 만들지 않고 그것을 돌려준다(중복 실행 방지).
- running이 STALE_MINUTES를 넘으면 needs_check로 둔다. 실패가 아니라 '결과를 모름'이다(올리기·결제처럼
  다시 하면 안 되는 일이 있으므로 다시 queued로 돌리지 않는다).
- payload와 result에는 개인정보·통관번호를 넣지 않는다. 작업 코드가 필요하면 연결기 API로 따로 받는다.
"""

import json
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models

ACTIVE = ("queued", "running")
RESULT_STATUSES = ("done", "failed", "needs_check")
STALE_MINUTES = 60

ResultHandler = Callable[[Session, models.Job, str, dict], None]
_handlers: dict[str, ResultHandler] = {}


def on_result(kind: str, handler: ResultHandler) -> None:
    _handlers[kind] = handler


def known_kinds() -> list[str]:
    return sorted(_handlers)


def now() -> datetime:
    return datetime.now().replace(microsecond=0)


def loads(text: str) -> dict:
    try:
        value = json.loads(text or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def enqueue(
    session: Session,
    owner: models.User,
    kind: str,
    payload: dict,
    bundle_id: int | None = None,
    dedupe: bool = True,
) -> models.Job:
    """dedupe=True(기본): 같은 사람·kind·묶음의 진행 중 작업이 있으면 그것을 돌려준다.
    dedupe=False: 항상 새로 만든다(예: 주문서마다 따로 도는 결제 작업). 중복 방지는 부르는 쪽이 맡는다."""
    if dedupe:
        query = select(models.Job).where(
            models.Job.owner_id == owner.id, models.Job.kind == kind, models.Job.status.in_(ACTIVE)
        )
        if bundle_id is not None:
            query = query.where(models.Job.bundle_id == bundle_id)
        existing = session.scalar(query.order_by(models.Job.id))
        if existing:
            return existing
    job = models.Job(
        owner_id=owner.id,
        kind=kind,
        bundle_id=bundle_id,
        payload=json.dumps(payload, ensure_ascii=False),
        status="queued",
    )
    session.add(job)
    session.flush()
    return job


def mark_stale(session: Session) -> int:
    limit = now() - timedelta(minutes=STALE_MINUTES)
    stale = session.scalars(
        select(models.Job).where(models.Job.status == "running", models.Job.claimed_at < limit)
    ).all()
    for job in stale:
        _finish(session, job, "needs_check", {}, "연결기에서 결과가 오지 않았어요. 실제로 됐는지 확인해 주세요.")
    return len(stale)


def claim(session: Session, kinds: list[str], token: str = "") -> models.Job | None:
    """가장 오래된 queued 작업 하나를 running으로 바꿔 준다. Aside 프로필이 없는 계정의 작업은 실패로 끝낸다.

    token: 연결기가 보낸 표. 같은 표로 이미 준 running 작업이 있으면 그것을 다시 준다. 대답이 오는 길에 끊겨
    연결기가 같은 표로 다시 물은 경우다(2026-12-03 작업 82: 서버는 줬는데 연결기는 못 받아 60분 묶임)."""
    mark_stale(session)
    if not kinds:
        return None
    if token:
        given = session.scalar(
            select(models.Job).where(models.Job.status == "running", models.Job.claim_token == token).limit(1)
        )
        if given is not None:
            return given
    while True:
        job = session.scalar(
            select(models.Job)
            .where(models.Job.status == "queued", models.Job.kind.in_(kinds))
            .order_by(models.Job.id)
            .limit(1)
        )
        if job is None:
            return None
        owner = session.get(models.User, job.owner_id)
        if owner is None or not owner.active or not owner.aside_profile:
            _finish(session, job, "failed", {}, "이 계정의 Aside 프로필이 정해지지 않아 실행하지 않았어요.")
            continue
        job.status = "running"
        job.claimed_at = now()
        job.claim_token = token
        session.flush()
        return job


def finish(session: Session, job: models.Job, status: str, result: dict, message: str = "") -> bool:
    """연결기 결과를 기록한다. 이미 끝난 작업이면 아무것도 바꾸지 않고 False."""
    if status not in RESULT_STATUSES:
        raise ValueError(status)
    if job.status != "running":
        return False
    _finish(session, job, status, result, message)
    return True


def _finish(session: Session, job: models.Job, status: str, result: dict, message: str) -> None:
    job.status = status
    job.result = json.dumps(result or {}, ensure_ascii=False)
    job.message = (message or "")[:2000]
    job.finished_at = now()
    handler = _handlers.get(job.kind)
    if handler:
        handler(session, job, status, result or {})
    if (result or {}).get("need_admin") or status == "needs_check":
        # 로그인 풀림·보안 확인·결과 모름은 어머니가 고칠 수 없어 관리자에게 알린다
        from app import notify

        notify.notify_admins(session, "확인이 필요한 작업이 있어요", (message or "")[:150] or job.kind, "/")
    session.flush()


def cancel(session: Session, job: models.Job) -> bool:
    if job.status != "queued":
        return False
    job.status = "cancelled"
    job.finished_at = now()
    session.flush()
    return True


def job_out(job: models.Job) -> dict:
    return {
        "id": job.id,
        "kind": job.kind,
        "status": job.status,
        "bundle_id": job.bundle_id,
        "message": job.message,
        "result": loads(job.result),
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "claimed_at": job.claimed_at.isoformat() if job.claimed_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }
