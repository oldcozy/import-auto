"""핀둬둬·에이셉 로그인만 정기적으로 확인하기(공용, 메인 담당. 2026-12-06 사용자).

예전에는 가져오기·상태 읽기 같은 작업을 하다가 걸려야 로그인이 풀린 것을 알았다(하루 3번, 할 일이 없으면 안 돎).
- LOGIN_CHECK_MINUTES(기본 30)마다 Aside 프로필마다 `pdd_login_check`, `asap_login_check` 작업을 하나씩 줄 세운다.
  같은 프로필을 쓰는 계정이 여럿이면 한 번만 본다(가장 작은 계정 id). 0이면 끈다.
- 연결기가 안 붙어 있거나 그 계정에 진행 중인 작업이 있으면 넣지 않는다(진행 중 작업이 로그인을 대신 확인한다).
- 연결기는 화면을 읽기만 한다(scripts/pdd_jobs.py, scripts/asap_jobs.py). 결과 result.state: ok / login / security.
  멈춤으로 끝나도(failed, stage=login|security) 같은 뜻으로 읽는다. 그 밖의 실패는 '모름'이라 상태를 바꾸지 않는다.
- ok에서 login·security로 바뀔 때만 관리자에게 한 번 알린다(30분마다 같은 알림을 되풀이하지 않는다).
- 상태 주소(/api/agent/status.txt) 다섯째 숫자 = 지금 로그인이 풀린(또는 보안 확인에 걸린) 서비스 수.
- 이 작업은 화면의 작업 목록(/api/jobs 기본)에 나오지 않고, 이틀 지난 기록은 지운다.
"""

from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import models, schedule
from app.agent import jobs
from app.config import get_settings

SERVICES = {"pdd": "pdd_login_check", "asap": "asap_login_check"}
KINDS = tuple(SERVICES.values())
LABELS = {"pdd": "핀둬둬", "asap": "에이셉"}
BAD = ("login", "security")
KNOWN = ("ok", *BAD)
KEEP_DAYS = 2
SCHEDULE_NAME = "login_check"


def times(minutes: int) -> list[str]:
    """하루를 minutes 간격으로 나눈 시각들("HH:MM"). 0 이하면 빈 목록."""
    if minutes <= 0:
        return []
    minutes = max(5, min(minutes, 24 * 60))
    return [f"{m // 60:02d}:{m % 60:02d}" for m in range(0, 24 * 60, minutes)]


def state_of(job: models.Job) -> str | None:
    """끝난 확인 작업의 상태(ok/login/security). 모르면 None."""
    result = jobs.loads(job.result)
    state = result.get("state") or result.get("stage")
    return state if state in KNOWN else None


def _targets(session: Session) -> list[models.User]:
    """Aside 프로필마다 한 계정(가장 작은 id)."""
    seen: set[str] = set()
    out = []
    for user in session.scalars(select(models.User).where(models.User.active.is_(True)).order_by(models.User.id)):
        if user.aside_profile and user.aside_profile not in seen:
            seen.add(user.aside_profile)
            out.append(user)
    return out


def enqueue_all(session: Session, force: bool = False) -> list[int]:
    """확인 작업을 줄 세운다. 줄 세운 작업 id. force=True(관리자가 누름)면 연결기 상태·진행 중 작업을 따지지 않는다."""
    from app.agent.routes import agent_state  # routes가 이 모듈을 부르므로 늦게 부른다

    cutoff = jobs.now() - timedelta(days=KEEP_DAYS)
    session.execute(delete(models.Job).where(
        models.Job.kind.in_(KINDS), models.Job.status.notin_(jobs.ACTIVE), models.Job.created_at < cutoff))
    if not force and not agent_state()["online"]:
        return []
    queued = []
    for user in _targets(session):
        busy = session.scalar(select(models.Job.id).where(
            models.Job.owner_id == user.id, models.Job.status.in_(jobs.ACTIVE), models.Job.kind.notin_(KINDS)).limit(1))
        if busy is not None and not force:
            continue
        for kind in KINDS:
            queued.append(jobs.enqueue(session, user, kind, {}).id)
    session.flush()
    return queued


def _previous_state(session: Session, job: models.Job) -> str | None:
    rows = session.scalars(select(models.Job).where(
        models.Job.owner_id == job.owner_id, models.Job.kind == job.kind, models.Job.id != job.id,
        models.Job.status.in_(jobs.RESULT_STATUSES)).order_by(models.Job.id.desc()).limit(10))
    for row in rows:
        state = state_of(row)
        if state:
            return state
    return None


def _service(kind: str) -> str:
    return next(s for s, k in SERVICES.items() if k == kind)


def handle_result(session: Session, job: models.Job, status: str, result: dict) -> None:
    state = state_of(job)
    if state not in BAD or _previous_state(session, job) in BAD:
        return
    from app import notify

    label = LABELS[_service(job.kind)]
    if job.kind == SERVICES["pdd"]:  # QR을 휴대폰에서 보고 승인하는 화면(app/agent/qr_login.py)으로 보낸다
        title = "핀둬둬 로그인이 풀렸어요" if state == "login" else "핀둬둬에 보안 확인이 나왔어요"
        notify.notify_admins(session, title, "눌러서 [QR 보기]를 하고 핀둬둬 앱으로 찍어 주세요", "/pdd-login")
        return
    if state == "login":
        notify.notify_admins(session, f"{label} 로그인이 풀렸어요", "서버 노트북 Aside 브라우저에서 다시 로그인해 주세요", "/")
    else:
        notify.notify_admins(session, f"{label}에 보안 확인이 나왔어요", "서버 노트북 Aside 브라우저에서 사람이 확인해 주세요", "/")


def states(session: Session) -> dict[str, dict[str, str | None]]:
    """프로필별 마지막으로 안 상태 {계정 이름: {"pdd": "ok"|"login"|"security"|None, "asap": ...}}."""
    out: dict[str, dict[str, str | None]] = {}
    for user in _targets(session):
        row: dict[str, str | None] = {}
        for service, kind in SERVICES.items():
            row[service] = None
            for job in session.scalars(select(models.Job).where(
                    models.Job.owner_id == user.id, models.Job.kind == kind,
                    models.Job.status.in_(jobs.RESULT_STATUSES)).order_by(models.Job.id.desc()).limit(10)):
                state = state_of(job)
                if state:
                    row[service] = state
                    break
        out[user.username] = row
    return out


def logged_out_count(session: Session) -> int:
    return sum(1 for row in states(session).values() for state in row.values() if state in BAD)


def _scheduled(session: Session) -> None:
    enqueue_all(session)


for _kind in KINDS:
    jobs.on_result(_kind, handle_result)
_times = times(get_settings().login_check_minutes)
if _times:
    schedule.register(SCHEDULE_NAME, _times, _scheduled)
