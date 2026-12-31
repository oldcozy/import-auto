"""연결기용 API(Bearer AGENT_TOKEN)와 화면용 작업 보기.

연결기
- GET  /api/agent/ping                                      → 연결 확인(마지막 접속 시각을 남긴다)
- POST /api/agent/jobs/claim {kinds, claim_token}           → {job: {id, kind, bundle_id, payload, aside_profile} | null}
  claim_token: 대답을 못 받았으면 연결기는 같은 값으로 다시 묻고, 서버는 그 값으로 준 running 작업을 다시 준다.
- POST /api/agent/jobs/{id}/result {status, result, message} → {accepted, status}
  status: done / failed / needs_check. 이미 끝난 작업이면 accepted=false(같은 요청 재전송은 연결기가 성공으로 본다).
- POST /api/agent/jobs/{id}/alive                            → 작업 중 1분마다 '아직 하는 중'. 신호가 20분 끊기면 needs_check
- POST /api/agent/jobs/{id}/waiting {message, round}         → 작업 중 사람을 기다림(핀둬둬 QR 인증 등). running 그대로, 기다림마다 관리자에게 한 번 알림
- 기능별 연결기 API(예: 올릴 엑셀 받기)는 각 기능 라우터에서 require_agent로 막아 만든다.
바깥 감시(infra watchdog)
- GET  /api/agent/status.txt   → 로그인 없이 text/plain 한 줄, 숫자 다섯: `붙음(1/0) 연결기수 마지막응답뒤초 진행중작업수 로그인풀린서비스수`
  예) `1 1 12 0 0`. 숫자만 낸다(비밀값·이름 없음). 자세한 뜻은 아래 status_text.
화면
- GET  /api/jobs?kind=&bundle_id=   → 내 작업 최근 20개, 연결기 상태, 내 Aside 프로필이 정해졌는지
- POST /api/jobs/{id}/cancel        → queued일 때만
- GET  /api/login-check (관리자)    → 프로필별 마지막 로그인 상태 {states: {계정: {pdd, asap}}, minutes}
- POST /api/login-check (관리자)    → 지금 바로 확인 작업을 줄 세운다
"""

import hmac
import time

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import models, told
from app.agent import jobs, login_check
from app.auth import current_user, require_admin
from app.config import get_settings
from app.db import get_session

router = APIRouter(prefix="/api")
_last_seen: dict[str, float] = {}
ONLINE_SECONDS = 60
RECONNECT_SECONDS = 180  # 이만큼 안 보이다가 붙으면 '다시 붙음'(노트북을 다시 켬 등). 짧은 끊김은 세지 않는다
_reconnected = {"check": False}  # 다시 붙은 뒤 로그인 확인을 아직 줄 세우지 않음


def require_agent(authorization: str = Header("")) -> None:
    token = get_settings().agent_token
    if not token:
        raise HTTPException(503, "서버에 AGENT_TOKEN이 없어 연결기를 쓸 수 없어요")
    given = authorization.removeprefix("Bearer ").strip()
    if not hmac.compare_digest(given.encode(), token.encode()):
        raise HTTPException(401, "연결기 토큰이 맞지 않아요")
    seen, now = _last_seen.get("agent"), time.time()
    if seen is None or now - seen >= RECONNECT_SECONDS:  # None: 서버가 막 켜짐
        _reconnected["check"] = True
    _last_seen["agent"] = now


OFFLINE_ALERT_MINUTES = 10
_started_at = time.time()  # 서버가 켜진 시각


def check_offline(session: Session) -> bool:
    """기다리는 작업이 있는데 연결기가 10분 넘게 소식이 없으면 관리자에게 한 번 알린다. 돌아오면 다시 알릴 수 있게 푼다."""
    seen = _last_seen.get("agent")
    # 켜진 직후에는 소식을 아직 못 들었을 뿐일 수 있다. 알린 기록도 그대로 둔다
    if not seen and time.time() - _started_at < OFFLINE_ALERT_MINUTES * 60:
        return False
    offline = (not seen or time.time() - seen > OFFLINE_ALERT_MINUTES * 60) and not _working()
    if not offline:
        told.forget("offline")
        return False
    waiting = session.scalar(select(models.Job.id).where(models.Job.status == "queued").limit(1))
    if waiting is None or told.at("offline") is not None:
        return False
    from app import notify

    notify.notify_admins(session, "PC 연결기가 꺼져 있어요", "기다리는 작업이 있어요. 서버 노트북의 연결기와 Aside를 확인해 주세요", "/")
    session.commit()
    told.mark("offline", time.time())
    return True


def _working() -> bool:
    """연결기가 작업을 가져가 아직 결과를 보내지 않았는가. 작업하는 동안은 신호가 없어도 켜진 것으로 본다
    (2026-11-27: 장바구니 불러오기 중에 'PC가 꺼져 있어요'로 잘못 보였다)."""
    started = _last_seen.get("working")
    return bool(started and time.time() - started < jobs.STALE_MINUTES * 60)


def agent_state() -> dict:
    seen = _last_seen.get("agent")
    working = _working()
    return {
        "online": bool(seen and time.time() - seen < ONLINE_SECONDS) or working,
        "working": working,
        "last_seen_seconds_ago": int(time.time() - seen) if seen else None,
    }


NEVER_SEEN = 999999  # 서버가 켜진 뒤 연결기 소식을 한 번도 못 들음


@router.get("/agent/status.txt", response_class=PlainTextResponse)
def status_text(session: Session = Depends(get_session)) -> str:
    """노트북 안의 감시(infra watchdog, cmd라 JSON을 못 읽음)가 로그인 없이 읽는 연결 상태. 숫자 넷을 빈칸으로 띄운 한 줄.

    1. 붙음: 1/0. 화면의 'PC가 꺼져 있어요'와 같은 기준(60초 안에 소식이 있거나 작업 중).
    2. 연결기 수: 연결기는 하나라서 붙었으면 1, 아니면 0.
    3. 마지막 응답 뒤 초: 한 번도 못 들었으면 999999. 연결기는 작업하는 동안에도 1분마다 '아직 하는 중'을
       보내므로(2026-12-03부터) 보통 60초 안쪽이다.
    4. 진행 중 작업 수(running).
    5. 로그인이 풀렸거나 보안 확인에 걸린 서비스 수(핀둬둬·에이셉, 정기 로그인 확인의 마지막 결과. app/agent/login_check.py).
    서버를 다시 켠 직후에는 연결기가 다시 물을 때까지(6초쯤) 0 0 999999 로 보인다.
    """
    state = agent_state()
    seen = state["last_seen_seconds_ago"]
    running = session.scalar(select(func.count()).select_from(models.Job).where(models.Job.status == "running")) or 0
    online = 1 if state["online"] else 0
    logged_out = login_check.logged_out_count(session)
    return f"{online} {online} {NEVER_SEEN if seen is None else min(seen, NEVER_SEEN)} {running} {logged_out}\n"


class ClaimIn(BaseModel):
    kinds: list[str] = Field(default_factory=list, max_length=20)
    claim_token: str = Field("", max_length=64)  # 대답을 못 받아 다시 물을 때 같은 값(같은 작업을 다시 받음)


class ResultIn(BaseModel):
    status: str
    result: dict = Field(default_factory=dict)
    message: str = Field("", max_length=2000)


@router.get("/agent/ping", dependencies=[Depends(require_agent)])
def ping() -> dict:
    return {"ok": True, "kinds": jobs.known_kinds()}


@router.post("/agent/jobs/claim", dependencies=[Depends(require_agent)])
def claim(body: ClaimIn, session: Session = Depends(get_session)) -> dict:
    if _reconnected["check"] and login_check.check_after_reconnect(session):
        _reconnected["check"] = False
    job = jobs.claim(session, body.kinds, body.claim_token)
    session.commit()
    if job is None:
        _last_seen.pop("working", None)
        return {"job": None}
    _last_seen["working"] = time.time()
    owner = session.get(models.User, job.owner_id)
    return {
        "job": {
            "id": job.id,
            "kind": job.kind,
            "bundle_id": job.bundle_id,
            "payload": jobs.loads(job.payload),
            "aside_profile": owner.aside_profile if owner else "",
        }
    }


@router.post("/agent/jobs/{job_id}/result", dependencies=[Depends(require_agent)])
def result(job_id: int, body: ResultIn, session: Session = Depends(get_session)) -> dict:
    if body.status not in jobs.RESULT_STATUSES:
        raise HTTPException(400, "status는 done, failed, needs_check 중 하나예요")
    job = session.get(models.Job, job_id)
    if job is None:
        raise HTTPException(404, "작업이 없어요")
    accepted = jobs.finish(session, job, body.status, body.result, body.message)
    session.commit()
    _last_seen.pop("working", None)
    return {"accepted": accepted, "status": job.status}


@router.post("/agent/jobs/{job_id}/alive", dependencies=[Depends(require_agent)])
def alive(job_id: int, session: Session = Depends(get_session)) -> dict:
    """연결기가 작업하는 동안 1분마다 보내는 '아직 하는 중' 신호. 신호가 이어지는 동안은 '확인 필요'로 바꾸지 않는다
    (2026-12-03 사용자: 고르기 시간 제한을 없앰). 이미 끝난 작업이면 ok=false(연결기는 기록만 남긴다)."""
    job = session.get(models.Job, job_id)
    if job is None:
        raise HTTPException(404, "작업이 없어요")
    ok = jobs.alive(session, job)
    session.commit()
    if ok:
        _last_seen["working"] = time.time()
    return {"ok": ok, "status": job.status}


class WaitingIn(BaseModel):
    message: str = Field("", max_length=500)
    round: int = 1  # 이 작업의 몇 번째 기다림인가


_last_wait = {"job": 0, "round": 0}  # 마지막으로 받은 기다림(연결기는 작업을 하나씩만 한다). 서버를 다시 켜면 비지만, 많아야 한 번 더 알린다


@router.post("/agent/jobs/{job_id}/waiting", dependencies=[Depends(require_agent)])
def waiting(job_id: int, body: WaitingIn, session: Session = Depends(get_session)) -> dict:
    """작업 중에 사람을 기다리기 시작했다(예: 핀둬둬 QR 인증). 작업은 running 그대로 두고 관리자에게 알린다.
    사람이 확인해 주면 연결기가 이어서 한다(2026-12-02 사용자).
    기다림마다 한 번만 알린다. 풀린 뒤 또 막혀 새로 기다리면 연결기가 round를 하나 올려 보내고(고르기, 2026-12-31),
    대답을 잃어 같은 것을 다시 보내면 round가 같으므로 알리지 않는다."""
    job = session.get(models.Job, job_id)
    if job is None:
        raise HTTPException(404, "작업이 없어요")
    if job.status != "running":
        return {"ok": False, "status": job.status}
    if body.round > 1:
        new = _last_wait != {"job": job.id, "round": body.round}
    else:
        new = not job.message
    _last_wait.update(job=job.id, round=body.round)
    job.message = body.message[:500] or "사람의 확인을 기다리는 중이에요."
    jobs.alive(session, job)
    if new:
        from app import notify

        # 핀둬둬 확인은 QR을 휴대폰에서 보는 화면(app/agent/qr_login.py)으로 보낸다
        url = "/pdd-login" if job.kind.startswith("pdd_") else "/"
        notify.notify_admins(session, "확인이 필요한 작업이 있어요", job.message[:150], url)
    session.commit()
    _last_seen["working"] = time.time()
    return {"ok": True, "status": job.status}


@router.get("/jobs")
def list_jobs(
    kind: str | None = None,
    bundle_id: int | None = None,
    user: models.User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    jobs.mark_stale(session)
    session.commit()
    query = select(models.Job).where(models.Job.owner_id == user.id)
    if kind:
        query = query.where(models.Job.kind == kind)
    else:
        query = query.where(models.Job.kind.notin_(login_check.KINDS))  # 30분마다 도는 확인은 목록을 덮지 않게 뺀다
    if bundle_id is not None:
        query = query.where(models.Job.bundle_id == bundle_id)
    rows = session.scalars(query.order_by(models.Job.id.desc()).limit(20)).all()
    return {"jobs": [jobs.job_out(j) for j in rows], "agent": agent_state(), "has_profile": bool(user.aside_profile)}


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: int, user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    job = session.get(models.Job, job_id)
    if job is None or job.owner_id != user.id:
        raise HTTPException(404, "작업이 없어요")
    if not jobs.cancel(session, job):
        raise HTTPException(409, "이미 시작했거나 끝난 작업은 멈출 수 없어요")
    session.commit()
    return jobs.job_out(job)


@router.get("/login-check")
def login_check_state(_admin: models.User = Depends(require_admin), session: Session = Depends(get_session)) -> dict:
    return {"states": login_check.states(session), "minutes": get_settings().login_check_minutes}


@router.post("/login-check")
def login_check_now(_admin: models.User = Depends(require_admin), session: Session = Depends(get_session)) -> dict:
    queued = login_check.enqueue_all(session, force=True)
    session.commit()
    return {"queued": queued}
