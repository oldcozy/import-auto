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

에이셉 저절로 다시 로그인(ASAP_AUTO_LOGIN, 기본 꺼짐. 2026-12-31 사용자, 이슈 #9). 꺼져 있으면 위와 똑같이 움직인다.
- asap_login_check의 payload에 auto_login=true를 넣으면, 연결기가 로그인이 풀린 것을 볼 때 노트북에 저장된 로그인 정보로
  칸을 채워 [로그인]을 한 번 누르고 result.relogin(ok / no_credential / fill_error / not_filled / no_button / failed /
  security)을 남긴다(scripts/asap_jobs.py). 서버는 로그인 정보를 모른다.
- 계정 잠김 막기: 마지막 '확실한 ok' 뒤로 auto_login을 넣은 작업을 모두 한 번으로 센다(누르지 못한 것, 결과를 모르는 것도).
  MAX_ATTEMPTS번이 되거나 보안 확인이 나오면 확실한 ok가 다시 보일 때까지 넣지 않는다. 작업 기록에서 세므로 서버를 다시
  켜도 이어지고, 세는 데 쓰는 기록은 이틀이 지나도 지우지 않는다.
  - 확실한 ok: 신청 내역 목록이 정말 보인 것(result.list_shown). 점검·오류·빈 화면도 로그인 화면이 아니라 ok로 오므로
    그것만으로는 셈을 풀지 않고, 설정이 켜져 있으면 '모름'으로 본다.
  - 세지 않는 것: 연결기가 로그인 상태도 읽지 못해 다시 로그인을 시작하지 않은 것(result.not_started. 노트북을 켠 직후
    Aside가 아직 안 뜬 때 등). 알릴 것을 미루던 중에 이것만 UNREAD_LIMIT번 이어지면 더 미루지 않고 알린다.
- 관리자가 직접 확인을 누르면(POST /api/login-check, 비밀번호를 새로 등록한 뒤 등) payload에 reset=true를 적어 그 작업부터
  새로 센다. 알림도 새로 한 번 할 수 있다.
- 두 번을 잇달아 써 버리지 않게 앞 시도가 끝나고 RETRY_MINUTES 안의 확인에는 넣지 않는다(노트북을 다시 켠 직후 등).
- 다시 시도할 것이 남았으면 result.waiting=true로 적어 두고 알림을 미룬다. 끝내 안 되면 까닭을 적어 한 번만 알린다.
- 로그인을 기다리는 작업(app/agent/hold.py)이 있거나 사람이 누른 신청·올리기를 거절하면 그 사이트만 WAITING_MINUTES에 한 번까지 더 확인한다(check_for_waiting).
  늘린 확인은 읽기만 한다: payload에 auto_login을 넣지 않고 waiting_job=true로 표시한다. 저절로 로그인은 정기 확인만 하므로
  누르는 횟수도 간격도 그대로다. 기다리는 작업은 '진행 중'으로 세지 않아 정기 확인을 막지 않는다(_busy).
- 연결기가 한동안 안 보이다가 다시 붙으면(app/agent/routes.py) check_after_reconnect로 한 번 확인한다.
"""

import json
from collections.abc import Iterator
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
ASAP_KIND = SERVICES["asap"]
MAX_ATTEMPTS = 2
UNREAD_LIMIT = 4
LOOK_BACK = 10  # 마지막으로 안 상태를 찾을 때 거슬러 보는 정기 확인 수
WAITING_MINUTES = 5
QR_KIND = "pdd_qr_login"  # app/agent/qr_login.py가 이 모듈을 부르므로 이름만 둔다
RETRY_MINUTES = 10
RELOGIN_WHY = {
    "no_credential": "노트북에 등록된 에이셉 로그인 정보가 없어 저절로 로그인하지 못했어요. ",
    "fill_error": "아이디·비밀번호 칸을 채우지 못해 저절로 로그인하지 못했어요. ",
    "not_filled": "아이디·비밀번호 칸이 채워지지 않아 저절로 로그인하지 못했어요. ",
    "no_button": "로그인 화면이나 단추가 알던 것과 달라 저절로 로그인하지 못했어요. ",
    "failed": "로그인 단추를 눌렀는데도 로그인되지 않았어요. ",
}
RELOGIN_WHY_UNKNOWN = "저절로 로그인해 봤지만 되지 않았어요. "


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
    if state == "ok" and job.kind == ASAP_KIND and auto_login_on() and not _sure_ok(job):
        return None
    return state if state in KNOWN else None


def _sure_ok(job: models.Job) -> bool:
    """에이셉 신청 내역 목록이 정말 보였는가."""
    result = jobs.loads(job.result)
    return result.get("state") == "ok" and result.get("list_shown") is True


def _not_started(job: models.Job) -> bool:
    return jobs.loads(job.result).get("not_started") is True


def _is_extra(job: models.Job) -> bool:
    """기다리는 작업 때문에 늘린 확인인가(check_for_waiting)."""
    return jobs.loads(job.payload).get("waiting_job") is True


def _finished(session: Session, owner_id: int, kind: str) -> Iterator[models.Job]:
    """끝난 확인 작업을 새것부터, 정기 확인 LOOK_BACK개까지. 늘린 확인은 수에 넣지 않는다
    (넣으면 상태를 못 읽는 일이 이어질 때 마지막으로 안 상태를 몇 배 빨리 잊는다)."""
    regular = 0
    for job in session.scalars(select(models.Job).where(
            models.Job.owner_id == owner_id, models.Job.kind == kind,
            models.Job.status.in_(jobs.RESULT_STATUSES)).order_by(models.Job.id.desc()).limit(LOOK_BACK * 10)):
        yield job
        regular += not _is_extra(job)
        if regular >= LOOK_BACK:
            return


def _targets(session: Session) -> list[models.User]:
    """Aside 프로필마다 한 계정(가장 작은 id)."""
    seen: set[str] = set()
    out = []
    for user in session.scalars(select(models.User).where(models.User.active.is_(True)).order_by(models.User.id)):
        if user.aside_profile and user.aside_profile not in seen:
            seen.add(user.aside_profile)
            out.append(user)
    return out


def auto_login_on() -> bool:
    settings = get_settings()
    return settings.asap_auto_login and settings.login_check_minutes > 0


def _attempts(session: Session, owner_id: int) -> list[models.Job]:
    """마지막 확실한 ok(또는 관리자가 새로 시작한 작업) 뒤로 저절로 로그인하게 맡긴 에이셉 확인 작업(새것부터).
    연결기가 가져가지 않았거나 다시 로그인을 시작하지 못한 것은 뺀다."""
    out = []
    for job in session.scalars(select(models.Job).where(
            models.Job.owner_id == owner_id, models.Job.kind == ASAP_KIND).order_by(models.Job.id.desc())):
        if _sure_ok(job):
            break
        payload = jobs.loads(job.payload)
        if job.claimed_at is not None and payload.get("auto_login") and not _not_started(job):
            out.append(job)
        if payload.get("reset"):
            break
    return out


def _used_up(attempts: list[models.Job]) -> bool:
    return len(attempts) >= MAX_ATTEMPTS or any(state_of(job) == "security" for job in attempts)


def _payload(session: Session, user: models.User, kind: str) -> dict:
    if kind != ASAP_KIND or not auto_login_on():
        return {}
    attempts = _attempts(session, user.id)
    if _used_up(attempts):
        return {}
    if attempts and (attempts[0].finished_at or jobs.now()) > jobs.now() - timedelta(minutes=RETRY_MINUTES):
        return {}
    return {"auto_login": True}


def _start_over(job: models.Job) -> None:
    """이 확인 작업부터 저절로 로그인한 횟수를 새로 센다. 이미 연결기가 가져간 작업이면 맡긴 내용은 그대로 둔다."""
    payload = {**jobs.loads(job.payload), "reset": True}
    if job.status == "queued":
        payload["auto_login"] = True
    job.payload = json.dumps(payload, ensure_ascii=False)


def _prune(session: Session) -> None:
    """이틀 지난 기록을 지운다. 저절로 로그인한 횟수를 세는 데 쓰는 기록은 남긴다(지우면 셈이 0이 되어 또 누른다)."""
    owners = session.scalars(select(models.Job.owner_id).where(models.Job.kind == ASAP_KIND).distinct()).all()
    keep = [job.id for owner_id in owners for job in _attempts(session, owner_id)]
    cutoff = jobs.now() - timedelta(days=KEEP_DAYS)
    session.execute(delete(models.Job).where(
        models.Job.kind.in_(KINDS), models.Job.status.notin_(jobs.ACTIVE), models.Job.created_at < cutoff,
        models.Job.id.notin_(keep)))


def _busy(session: Session, user: models.User) -> bool:
    """진행 중인 작업이 있는가. 로그인을 기다리는 작업은 뺀다(세면 로그인돼도 확인하지 못해 끝내 시작하지 못한다)."""
    from app.agent import hold  # hold가 이 모듈을 부르므로 늦게 부른다

    rows = session.scalars(select(models.Job).where(
        models.Job.owner_id == user.id, models.Job.status.in_(jobs.ACTIVE), models.Job.kind.notin_(KINDS))).all()
    return any(not hold.is_waiting(session, job) for job in rows)


def _enqueue(session: Session, user: models.User, kind: str) -> models.Job:
    """정기 확인을 줄 세운다. 정기 확인이 이미 있으면 그것을 돌려준다. 늘린 확인에 밀려 저절로 로그인을 거르지 않게,
    기다리는 늘린 확인은 정기 확인으로 바꾸고 이미 도는 것이면 하나 더 만든다."""
    payload = _payload(session, user, kind)
    for job in session.scalars(select(models.Job).where(
            models.Job.owner_id == user.id, models.Job.kind == kind,
            models.Job.status.in_(jobs.ACTIVE)).order_by(models.Job.id)):
        if not _is_extra(job):
            return job
        if job.status == "queued":
            job.payload = json.dumps(payload, ensure_ascii=False)
            return job
    return jobs.enqueue(session, user, kind, payload, dedupe=False)


def enqueue_all(session: Session, force: bool = False) -> list[int]:
    """확인 작업을 줄 세운다. 줄 세운 작업 id. force=True(관리자가 누름)면 연결기 상태·진행 중 작업을 따지지 않고,
    저절로 로그인한 횟수를 새로 센다."""
    from app.agent.routes import agent_state  # routes가 이 모듈을 부르므로 늦게 부른다

    _prune(session)
    if not force and not agent_state()["online"]:
        return []
    queued = []
    for user in _targets(session):
        if not force and _busy(session, user):
            continue
        for kind in KINDS:
            job = _enqueue(session, user, kind)
            if force and kind == ASAP_KIND and auto_login_on():
                _start_over(job)
            queued.append(job.id)
    session.flush()
    return queued


def check_after_reconnect(session: Session) -> bool:
    """연결기가 다시 붙은 뒤 한 번 확인한다. 다른 작업이 진행 중이거나 붙기 전에 시작한 확인이 아직 안 끝나 못 넣었으면
    False(그 작업이 끝나거나 멈춘 것으로 바뀐 뒤 다시 부른다)."""
    if not auto_login_on():
        return True
    users = _targets(session)
    checking = session.scalar(select(models.Job.id).where(
        models.Job.owner_id.in_([user.id for user in users]), models.Job.kind.in_(KINDS),
        models.Job.status == "running").limit(1))
    if checking is not None or any(_busy(session, user) for user in users):
        return False
    enqueue_all(session)
    return True


def _previous(session: Session, job: models.Job) -> models.Job | None:
    """이 작업 전에 마지막으로 상태를 안 확인 작업. 관리자가 새로 시작했으면 그 앞은 보지 않는다."""
    if jobs.loads(job.payload).get("reset"):
        return None
    for row in _finished(session, job.owner_id, job.kind):
        if row.id == job.id:
            continue
        if state_of(row):
            return row
        if jobs.loads(row.payload).get("reset"):
            break
    return None


def _set_waiting(job: models.Job, waiting: bool) -> None:
    job.result = json.dumps({**jobs.loads(job.result), "waiting": waiting}, ensure_ascii=False)


def _unread_in_a_row(session: Session, job: models.Job, previous: models.Job) -> int:
    """상태를 안 마지막 확인 뒤로 다시 로그인을 시작하지 못한 확인 수(이 작업까지)."""
    rows = session.scalars(select(models.Job).where(
        models.Job.owner_id == job.owner_id, models.Job.kind == job.kind,
        models.Job.id > previous.id, models.Job.id <= job.id))
    return sum(1 for row in rows if _not_started(row))


def _still_trying(session: Session, job: models.Job, previous: models.Job | None) -> bool:
    """저절로 로그인을 더 해 볼 것이 남아 알림을 미루는가. 남았으면 그렇다고 기록에 적는다."""
    if job.kind != ASAP_KIND or not auto_login_on() or state_of(job) == "security":
        return False
    if state_of(job) is None and jobs.loads(job.payload).get("auto_login"):
        # 눌렀는지 모르는 시도는 다음 확인에서 상태를 보고 정한다. 시작도 못 하는 일만 이어지면 더 기다리지 않는다
        return previous is None or _unread_in_a_row(session, job, previous) < UNREAD_LIMIT
    if _used_up(_attempts(session, job.owner_id)):
        return False
    if state_of(job) == "login":
        _set_waiting(job, True)
    return True


def _service(kind: str) -> str:
    return next(s for s, k in SERVICES.items() if k == kind)


def _relogin_why(session: Session, job: models.Job) -> str:
    """알림에 적을 까닭. 저절로 로그인을 해 보지 않았으면 빈 글."""
    attempts = _attempts(session, job.owner_id)
    if not attempts:
        return ""
    return RELOGIN_WHY.get(jobs.loads(attempts[0].result).get("relogin"), RELOGIN_WHY_UNKNOWN)


def handle_result(session: Session, job: models.Job, status: str, result: dict) -> None:
    state = state_of(job)
    previous = _previous(session, job)
    waiting = previous is not None and bool(jobs.loads(previous.result).get("waiting"))  # 풀렸지만 아직 알리지 않음
    if state == "ok" or (state is None and not waiting):
        return
    if previous is not None and state_of(previous) in BAD and not waiting:
        return
    if _still_trying(session, job, previous):
        return
    if state is None:  # 풀린 것을 알고 미뤘는데 끝내 상태를 못 읽음: 알리고, 다음에 또 알리지 않게 표시를 지운다
        _set_waiting(previous, False)
        state = "login"
    from app import notify

    label = LABELS[_service(job.kind)]
    if job.kind == SERVICES["pdd"]:  # QR을 휴대폰에서 보고 승인하는 화면(app/agent/qr_login.py)으로 보낸다
        title = "핀둬둬 로그인이 풀렸어요" if state == "login" else "핀둬둬에 보안 확인이 나왔어요"
        notify.notify_admins(session, title, "눌러서 [QR 보기]를 하고 핀둬둬 앱으로 찍어 주세요", "/pdd-login")
        return
    if state == "login":
        why = _relogin_why(session, job) if job.kind == ASAP_KIND else ""
        notify.notify_admins(session, f"{label} 로그인이 풀렸어요", f"{why}서버 노트북 Aside 브라우저에서 다시 로그인해 주세요", "/")
    else:
        notify.notify_admins(session, f"{label}에 보안 확인이 나왔어요", "서버 노트북 Aside 브라우저에서 사람이 확인해 주세요", "/")


def _last_known(session: Session, user: models.User, kind: str) -> models.Job | None:
    """상태를 안 마지막 확인 작업."""
    return next((job for job in _finished(session, user.id, kind) if state_of(job)), None)


def _target_of(session: Session, owner: models.User) -> models.User | None:
    """이 계정의 Aside 프로필을 대표해 확인하는 계정."""
    return next((u for u in _targets(session) if u.aside_profile == owner.aside_profile), None)


def lost(session: Session, owner: models.User, service: str) -> models.Job | None:
    """이 계정의 프로필에서 그 사이트 로그인이 풀렸거나 보안 확인에 걸린 것을 알면 그것을 안 확인 작업, 아니면 None.
    정기 확인을 껐으면 옛 상태가 바뀔 길이 없으므로 모르는 것으로 본다."""
    target = _target_of(session, owner) if get_settings().login_check_minutes > 0 else None
    known = _last_known(session, target, SERVICES[service]) if target else None
    if known is None or state_of(known) not in BAD:
        return None
    if service == "pdd":  # 그 뒤에 QR로 로그인했으면 다음 확인을 기다리지 않는다
        for qr in session.scalars(
                select(models.Job).join(models.User, models.User.id == models.Job.owner_id)
                .where(models.User.aside_profile == owner.aside_profile, models.Job.kind == QR_KIND,
                       models.Job.status == "done", models.Job.finished_at >= known.finished_at)):
            if jobs.loads(qr.result).get("state") == "ok" and (qr.finished_at, qr.id) > (known.finished_at, known.id):
                return None
    return known


def lost_services(session: Session, owner: models.User) -> list[str]:
    """이 계정이 지금 못 쓰는 사이트("pdd", "asap"). 읽기만 한다. 상태를 모르면 넣지 않는다."""
    return [service for service in SERVICES if lost(session, owner, service) is not None]


def asap_gave_up(session: Session, owner: models.User) -> bool:
    """에이셉에 저절로 로그인하기를 다 써서 멈췄고 관리자에게 이미 알렸는가. 아직 다시 해 보는 중이거나 모르면 False. 읽기만 한다."""
    known = lost(session, owner, "asap") if auto_login_on() else None
    if known is None or jobs.loads(known.result).get("waiting"):  # waiting: 다시 해 볼 것이 남아 알림을 미뤘다
        return False
    attempts = _attempts(session, known.owner_id)
    return _used_up(attempts) and attempts[0].status not in jobs.ACTIVE


def check_for_waiting(session: Session, owner: models.User, service: str) -> models.Job | None:
    """로그인을 기다리는 작업이 있을 때 연결기가 일을 물을 때마다, 그리고 신청·올리기를 거절할 때 부른다.
    앞 확인이 끝난 지 WAITING_MINUTES가 지났으면 읽기만 하는 확인을 하나 더 줄 세운다.
    새로 줄 세웠거나 이미 줄에 있는(도는) 확인을 돌려준다. 방금 확인해서 더 하지 않으면 None."""
    target = _target_of(session, owner)
    if target is None:
        return None
    last = session.scalar(select(models.Job).where(
        models.Job.owner_id == target.id, models.Job.kind == SERVICES[service]).order_by(models.Job.id.desc()).limit(1))
    if last is not None and last.status in jobs.ACTIVE:
        return last
    if last is not None and last.finished_at and last.finished_at > jobs.now() - timedelta(minutes=WAITING_MINUTES):
        return None
    return jobs.enqueue(session, target, SERVICES[service], {"waiting_job": True})


def states(session: Session) -> dict[str, dict[str, str | None]]:
    """프로필별 마지막으로 안 상태 {계정 이름: {"pdd": "ok"|"login"|"security"|None, "asap": ...}}."""
    out: dict[str, dict[str, str | None]] = {}
    for user in _targets(session):
        row: dict[str, str | None] = {}
        for service, kind in SERVICES.items():
            known = _last_known(session, user, kind)
            row[service] = state_of(known) if known else None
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
