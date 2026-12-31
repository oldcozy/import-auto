"""에이셉에 자동으로 올리기(흐름 7번). 할 일과 안전장치는 docs/tasks/asap-upload.md.

- 사람이 앱에서 [에이셉에 올리기]를 누르는 것이 승인이다. 그때 엑셀의 지문(sha256)을 payload에 남긴다.
  연결기가 엑셀을 받을 때 지문이 다르면(그사이 묶음·신청 정보가 바뀜) 409로 막는다.
- payload·result에는 개인정보·통관번호를 넣지 않는다(트래킹 번호·물건 수·묶음번호만).
- 결과를 모르는 작업(needs_check) 뒤에는 [신청하기]까지 눌렀을 수 있으므로 다시 올리지 않는다.
  화면에서도 막지만, 마지막 문은 연결기에 주기 직전의 claim_block이다.
- 신호가 끊겨 닫힌 뒤 늦게 온 결과는 그 사이 사람이 손대지 않았을 때만 반영한다(late_block).
"""

import hashlib
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models, notify
from app.agent import hold, jobs
from app.asap import service
from app.asap.excel import ExcelError

KIND = "asap_upload"

# 연결기 결과 result["stage"]
STAGE_READY = "ready"  # 시험 올리기 성공([신청하기]는 안 누름). 사람이 앱에서 [에이셉에 신청하기]로 승인한다
STAGE_SUBMITTED = "submitted"  # [신청하기]까지 눌렀고 신청 내역에서 확인함
STAGE_ALREADY = "already_applied"  # 신청 내역에 이 묶음 트래킹 번호가 이미 있음


def fingerprint(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def tracking_numbers(bundle: models.Bundle) -> list[str]:
    seen: list[str] = []
    for order in sorted(bundle.orders, key=lambda o: o.id):
        number = service.normalize_tracking_no(order.tracking_no)
        if number and number not in seen:
            seen.append(number)
    return seen


def make_payload(bundle: models.Bundle, content: bytes, submit: bool) -> dict:
    return {
        "bundle_id": bundle.id,
        "bundle_no": bundle.bundle_no,
        "sha256": fingerprint(content),
        "tracking_nos": tracking_numbers(bundle),
        "item_count": sum(len(o.items) for o in bundle.orders),
        "ship_method": bundle.ship_method,  # 미리 채워 본 뒤 무엇이 바뀌었는지 보일 때 쓴다
        "submit": bool(submit),
    }


def _jobs_of(session: Session, bundle: models.Bundle) -> list[models.Job]:
    """이 상자의 올리기 작업, 최근 것부터. claim_block이 막아 시작하지 않은 것은 뺀다."""
    rows = session.scalars(
        select(models.Job)
        .where(models.Job.owner_id == bundle.owner_id, models.Job.kind == KIND, models.Job.bundle_id == bundle.id)
        .order_by(models.Job.id.desc())
    ).all()
    return [j for j in rows if jobs.loads(j.result).get("stage") != jobs.STAGE_BLOCKED]


def latest_job(session: Session, bundle: models.Bundle) -> models.Job | None:
    """화면과 막음의 기준이 되는 작업. 신청 중이거나 신청됐는지 모르는 작업이 있으면 그 뒤에 다른 작업이 있어도 그것이다."""
    rows = _jobs_of(session, bundle)
    return next((j for j in rows if _submits(j) and j.status in ("running", "needs_check")), rows[0] if rows else None)


def active_job(session: Session, bundle: models.Bundle) -> models.Job | None:
    return next((j for j in _jobs_of(session, bundle) if j.status in jobs.ACTIVE), None)


def _submits(job: models.Job) -> bool:
    """[신청하기]까지 누르는 작업인가(아니면 미리 채워 보기)."""
    return bool(jobs.loads(job.payload).get("submit"))


def unknown_submit(job: models.Job | None) -> bool:
    """[신청하기]까지 눌렀을 수 있는데 결과를 모르는 작업인가."""
    return job is not None and job.status == "needs_check" and _submits(job)


HELP_UNKNOWN = "unknown"  # 신청됐는지 모름: 관리자가 에이셉 신청 내역을 봐야 풀린다
HELP_STUCK = "stuck"  # 올리기가 멈춤: 주인이 다시 누르거나 관리자가 엑셀로 올린다
STUCK_VIEWS = ("needs_check", "failed", "rejected", "already_applied")


def help_needed(session: Session, bundle: models.Bundle) -> str:
    """관리자가 풀어 줄 일이 있는 상자인가. 마지막 올리기 작업으로 정한다. 없으면 빈 글자."""
    if not _open(bundle) or bundle.purpose != "personal":
        return ""
    latest = latest_job(session, bundle)
    if unknown_submit(latest):
        return HELP_UNKNOWN
    state = job_state(latest)
    return HELP_STUCK if state is not None and state["view"] in STUCK_VIEWS else ""


def can_help(session: Session, owner: models.User, bundle: models.Bundle) -> bool:
    """관리자가 남의 상자에서 [에이셉에 올렸어요]와 엑셀 받기를 할 수 있는가: 올리기가 막힌 상자만.
    작업이 멈춘 것 말고도, 작업을 만들 수 없는 때(프로필 없음·에이셉 로그인 풀림)와 연결기가 꺼진 때가 든다."""
    if not _open(bundle) or bundle.purpose != "personal" or active_job(session, bundle):
        return False
    from app.agent.routes import agent_state  # routes가 login_check를 부르므로 늦게 부른다(hold.refuse와 같다)

    return bool(
        help_needed(session, bundle)
        or not owner.aside_profile
        or hold.ask_again_message(session, owner, KIND)
        or not agent_state()["online"]
    )


def _open(bundle: models.Bundle) -> bool:
    """아직 에이셉에 신청하지 않은 상자인가."""
    return bundle.status in ("draft", "excel_made") and not bundle.asap_request_no


def claim_block(session: Session, job: models.Job) -> str:
    """두 번 신청을 막는 마지막 문. 같은 상자에 끝나지 않았거나 결과를 모르는 신청이 있으면(미리 채워 보기도) 주지 않는다.
    관리자가 [에이셉에 없음 확인]을 누르면 앞 작업이 failed가 되어 다시 열린다. 둘 다 기다리는 중이면 먼저 만든 것이 나간다."""
    bundle = session.get(models.Bundle, job.bundle_id) if job.bundle_id is not None else None
    if bundle is None:
        return ""
    if not _open(bundle):
        return "이미 에이셉에 신청한 상자라 시작하지 않았어요."
    others = session.scalars(
        select(models.Job).where(
            models.Job.kind == KIND,
            models.Job.bundle_id == bundle.id,
            models.Job.id != job.id,
            models.Job.status.in_(("queued", "running", "needs_check")),
        )
    ).all()
    if any(_submits(o) and (o.status != "queued" or o.id < job.id) for o in others):
        return "같은 상자에 끝나지 않았거나 결과를 모르는 신청이 있어 시작하지 않았어요."
    return ""


jobs.before_claim(KIND, claim_block)


STAGE_ADMIN_NOT_FOUND = "admin_not_found"  # 관리자가 에이셉 신청 내역에 없다고 확인함
STAGE_REJECTED = "asap_rejected"  # [신청하기] 뒤 에이셉이 '오류안내'로 거절함(등록 안 됨)


def mark_not_in_asap(session: Session, job: models.Job, admin: models.User) -> None:
    """'확인 필요'인 올리기 작업을 관리자 확인으로 failed로 바꾼다. 그러면 다시 미리 채워 보기·신청을 할 수 있다.
    자동으로 다시 누르지 않는다. 다음 단계는 사람이 앱에서 누른다."""
    result = jobs.loads(job.result)
    result.update(stage=STAGE_ADMIN_NOT_FOUND, previous_stage=result.get("stage"), checked_by=admin.username)
    job.status = "failed"
    job.result = json.dumps(result, ensure_ascii=False)
    job.message = ((job.message or "") + " 관리자가 에이셉 신청 내역에 없다고 확인했어요.").strip()[:2000]
    session.flush()


def _same_as_approved(session: Session, bundle: models.Bundle, job: models.Job) -> bool:
    """지금 엑셀이 그 작업이 승인받은 엑셀과 같은가(상자·물건·받는 사람 정보가 그대로인가)."""
    settings = session.get(models.AsapSettings, bundle.owner_id)
    previous = service.previous_ship_method(session, bundle.owner_id, settings, exclude_id=bundle.id)
    try:
        excel, _ = service.build_excel(bundle, settings, previous)
    except ExcelError:
        return False
    return fingerprint(excel.content) == jobs.loads(job.payload).get("sha256")


def late_block(session: Session, job: models.Job, status: str, result: dict) -> str:
    """늦게 온 결과를 상자에 반영하지 않을 까닭(그 사이 사람이 손댐). 없으면 빈 글자."""
    bundle = session.get(models.Bundle, job.bundle_id) if job.bundle_id is not None else None
    if bundle is None:
        return "그 사이 상자를 지웠어요."
    if not _open(bundle):
        return "그 사이 신청한 상자로 바뀌었어요."
    if job.status != "needs_check":
        why = "그 사이 관리자가 에이셉에 없다고 확인했어요."
    elif any(j.id > job.id for j in _jobs_of(session, bundle)):
        why = "그 사이 다시 올렸어요."
    elif not _same_as_approved(session, bundle, job):
        why = "그 사이 상자나 받는 사람 정보가 바뀌었어요."
    else:
        return ""
    if _submits(job) and (status != "failed" or result.get("stage") == STAGE_ALREADY):
        # 신청됐거나 됐을 수 있다: 사람이 다시 확인할 때까지 이 상자를 또 신청하지 못하게 '확인 필요'로 둔다
        job.status = "needs_check"
    return why


jobs.on_late_result(KIND, late_block)

PREVIEW_LOST = "미리 채워 보기가 끊겼어요. 다시 눌러 주세요"


def handle_result(session: Session, job: models.Job, status: str, result: dict) -> None:
    """연결기 결과를 묶음에 반영한다(jobs.finish와 같은 트랜잭션)."""
    if job.bundle_id is None or result.get("stage") == jobs.STAGE_BLOCKED:  # 막힌 작업은 앞 작업이 이미 알렸거나 알린다
        return
    if result.get(jobs.LOST) and not _submits(job):
        job.message = PREVIEW_LOST
    bundle = session.get(models.Bundle, job.bundle_id)
    if bundle is None or bundle.owner_id != job.owner_id:
        return
    if status == "done" and result.get("stage") == STAGE_SUBMITTED:
        request_no = str(result.get("request_no") or "").strip()[:200]
        if request_no:
            bundle.asap_request_no = request_no
        if bundle.status in ("draft", "excel_made"):
            bundle.status = "applied"
            bundle.applied_at = jobs.now()
        # 신청이 끝났을 때만 '지난 신청 항구'를 바꾼다(미리 채워 보기만 한 상자는 기준이 되지 않음)
        settings = session.get(models.AsapSettings, bundle.owner_id)
        if settings is not None and bundle.ship_method is not None:
            settings.last_ship_method = bundle.ship_method
    # 시험 올리기(ready), 이미 신청됨, 실패, 확인 필요는 묶음 상태를 바꾸지 않는다.
    # ready면 앱에서 [에이셉에 신청하기]로, 나머지는 신청 내역을 보고 [에이셉에 올렸어요]로 사람이 이어 간다.
    owner = session.get(models.User, bundle.owner_id)
    title, body = result_notice(bundle, job, status, result, for_admin=bool(owner and owner.is_admin))
    if status == "failed" and result.get("stage") not in (STAGE_ALREADY, hold.STAGE_ASK_AGAIN) and not result.get("need_admin"):
        # 작업 원문은 관리자에게만. need_admin이면 공용 jobs가 이미 보낸다
        notify.notify_admins(session, "에이셉 올리기가 멈췄어요", f"{service.box_name(bundle)}: {job.message}"[:150], f"/bundles/{bundle.id}")
    if title:
        # 알림 글에는 묶음번호·신청서 번호만 넣는다(개인정보·통관번호 없음)
        notify.notify(session, job.owner_id, title, body, f"/bundles/{bundle.id}")


def result_notice(
    bundle: models.Bundle, job: models.Job, status: str, result: dict, for_admin: bool = False
) -> tuple[str, str]:
    """상자 주인에게 보낼 올리기 결과 알림(제목, 내용). 보낼 것이 없으면 ("", "").
    for_admin: 주인이 관리자라 신청됐는지를 스스로 확인해야 한다."""
    stage = result.get("stage")
    name = service.box_name(bundle)
    if status == "done" and stage == STAGE_READY:
        return "에이셉 신청 준비가 끝났어요", f"{name}: [신청하기]를 눌러 주세요."
    if status == "done" and stage == STAGE_SUBMITTED:
        request_no = str(result.get("request_no") or "").strip()
        return "에이셉에 신청했어요", f"{name}" + (f" · 신청서 {request_no}" if request_no else "")
    if status == "needs_check" and not _submits(job):
        return "미리 채워 보기가 끊겼어요", f"{name}: 다시 눌러 주세요."
    if status == "needs_check" and not for_admin:
        return "에이셉에 신청됐는지 확인하고 있어요", f"{name}: 다시 누르지 마세요."
    if status == "needs_check":
        return "확인이 필요해요", f"{name}: 에이셉에 신청됐는지 몰라요."
    if status == "failed" and stage == STAGE_ALREADY:
        return "이미 신청된 상자예요", f"{name}: 에이셉 신청 내역에 이미 있어서 올리지 않았어요."
    if status == "failed" and stage == STAGE_REJECTED:
        return "에이셉이 신청서를 받지 않았어요", f"{name}"
    if status == "failed":
        if result.get("need_admin"):
            reason = "로그인이나 보안 확인이 필요해요."
        elif stage == hold.STAGE_ASK_AGAIN:
            reason = (job.message or "").strip()  # 서버가 쓴 쉬운 말(로그인된 뒤 다시 눌러 주세요)
        else:
            reason = "잠시 멈췄어요. 눌러서 확인해 주세요."
        return "에이셉 올리기가 멈췄어요", f"{name}: {reason}"[:200]
    return "", ""


jobs.on_result(KIND, handle_result)


def job_state(job: models.Job | None) -> dict | None:
    """화면에 보일 올리기 작업 상태."""
    if job is None:
        return None
    data = jobs.job_out(job)
    result = data["result"]
    stage = result.get("stage") if isinstance(result, dict) else None
    if job.status == "queued":
        view = "waiting"
    elif job.status == "running":
        view = "running"
    elif job.status == "done" and stage == STAGE_SUBMITTED:
        view = "submitted"
    elif job.status == "done" and stage == STAGE_READY:
        view = "ready"
    elif unknown_submit(job):
        view = "needs_check"
    elif job.status == "cancelled":
        view = "cancelled"
    elif job.status == "failed" and stage == STAGE_ALREADY:
        view = "already_applied"
    elif job.status == "failed" and stage == STAGE_REJECTED:
        view = "rejected"
    elif job.status == "failed":
        view = "failed"
    else:
        # done인데 단계를 모르거나, 신청을 누르지 않는 미리 채워 보기가 끊김(다시 해도 된다)
        view = "needs_check" if _submits(job) else "failed"
    return {
        "id": job.id,
        "status": job.status,
        "view": view,
        "submit": _submits(job),
        "message": job.message,
        "request_no": str(result.get("request_no") or "") if isinstance(result, dict) else "",
        # [신청하기]를 누른 뒤 기록(창 글·주소·화면 글 앞부분). 관리자에게만 보인다(routes에서 가림)
        "admin_detail": str(result.get("admin_detail") or "")[:2000] if isinstance(result, dict) else "",
        "created_at": data["created_at"],
        "finished_at": data["finished_at"],
    }
