"""로그인이 풀린 것을 알면 작업을 시작하지 않고 줄에 두기(이슈 #30, 2026-12-31).

예전에는 로그인이 풀린 것을 정기 확인(login_check.py)으로 이미 알면서도 작업을 시작해 몇 분 뒤 멈췄다.
jobs.claim이 기다리는 작업마다 look()을 불러 시작할지 정한다. 상태를 모르면 예전처럼 바로 시작한다.
- KINDS(읽기만 하는 작업): 줄에 두었다가 로그인이 확인되면 저절로 시작한다. 여기 없는 종류는 붙잡지 않는다.
- ASK_AGAIN(신청·올리기): 저절로 시작하지 않는다. 풀린 것을 알면 만들지 않고(asap/routes.py), 이미 줄에 있던 것은 끝낸다.
  누른 것을 거절할 때는 로그인 확인을 바로 한 번 줄 세운다(refuse).
  사람이 로그인된 뒤 다시 누른다.
- 로그인을 기다린 지 MAX_WAIT이 넘으면 로그인돼도 시작하지 않고 끝낸다.
- 저절로 도는 일(payload.auto: 하루 3번 가져오기·상태 읽기와 거기서 이어지는 일)은 기다리지 않는다. 풀린 것을 알면
  알림 없이 취소하고 다음 회차에 맡긴다(이슈 #35). 사람이 같은 일을 누르면 by_person이 표시를 지워 기다리게 한다.
- 로그인 확인과 핀둬둬 QR 로그인은 두 목록 어디에도 없으므로 붙잡지 않는다(붙잡으면 로그인된 것을 알 길이 없다).

기다리는 작업은 status가 queued 그대로다([취소], 같은 종류 하나만, status.txt의 '진행 중' 수가 예전과 같다).
기다림 표시는 job.result에 {"stage": "login_wait", "service": "pdd"|"asap", "since": 시각}으로 두고, 시작할 때 지운다.
"""

import json
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import models
from app.agent import jobs, login_check

KINDS = {
    "pdd_pick": "pdd",
    "pdd_images": "pdd",
    "pdd_import": "pdd",
    "pdd_wish_check": "pdd",
    "pdd_fill": "asap",  # 이름은 pdd지만 에이셉 조회 창을 읽는다
    "asap_status": "asap",
    "asap_match": "asap",
}
ASK_AGAIN = {"asap_upload": "asap"}
MAX_WAIT = timedelta(hours=1)

STAGE_WAIT = "login_wait"
STAGE_EXPIRED = "login_wait_expired"
STAGE_ASK_AGAIN = "login_ask_again"
EXPIRED_MESSAGE = "오래 기다려서 시작하지 않았어요. 필요하면 다시 눌러 주세요"

STAGE_SKIPPED = "login_skipped"

START, WAIT, STOP, SKIP = "start", "wait", "stop", "skip"


def is_auto(job: models.Job) -> bool:
    """정해진 시각에 저절로 만든 일(이나 거기서 이어진 일)인가."""
    return jobs.loads(job.payload).get("auto") is True


def auto_mark(auto: bool) -> dict:
    """payload에 더할 표시."""
    return {"auto": True} if auto else {}


def by_person(job: models.Job | None) -> models.Job | None:
    """사람이 누른 일이 이미 줄에 있는 저절로 도는 일과 합쳐지면, 사람이 누른 것으로 바꾼다."""
    if job is not None and job.status in jobs.ACTIVE and is_auto(job):
        job.payload = json.dumps({**jobs.loads(job.payload), "auto": False}, ensure_ascii=False)
    return job


def wait_message(service: str) -> str:
    return f"{login_check.LABELS[service]} 로그인을 기다려요. 로그인되면 저절로 시작해요"


def ask_again_message(session: Session, user: models.User, kind: str) -> str:
    """신청·올리기를 해도 되는가. 로그인이 풀린 것을 알면 사람에게 보일 말, 아니면 빈 글자."""
    service = ASK_AGAIN[kind]
    if login_check.lost(session, user, service) is None:
        return ""
    return f"{login_check.LABELS[service]} 로그인이 풀려 있어요. 로그인된 뒤 다시 눌러 주세요"


def refuse(session: Session, user: models.User, kind: str) -> str:
    """사람이 신청·올리기를 눌렀을 때 거절할 말, 막을 것이 없으면 빈 글자. 사람이 방금 Aside에서 직접 로그인했을 수 있으므로
    로그인 확인을 바로 한 번 줄 세운다(5분 간격 제한은 check_for_waiting). 부른 쪽이 commit한 뒤 알린다."""
    from app.agent.routes import agent_state  # routes가 login_check를 부르므로 늦게 부른다

    message = ask_again_message(session, user, kind)
    if message and agent_state()["online"] and login_check.check_for_waiting(session, user, ASK_AGAIN[kind]):
        label = login_check.LABELS[ASK_AGAIN[kind]]
        return f"{label} 로그인이 풀려 있어요. 지금 로그인을 다시 확인하고 있어요. 잠시 뒤 다시 눌러 주세요"
    return message


def is_waiting(session: Session, job: models.Job) -> bool:
    """로그인을 기다리느라 시작하지 못하는 작업인가."""
    if job.status != "queued" or job.kind not in KINDS:
        return False
    owner = session.get(models.User, job.owner_id)
    return owner is not None and login_check.lost(session, owner, KINDS[job.kind]) is not None


def _waited_since(session: Session, job: models.Job, lost: models.Job) -> datetime:
    """로그인을 기다리기 시작한 시각: 작업을 만든 때와 풀린 것을 안 때 중 늦은 쪽.
    created_at은 DB 시계(SQLite는 UTC)라 서버 시각과 바로 견주지 않고, DB 시계로 잰 나이를 뺀다."""
    age = session.scalar(select(func.now())).replace(tzinfo=None) - job.created_at
    created = jobs.now() - max(age, timedelta(0))
    return max(created, lost.finished_at or created).replace(microsecond=0)


def look(session: Session, owner: models.User, job: models.Job) -> tuple[str, dict, str]:
    """기다리는 작업 하나를 어떻게 할지 (START / WAIT / STOP / SKIP(여기서 취소함), 끝낼 때의 result, 끝낼 때의 message)."""
    if job.kind in ASK_AGAIN:
        message = ask_again_message(session, owner, job.kind)
        return (STOP, {"stage": STAGE_ASK_AGAIN}, message) if message else (START, {}, "")
    if job.kind not in KINDS:
        return START, {}, ""
    service = KINDS[job.kind]
    lost = login_check.lost(session, owner, service)
    if lost is not None and is_auto(job):
        jobs.cancel(session, job)
        job.result, job.message = json.dumps({"stage": STAGE_SKIPPED, "service": service}), ""
        return SKIP, {}, ""
    mark = jobs.loads(job.result)
    waited = mark.get("stage") == STAGE_WAIT
    if lost is None and not waited:
        return START, {}, ""
    since = datetime.fromisoformat(mark["since"]) if waited else _waited_since(session, job, lost)
    if jobs.now() - since > MAX_WAIT:
        return STOP, {"stage": STAGE_EXPIRED, "service": service}, EXPIRED_MESSAGE
    if lost is None:
        job.result, job.message = "{}", ""
        return START, {}, ""
    if not waited:
        job.result = json.dumps({"stage": STAGE_WAIT, "service": service, "since": since.isoformat()})
        job.message = wait_message(service)
    login_check.check_for_waiting(session, owner, service)
    return WAIT, {}, ""
