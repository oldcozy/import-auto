"""작업 만들기·결과 처리. 기능 모듈은 아래 두 함수만 쓴다.

    from app.agent import jobs
    job = jobs.enqueue(session, owner, "asap_upload", {"bundle_id": 3}, bundle_id=3)
    jobs.on_result("asap_upload", handle)   # handle(session, job, status, result) — 같은 트랜잭션 안에서 부른다

규칙
- 같은 사람·같은 kind·같은 묶음의 작업이 이미 queued/running이면 새로 만들지 않고 그것을 돌려준다(중복 실행 방지).
- running인데 연결기 신호(가져간 시각 또는 마지막 '아직 하는 중' alive_at)가 STALE_MINUTES 넘게 없으면
  needs_check로 둔다. 실패가 아니라 '결과를 모름'이다(올리기·결제처럼 다시 하면 안 되는 일이 있으므로 다시 queued로
  돌리지 않는다). 연결기는 작업하는 동안 1분마다 신호를 보내므로 작업이 길어도 묶이지 않는다(2026-12-03 고르기 시간 제한 없앰).
- 기능 모듈은 가져가기 직전의 막음(before_claim)과 늦게 온 결과 받기(on_late_result)를 더 등록할 수 있다.
  늦은 결과는 mark_stale이 닫은 작업(result에 LOST 표시)만, 등록한 종류만, 한 번만 받는다.
- 찾고 나서 바꾸는 일(만들기·주기·끝내기)은 _lock으로 쓰기 잠금을 먼저 잡고 그 뒤에 다시 읽는다(2026-12-31 이슈 #45).
- payload와 result에는 개인정보·통관번호를 넣지 않는다. 작업 코드가 필요하면 연결기 API로 따로 받는다.
"""

import json
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import func, select, text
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
    "pdd_import": "산 물건 가져오기",
}
# REPORT_KINDS 중 저절로 돈 것만 여기서 알리는 작업. 사람이 누른 것은 결과 처리가 주인과 관리자에게 알린다
AUTO_ONLY_REPORT = {"pdd_import"}

LOST = "signal_lost"  # mark_stale이 닫은 작업의 result에 남기는 표시. 늦은 결과를 받으면 지운다
STAGE_BLOCKED = "blocked"  # before_claim이 막아 연결기에 주지 않고 끝낸 작업

ResultHandler = Callable[[Session, models.Job, str, dict], None]
_handlers: dict[str, ResultHandler] = {}
_claim_blocks: dict[str, Callable[[Session, models.Job], str]] = {}
_late_checks: dict[str, Callable[[Session, models.Job, str, dict], str]] = {}


def on_result(kind: str, handler: ResultHandler) -> None:
    _handlers[kind] = handler


def before_claim(kind: str, block: Callable[[Session, models.Job], str]) -> None:
    """연결기에 주기 직전에 부른다. 까닭을 돌려주면 주지 않고 failed(stage=blocked)로 끝낸다."""
    _claim_blocks[kind] = block


def on_late_result(kind: str, check: Callable[[Session, models.Job, str, dict], str]) -> None:
    """이 종류는 신호가 끊겨 닫힌 뒤 온 결과도 받는다. check가 까닭을 돌려주면(그 사이 사람이 손댐) 반영하지 않고
    관리자에게만 알린다. 빈 글자면 제때 온 것처럼 on_result 처리 함수로 반영한다."""
    _late_checks[kind] = check


def _lock(session: Session) -> None:
    """이 트랜잭션이 끝날 때까지 다른 요청이 작업을 만들거나 바꾸지 못하게 쓰기 잠금을 먼저 잡는다. 바뀌는 값은 없다.
    SQLite(운영)는 첫 UPDATE에서 DB 쓰기 잠금을 잡고, 다른 DB는 이 한 줄을 잠근다. 잡은 뒤에는 꼭 다시 읽는다."""
    session.execute(text("UPDATE users SET active = active WHERE id = (SELECT MIN(id) FROM users)"))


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
        _lock(session)  # 찾기와 넣기 사이에 다른 요청이 같은 작업을 만들지 못하게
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
    query = select(models.Job).where(models.Job.status == "running", last_signal < limit)
    if session.scalar(query.limit(1)) is None:
        return 0
    _lock(session)  # 바로 지금 온 결과를 '확인 필요'로 덮지 않게 다시 읽는다
    stale = session.scalars(query.execution_options(populate_existing=True)).all()
    for job in stale:
        _finish(session, job, "needs_check", {LOST: True}, "연결기에서 결과가 오지 않았어요. 실제로 됐는지 확인해 주세요.")
    return len(stale)


def claim(session: Session, kinds: list[str], token: str = "") -> models.Job | None:
    """가장 오래된 queued 작업 하나를 running으로 바꿔 준다. Aside 프로필이 없는 계정의 작업은 실패로 끝낸다.
    로그인이 풀린 것을 아는 사이트의 작업은 주지 않고 줄에 두거나 끝낸다(hold.py).

    token: 연결기가 보낸 표. 같은 표로 이미 준 running 작업이 있으면 그것을 다시 준다. 대답이 오는 길에 끊겨
    연결기가 같은 표로 다시 물은 경우다(2026-12-03 작업 82: 서버는 줬는데 연결기는 못 받아 60분 묶임)."""
    mark_stale(session)
    if not kinds:
        return None
    waiting = select(models.Job).where(models.Job.status == "queued", models.Job.kind.in_(kinds)).order_by(models.Job.id)
    any_waiting = session.scalar(waiting.limit(1)) is not None
    if any_waiting:
        _lock(session)  # 겹쳐 온 물음(다른 주소로 다시 물음 등)이 같은 작업이나 같은 상자의 작업을 나눠 가져가지 않게
    if token:
        given = session.scalar(
            select(models.Job).where(models.Job.status == "running", models.Job.claim_token == token).limit(1)
        )
        if given is not None:
            return given
    if not any_waiting:
        return None  # 잠그지 않았으므로 방금 생긴 작업은 다음 물음에 준다
    from app.agent import hold  # hold가 이 모듈을 부르므로 늦게 부른다

    # 기다리는 작업을 모두 본다: 로그인을 기다리는 작업이 뒤의 다른 작업을 막지 않고, 기다림 표시도 제때 붙고 지워진다
    first = None
    for job in session.scalars(waiting.execution_options(populate_existing=True)).all():
        owner = session.get(models.User, job.owner_id)
        if owner is None or not owner.active or not owner.aside_profile:
            _finish(session, job, "failed", {}, "이 계정의 Aside 프로필이 정해지지 않아 실행하지 않았어요.")
            continue
        block = _claim_blocks.get(job.kind)
        why = block(session, job) if block else ""
        if why:
            _finish(session, job, "failed", {"stage": STAGE_BLOCKED}, why)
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
    """연결기 결과를 기록한다. 이미 끝난 작업이면 아무것도 바꾸지 않고 False(신호가 끊겨 닫힌 작업은 _finish_late)."""
    if status not in RESULT_STATUSES:
        raise ValueError(status)
    _lock(session)  # 같은 결과가 겹쳐 와도 한 번만
    session.refresh(job)
    if job.status != "running":
        return _finish_late(session, job, status, result or {}, message)
    _finish(session, job, status, result, message)
    return True


def _finish_late(session: Session, job: models.Job, status: str, result: dict, message: str) -> bool:
    """mark_stale이 닫은 작업에 늦게 온 결과. 반영했으면 True. LOST 표시를 지우므로 두 번째부터는 아무것도 하지 않는다.
    닫힌 뒤 관리자가 failed로 바꾼 작업도 여기로 온다(표시가 남아 있다). 그때 반영할지는 check가 정한다."""
    check = _late_checks.get(job.kind)
    before = loads(job.result)
    if check is None or not before.pop(LOST, False):
        return False
    why = check(session, job, status, result)
    if not why:
        _finish(session, job, status, result, message)
        return True
    request_no = str(result.get("request_no") or "").strip()[:200]
    came = " · ".join(t for t in (request_no and f"신청서 {request_no}", message or status) if t)
    note = f"늦게 온 결과를 반영하지 않았어요. {why} 온 결과: {came}"
    before.update(late_status=status, late_stage=result.get("stage"), **({"request_no": request_no} if request_no else {}))
    job.result = json.dumps(before, ensure_ascii=False)
    job.message = f"{job.message} {note}".strip()[:2000]
    from app import notify

    notify.notify_admins(session, "늦게 온 결과가 있어요", note, _box_url(session, job))
    session.flush()
    return False


def _box_url(session: Session, job: models.Job) -> str:
    """관리자 알림을 누르면 열릴 곳: 작업의 상자(이슈 #48). 상자가 없거나 지워졌으면 처음 화면."""
    if job.bundle_id is None or session.get(models.Bundle, job.bundle_id) is None:
        return "/"
    return f"/bundles/{job.bundle_id}"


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
        if (result or {}).get(LOST):
            message = job.message  # 처리 함수가 종류에 맞는 말로 바꿨을 수 있다
        notify.notify_admins(session, "확인이 필요한 작업이 있어요", (message or "")[:150] or job.kind,
                             "/pdd-login" if pdd_login else _box_url(session, job))
    elif (status == "failed" and job.kind in REPORT_KINDS and (result or {}).get("stage") != "login_wait_expired"
          and (job.kind not in AUTO_ONLY_REPORT or loads(job.payload).get("auto") is True)):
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
    _lock(session)  # 연결기가 막 가져간 작업을 '멈춤'으로 덮지 않게
    session.refresh(job)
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
