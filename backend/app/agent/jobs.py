"""작업 만들기·결과 처리. 기능 모듈은 아래 두 함수만 쓴다.

    from app.agent import jobs
    job = jobs.enqueue(session, owner, "asap_upload", {"bundle_id": 3}, bundle_id=3)
    jobs.on_result("asap_upload", handle)   # handle(session, job, status, result) — 같은 트랜잭션 안에서 부른다

규칙
- 같은 사람·같은 kind·같은 묶음의 작업이 이미 queued/running이면 새로 만들지 않고 그것을 돌려준다(중복 실행 방지).
- running인데 연결기 신호(가져간 시각 또는 마지막 '아직 하는 중' alive_at)가 STALE_MINUTES 넘게 없으면
  needs_check로 둔다. 실패가 아니라 '결과를 모름'이다(올리기·결제처럼 다시 하면 안 되는 일이 있으므로 다시 queued로
  돌리지 않는다). 연결기는 작업하는 동안 1분마다 신호를 보내므로 작업이 길어도 묶이지 않는다(2026-12-03 고르기 시간 제한 없앰).
- payload와 result에는 개인정보·통관번호를 넣지 않는다. 작업 코드가 필요하면 연결기 API로 따로 받는다.
"""

import json
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import models

ACTIVE = ("queued", "running")
RESULT_STATUSES = ("done", "failed", "needs_check")
STALE_MINUTES = 20  # 신호가 이만큼 끊기면 연결기가 죽은 것으로 본다(신호는 1분마다)
# 실패해도 결과 처리에서 아무에게도 알리지 않는 작업. 관리자에게 종류마다 하루 한 번 알린다
REPORT_KINDS = {
    "asap_status": "배송 상태 확인",
    "asap_match": "신청한 주문 찾기",
    "pdd_fill": "영문 이름·품목 채우기",
    "pdd_images": "물건 사진 가져오기",
}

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
    last_signal = func.coalesce(models.Job.alive_at, models.Job.claimed_at)
    stale = session.scalars(select(models.Job).where(models.Job.status == "running", last_signal < limit)).all()
    for job in stale:
        _finish(session, job, "needs_check", {}, "연결기에서 결과가 오지 않았어요. 실제로 됐는지 확인해 주세요.")
    return len(stale)


def claim(session: Session, kinds: list[str], token: str = "") -> models.Job | None:
    """가장 오래된 queued 작업 하나를 running으로 바꿔 준다. Aside 프로필이 없는 계정의 작업은 실패로 끝낸다.
    로그인이 풀린 것을 아는 사이트의 작업은 주지 않고 줄에 두거나 끝낸다(hold.py).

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
    from app.agent import hold  # hold가 이 모듈을 부르므로 늦게 부른다

    # 기다리는 작업을 모두 본다: 로그인을 기다리는 작업이 뒤의 다른 작업을 막지 않고, 기다림 표시도 제때 붙고 지워진다
    first = None
    for job in session.scalars(
        select(models.Job).where(models.Job.status == "queued", models.Job.kind.in_(kinds)).order_by(models.Job.id)
    ).all():
        owner = session.get(models.User, job.owner_id)
        if owner is None or not owner.active or not owner.aside_profile:
            _finish(session, job, "failed", {}, "이 계정의 Aside 프로필이 정해지지 않아 실행하지 않았어요.")
            continue
        what, result, message = hold.look(session, owner, job)
        if what == hold.STOP:
            _finish(session, job, "failed", result, message)
        elif what == hold.START and first is None:
            first = job
    if first is not None:
        first.status = "running"
        first.claimed_at = now()
        first.claim_token = token
    session.flush()
    return first


def alive(session: Session, job: models.Job) -> bool:
    """연결기의 '아직 하는 중' 신호. running일 때만 기록하고 True."""
    if job.status != "running":
        return False
    job.alive_at = now()
    session.flush()
    return True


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

        # 핀둬둬 로그인·보안 확인이면 QR을 보는 화면으로(pdd_fill은 에이셉 조회만 하므로 뺀다)
        pdd_login = job.kind.startswith("pdd_") and job.kind != "pdd_fill" and (result or {}).get("stage") in ("login", "security")
        notify.notify_admins(session, "확인이 필요한 작업이 있어요", (message or "")[:150] or job.kind,
                             "/pdd-login" if pdd_login else "/")
    elif status == "failed" and job.kind in REPORT_KINDS and (result or {}).get("stage") != "login_wait_expired":
        _report_failure(session, job, message)
    session.flush()


def _report_failure(session: Session, job: models.Job, message: str) -> None:
    """같은 종류의 실패는 하루 한 번만 관리자에게 알린다. 알린 작업의 result에 admin_told를 남겨 센다."""
    today = now().replace(hour=0, minute=0, second=0)
    told = session.scalar(select(models.Job.id).where(
        models.Job.kind == job.kind, models.Job.finished_at >= today, models.Job.result.contains('"admin_told"')).limit(1))
    if told is not None:
        return
    from app import notify

    owner = session.get(models.User, job.owner_id)
    who = f"{owner.display_name or owner.username} 계정: " if owner else ""
    notify.notify_admins(session, f"{REPORT_KINDS[job.kind]}에 실패했어요", f"{who}{message or job.kind}"[:150], "/")
    job.result = json.dumps({**loads(job.result), "admin_told": True}, ensure_ascii=False)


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
