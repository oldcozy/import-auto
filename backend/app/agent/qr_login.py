"""핀둬둬 로그인 QR을 휴대폰에서 보고 승인하기(공용, 2026-12-31).

핀둬둬 로그인이 풀리거나 QR 확인이 나오면, 연결기가 노트북 화면의 QR만 찍어 여기로 보내고 사람이 /pdd-login에서 본다.
본인이 핀둬둬 앱으로 승인하는 정식 로그인이다. 문자 인증·퍼즐은 여기서 하지 않고 관리자에게만 '노트북 Aside에서 직접'이라고 알린다.

화면(로그인한 계정)
- GET  /api/pdd-login         → 지금 상태(state: idle / loading / qr / expired / ok / manual / failed)와 남은 시간
- GET  /api/pdd-login/image   → QR 그림(보일 것이 없으면 404)
- POST /api/pdd-login         → [QR 보기]: pdd_qr_login 작업을 줄 세운다. 고르기가 QR을 기다리는 중이면 그 QR을 다시 받는다
보통 계정(어머니, 2026-12-31 사용자 결정. 이슈 #81)은 위 셋을 자기 Aside 프로필에만 쓴다
- 남의 프로필에서 도는 작업은 없는 것으로 보인다(상태 idle, 그림 404). 관리자용 글(message, home, 무슨 화면인지)은 보내지 않는다.
- [QR 보기]는 자기 프로필의 핀둬둬가 막혔거나(login_check.lost) 자기 프로필에서 이미 QR을 기다릴 때만 된다.
- 보통 계정이 누른 작업이 QR을 못 보이고 끝나면 작업마다 한 번 관리자에게 알린다. 알림이 정말 나갔을 때만 told=true.
  누른 표시(by_user)와 알림 표시(told)는 job.payload에 둔다. 서버를 다시 켜도 이어진다.
연결기(scripts/pdd_jobs.py QrRelay)
- POST /api/agent/pdd-login/{job_id} {state, expired, by_hand, left, image, qr_id} → {ok, resend, watching}
  진행 중(running)인 pdd_qr_login·pdd_pick 작업만 받는다. resend=true면 그림을 다시 보내 달라는 뜻
  watching: 그 QR을 볼 수 있는 사람이 WATCH_SECONDS 안에 화면을 읽었거나 [QR 보기]를 눌렀는가. 거짓이면 연결기가 새로 고치지 않는다
  qr_id는 연결기가 QR마다 아무렇게나 지은 이름이다(QR 내용과 상관없다). 이름이 같으면 그림을 다시 받아도 그림 번호를 올리지 않는다

QR 다루기(로그인 권한과 같다)
- 이 프로세스의 메모리(_slot)에만 둔다. 서버 프로세스는 하나다. DB·파일·작업 결과·기록에 넣지 않는다.
- 진짜 QR은 60초쯤만 산다(2026-12-31 실제). 그림 번호가 바뀐 때부터 IMAGE_SECONDS가 지나면 지우고 더 내주지 않는다. 같은 QR을 다시 받아도 늘어나지 않는다.
- 로그인됨·만료 표시·작업 끝남이면 바로 지운다.
- 모든 응답은 Cache-Control: no-store.
"""

import base64
import binascii
import json
import re
import threading
import time
from dataclasses import dataclass
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import false, select
from sqlalchemy.orm import Session

from app import models, notify
from app.agent import jobs, login_check
from app.agent.routes import agent_state, require_agent
from app.auth import current_user
from app.db import get_session
from app.pdd import imports, pick, wish

KIND = "pdd_qr_login"
WATCHED = (KIND, pick.PICK_KIND)  # QR을 보낼 수 있는 작업(고르기는 QR 확인을 기다리는 동안)
PAGE = "/pdd-login"
IMAGE_SECONDS = 55  # 그림 하나를 쓸 수 있는 시간. 진짜 QR은 60초쯤 산다
NEWS_SECONDS = 120  # 연결기 소식이 이만큼 끊기면 새 그림을 기다린다고 하지 않는다
WATCH_SECONDS = 120  # 화면을 마지막으로 읽은 뒤 이만큼은 보는 중이다(저장하고 핀둬둬 앱에 다녀오는 동안 화면은 묻지 않는다)
IMAGE_MAX = 300 * 1024
SHOW_RESULT_MINUTES = 10  # 끝난 작업의 결과를 화면에 보이는 시간
MANUAL = {"chooser": "로그인 방법 고르기", "sms": "문자 인증", "puzzle": "퍼즐 맞추기", "password": "비밀번호", "unknown": ""}  # 사람이 노트북에서 할 것
TELL = {"sms": "을 열고 'Sign in with QR code'를 눌러 QR을 띄워 주세요", "puzzle": "을 열어 직접 풀어 주세요"}  # 알림을 보내는 것
HOMES = ("https://mobile.pinduoduo.com", "https://mobile.yangkeduo.com")  # 연결기가 알려 주는 핀둬둬 주소. 이것과 똑같을 때만 쓴다
SEEN = ("qr", *MANUAL)
# 왜 그렇게 봤는지: 작업 결과에는 이 이름들만 남긴다(연결기 scripts/pdd_jobs.py가 보내는 값과 같게)
WHY = {"home": HOMES,
       "qr_by": ("named", "only", "many", "none"),                         # QR을 무엇으로 찾았나
       # QR이 만료됐다고 본 까닭(failed: 한 번도 못 불러옴, expired: 그림이 나온 뒤 시간이 지남, unwatched: 보는 사람이 없어 새로 고치지 않음)
       "expiry": ("words", "failed", "expired", "unwatched", "unsure"),
       "puzzle_by": ("words", "iframe", "captcha_class", "slider_class"),  # 퍼즐로 정한 까닭
       "tab": ("existing", "opened"),                                      # 사람이 연 탭 / 연결기가 연 탭
       "switch": ("pressed", "not_found", "many", "error"),                # QR로 바꾸는 단추를 눌렀는가
       "hold": ("ok", "start_failed", "died", "timeout", "call_error", "tab_gone"),  # 연 탭을 끝까지 붙잡았는가
       "hold_first": ("start_failed", "died", "timeout", "call_error"),    # 세션을 한 번 더 켰으면 첫 번째가 안 된 까닭
       "qr_holds": ("url", "app_link", "other", "unread")}                 # QR에 든 것의 종류. 든 글은 연결기도 모른다
HOST = re.compile(r"^(?=.{4,60}$)([a-z0-9]([a-z0-9-]{0,28}[a-z0-9])?\.)+[a-z]{2,10}$")  # qr_holds가 url일 때만 남기는 도메인(qr_host)
STATES = (*SEEN, "loading", "checking", "ok", "closed")
NO_STORE = {"Cache-Control": "no-store"}


def _no_store(response: Response) -> None:
    response.headers.update(NO_STORE)


router = APIRouter(prefix="/api", dependencies=[Depends(_no_store)])


# ---------------------------------------------------------------- 메모리에 든 QR


@dataclass
class Slot:
    job_id: int
    state: str = "loading"
    expired: bool = False
    by_hand: bool = False   # 만료됐는데 연결기가 새로 고칠 수 없다(3번을 다 썼거나 단추를 못 찾음)
    image: bytes = b""
    media_type: str = ""
    image_no: int = 0       # 다른 QR이 올 때마다 1씩(화면이 새 그림인지 아는 값)
    qr_id: str = ""         # image_no의 QR에 연결기가 붙인 이름
    wipe_at: float = 0      # image_no의 그림을 쓸 수 있는 끝 시각. 이때 지운다
    heard_at: float = 0     # 연결기 소식을 마지막으로 들은 때(사람이 [QR 보기]를 다시 눌러도 다시 잰다)
    until: float = 0        # 연결기가 기다리는 끝 시각
    watched: bool = False   # 지우는 타이머가 돌고 있는가
    resend: bool = False    # 그림을 다시 달라고 함(지운 뒤 QR이 다시 보임, 사람이 [QR 보기]를 다시 누름)
    home: str = ""          # 사람이 노트북에서 열 핀둬둬 주소(HOMES 중 하나. 모르면 빈 글자)

    def __repr__(self) -> str:  # 기록에 그림이 섞이지 않게
        return f"Slot(job_id={self.job_id}, state={self.state!r}, image_no={self.image_no})"


_slot: Slot | None = None
_seen: dict[int, float] = {}  # 작업마다, 볼 수 있는 사람이 화면을 마지막으로 읽은 때
_lock = threading.Lock()  # 화면·연결기 요청과 지우는 타이머가 다른 스레드에서 온다


def _now() -> float:
    """남은 시간을 재는 시계(테스트에서 바꿔 끼운다)."""
    return time.monotonic()


def clear() -> None:
    """자리를 비운다. 타이머가 자리를 붙들고 있어도 그림은 바로 사라지게 먼저 지운다."""
    global _slot
    with _lock:
        if _slot is not None:
            _slot.image = b""
        _slot = None


def _saw(job_id: int) -> None:
    """볼 수 있는 사람이 이 작업의 화면을 읽었다. 오래된 것은 여기서 버린다."""
    now = _now()
    with _lock:
        for old in [i for i, at in _seen.items() if now - at > WATCH_SECONDS]:
            del _seen[old]
        _seen[job_id] = now


def _watching(job_id: int) -> bool:
    at = _seen.get(job_id)
    return at is not None and _now() - at <= WATCH_SECONDS


def _wipe(slot: Slot) -> None:
    """쓸 수 있는 시간이 지난 그림을 지운다. 그새 새 그림이 왔으면 그대로 둔다."""
    with _lock:
        if _now() >= slot.wipe_at:
            slot.image = b""


def _watch(slot: Slot) -> None:
    """아무도 보지 않아도 지워지게 타이머를 건다. 울렸을 때 아직 때가 아니면 남은 만큼 다시 건다. 그림이 있는 동안 하나만 돈다."""
    def ring() -> None:
        _wipe(slot)
        with _lock:
            again = slot.watched = bool(slot.image)
        if again:
            _watch(slot)

    timer = threading.Timer(max(0.01, slot.wipe_at - _now()), ring)
    timer.daemon = True
    timer.start()


def _live(session: Session) -> Slot | None:
    """진행 중인 작업의 QR 자리. 작업이 끝났으면 지우고 None, 시간이 지난 그림은 지운다."""
    slot = _slot
    if slot is None:
        return None
    job = session.get(models.Job, slot.job_id)
    if job is None or job.status != "running":
        clear()
        return None
    if slot.image:
        _wipe(slot)
    return slot


# ---------------------------------------------------------------- 연결기


class ReportIn(BaseModel):
    state: str = Field(max_length=20)
    expired: bool = False
    by_hand: bool = False
    left: int = 0
    home: object = ""  # 모르는 값이면 버린다. 이것 때문에 거절하지 않는다
    qr_id: str = Field("", max_length=40)
    image: str = ""  # base64. 크기는 아래에서 본다(검사 오류 응답에 그림이 되돌아가지 않게)


def _home(value: object) -> str:
    return value if isinstance(value, str) and value in HOMES else ""


def _decode(text: str) -> tuple[bytes, str]:
    if len(text) > IMAGE_MAX * 4 // 3 + 4:
        raise HTTPException(413, "그림이 너무 커요", headers=NO_STORE)
    try:
        data = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(400, "그림을 읽지 못했어요", headers=NO_STORE) from None
    if len(data) > IMAGE_MAX:
        raise HTTPException(413, "그림이 너무 커요", headers=NO_STORE)
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return data, "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return data, "image/jpeg"
    raise HTTPException(400, "PNG나 JPEG 그림이 아니에요", headers=NO_STORE)


@router.post("/agent/pdd-login/{job_id}", dependencies=[Depends(require_agent)])
def report(job_id: int, body: ReportIn, session: Session = Depends(get_session)) -> dict:
    global _slot
    job = session.get(models.Job, job_id)
    if job is None:
        raise HTTPException(404, "작업이 없어요")
    if job.kind not in WATCHED or job.status != "running":
        raise HTTPException(409, "QR을 받을 수 있는 작업이 아니에요")
    if body.state not in STATES:
        raise HTTPException(400, "모르는 상태예요")
    showing = body.state == "qr" and not body.expired
    image, media_type = _decode(body.image) if showing and body.image else (b"", "")
    if body.state == "closed":
        clear()
        return {"ok": True, "resend": False, "watching": _watching(job_id)}
    with _lock:
        slot = _slot
        if slot is None or slot.job_id != job_id:
            if slot is not None:
                slot.image = b""
            slot = _slot = Slot(job_id, resend=True)  # 처음이거나 서버를 다시 켰다: 그림을 다시 받는다
        slot.state, slot.expired, slot.by_hand = body.state, body.expired, body.by_hand
        slot.heard_at = _now()
        slot.until = slot.heard_at + max(0, min(body.left, 600))
        slot.home = _home(body.home)
        if image:
            if not body.qr_id or body.qr_id != slot.qr_id:  # 이름이 없으면(옛 연결기) 받을 때마다 새 그림으로 본다
                slot.image_no += 1
                slot.wipe_at = _now() + IMAGE_SECONDS
            slot.qr_id = body.qr_id
            slot.resend = False
            if _now() < slot.wipe_at:  # 시간이 지난 QR은 다시 받아도 두지 않는다
                slot.image, slot.media_type = image, media_type
                if not slot.watched:
                    slot.watched = True
                    _watch(slot)
        elif not showing:
            slot.image = b""
            slot.resend = True  # 같은 QR로 돌아오면 연결기는 '이미 보냄'으로 알고 있으므로 다시 달라고 한다
        resend = showing and slot.resend
    # 고르기는 기다리기 시작할 때 이미 알렸다
    if job.kind == KIND and body.state in TELL and "told" not in jobs.loads(job.payload):
        _tell_admins(session, job, body.state, slot.home)
        session.commit()
    return {"ok": True, "resend": resend, "watching": _watching(job_id)}


def _mark(session: Session, job: models.Job, **marks: bool) -> None:
    """작업에 표시를 더한다. 알림을 보내는 몇 초 사이에 다른 요청이 적은 표시를 덮지 않게 다시 읽고 적는다."""
    session.flush()
    jobs._lock(session)
    session.refresh(job)
    job.payload = json.dumps({**jobs.loads(job.payload), **marks}, ensure_ascii=False)


def _tell_admins(session: Session, job: models.Job, seen: str, home: str) -> None:
    """QR 대신 다른 화면이 나왔거나 QR을 못 보였다고 관리자에게 알리고, 정말 나갔는지 작업에 적는다."""
    where = f"노트북 Aside에서 핀둬둬 로그인 화면{f'({home})' if home else ''}"
    if seen in TELL:
        body = f"{MANUAL[seen]} 화면이 나왔어요. {where}{TELL[seen]}"
    else:
        body = f"{f'{MANUAL[seen]} 화면이 나왔어요' if MANUAL.get(seen) else 'QR을 보여 주지 못했어요'}. {where}을 확인해 주세요"
    sent = notify.notify_admins(session, "핀둬둬 로그인은 직접 해 주세요", body, PAGE)
    _mark(session, job, told=sent > 0)


# ---------------------------------------------------------------- 로그인된 뒤 멈춘 일 다시 하기

RESUME_WITHIN = timedelta(hours=1)
RESUME_LABELS = {imports.KIND: "가져오기", wish.KIND: "찜 확인", pick.PICK_KIND: "고르기"}  # 읽기만 하는 작업


def _stopped_by_login(session: Session, profile: str) -> models.Job | None:
    """같은 Aside 프로필에서 한 시간 안에 로그인·보안 확인 때문에 멈춘 마지막 작업."""
    rows = session.scalars(
        select(models.Job).join(models.User, models.User.id == models.Job.owner_id)
        .where(models.User.aside_profile == profile, models.Job.kind.in_(RESUME_LABELS), models.Job.status == "failed",
               models.Job.finished_at >= jobs.now() - RESUME_WITHIN)
        .order_by(models.Job.finished_at.desc(), models.Job.id.desc()))
    return next((j for j in rows if jobs.loads(j.result).get("stage") in login_check.BAD), None)


def _resume_payload(session: Session, owner: models.User, job: models.Job) -> dict | None:
    """멈춘 작업을 다시 할 때의 payload. 더 할 것이 없으면 None."""
    payload = jobs.loads(job.payload)
    if job.kind == imports.KIND:
        return {**payload, "known": imports.known_orders(session, owner)}
    if job.kind == wish.KIND:
        ids = [i for i in payload.get("candidate_ids") or [] if isinstance(i, int)]
        rows = session.scalars(select(models.Candidate.id).where(
            models.Candidate.id.in_(ids), models.Candidate.owner_id == owner.id, models.Candidate.status == "new"))
        left = set(rows)
        return {**payload, "candidate_ids": [i for i in ids if i in left]} if left else None
    # 고르기: 멈추기 전에 고른 것은 목록에 남아 있다. 모자란 수만, 이미 고른 상품은 빼고 이어서 고른다
    latest = session.scalar(select(models.PickRequest).where(models.PickRequest.owner_id == owner.id)
                            .order_by(models.PickRequest.id.desc()).limit(1))
    if latest is None or latest.job_id != job.id:
        return None  # 그 뒤에 새로 고르기나 장바구니 불러오기를 했다
    kept = [c.goods_id for c in latest.candidates]
    count = payload.get("max_count") if isinstance(payload.get("max_count"), int) else latest.max_count
    done = jobs.loads(job.result).get("kept")
    count -= done if isinstance(done, int) else 0
    if count < 1:
        return None
    exclude = payload.get("exclude_goods_ids") if isinstance(payload.get("exclude_goods_ids"), list) else []
    return {**payload, "max_count": count, "exclude_goods_ids": list(dict.fromkeys([*exclude, *kept]))}


def resume_stopped(session: Session, profile: str) -> models.Job | None:
    """로그인 때문에 멈춘 마지막 일 하나를 다시 줄 세운다. 그 뒤에 같은 일이 끝났거나 진행 중이면 하지 않는다."""
    job = _stopped_by_login(session, profile) if profile else None
    owner = session.get(models.User, job.owner_id) if job else None
    if job is None or owner is None or not owner.active:
        return None
    again = session.scalar(select(models.Job.id).where(
        models.Job.owner_id == owner.id, models.Job.kind == job.kind,
        models.Job.status.in_(jobs.ACTIVE) | ((models.Job.status == "done") & (models.Job.id > job.id))).limit(1))
    if again is not None:
        return None
    payload = _resume_payload(session, owner, job)
    if payload is None:
        return None
    new = jobs.enqueue(session, owner, job.kind, payload)
    if job.kind == pick.PICK_KIND:  # 결과를 같은 고르기 목록에 넣는다
        for request in session.scalars(select(models.PickRequest).where(models.PickRequest.job_id == job.id)):
            request.job_id = new.id
        session.flush()
    return new


def handle_result(session: Session, job: models.Job, status: str, result: dict) -> None:
    clear()
    # 연결기가 보낸 것 중 정해진 값만 남긴다(QR이나 화면 글이 DB에 들어가지 않게)
    seen = result.get("seen") if result.get("seen") in SEEN else ""
    state = result.get("state") if result.get("state") in ("ok", "expired", "timeout", "not_confirmed", "error") else ""
    count = result.get("refreshes")
    kept = {"stage": "qr_login", "state": state, "seen": seen, "refreshes": count if isinstance(count, int) else 0}
    kept.update({key: result[key] for key, names in WHY.items() if isinstance(result.get(key), str) and result[key] in names})
    if isinstance(result.get("qr_too"), bool):  # 퍼즐로 봤을 때 QR도 보였는가
        kept["qr_too"] = result["qr_too"]
    host = result.get("qr_host")
    if kept.get("qr_holds") == "url" and isinstance(host, str) and HOST.fullmatch(host):
        kept["qr_host"] = host
    if status == "done" and state == "ok":
        owner = session.get(models.User, job.owner_id)
        again = resume_stopped(session, owner.aside_profile if owner else "")
        if again is not None:
            kept["resumed"] = again.kind
    job.result = json.dumps(kept, ensure_ascii=False)
    marks = jobs.loads(job.payload)
    if status == "needs_check":
        _mark(session, job, told=True)  # 결과 모름은 jobs.py가 바로 뒤에 관리자에게 알린다
    elif marks.get("by_user") and not marks.get("told") and _ended_as(kept) in ("manual", "failed") and state != "not_confirmed":
        _tell_admins(session, job, seen, _home(kept.get("home")))


jobs.on_result(KIND, handle_result)


# ---------------------------------------------------------------- 화면


def _is_on(session: Session, job_id: int, profile: str) -> bool:
    """그 작업이 이 Aside 프로필에서 도는가."""
    job = session.get(models.Job, job_id)
    owner = session.get(models.User, job.owner_id) if job else None
    return bool(profile) and owner is not None and owner.aside_profile == profile


def _slot_for(session: Session, user: models.User) -> Slot | None:
    """이 사람이 봐도 되는 QR 자리. 관리자는 모두, 보통 계정은 자기 프로필의 것만."""
    slot = _live(session)
    return slot if slot is not None and (user.is_admin or _is_on(session, slot.job_id, user.aside_profile)) else None


def _jobs_for(user: models.User):
    """이 사람이 봐도 되는 QR 작업."""
    query = select(models.Job).where(models.Job.kind == KIND)
    if user.is_admin:
        return query
    if not user.aside_profile:
        return query.where(false())
    return query.join(models.User, models.User.id == models.Job.owner_id).where(models.User.aside_profile == user.aside_profile)


def _active_job(session: Session, user: models.User) -> models.Job | None:
    return session.scalar(_jobs_for(user).where(models.Job.status.in_(jobs.ACTIVE)).order_by(models.Job.id).limit(1))


def _blocked(session: Session, user: models.User) -> bool:
    return bool(user.aside_profile) and login_check.lost(session, user, "pdd") is not None


def _ended_as(result: dict) -> str:
    """끝난 작업을 화면에 보일 상태."""
    state, seen = result.get("state"), result.get("seen") or ""
    if state == "ok":
        return "ok"
    if state in ("expired", "timeout") and seen in ("", "qr") and result.get("expiry") == "failed":
        return "failed"  # 만료가 아니라 못 불러온 것이다. 연결기가 적은 말을 그대로 보인다
    if state == "expired" or (state == "timeout" and seen == "qr"):
        return "expired"
    return "manual" if seen in MANUAL else "failed"


def _look(session: Session, user: models.User) -> tuple[dict, models.Job | None]:
    """지금 상태와 그것을 정한 작업."""
    out = {"state": "idle", "seen": "", "image_no": 0, "image_id": "", "image_left": 0, "left": 0, "queued": False, "for_pick": False,
           "by_hand": False, "resumed": "", "message": "", "home": "", "agent_online": agent_state()["online"]}
    slot, active = _slot_for(session, user), _active_job(session, user)
    if slot is not None and not (slot.state == "ok" and active is not None):
        job = session.get(models.Job, slot.job_id)
        out["for_pick"] = active is None or active.id != slot.job_id
        out["left"] = max(0, int(slot.until - _now()))
        out["home"] = slot.home
        if slot.state in MANUAL:
            return {**out, "state": "manual", "seen": slot.state}, job
        if slot.state == "ok":
            return {**out, "state": "ok", "left": 0}, job
        if slot.state != "qr":
            return {**out, "state": "loading"}, job
        out["seen"] = "qr"
        if slot.image:
            return {**out, "state": "qr", "image_no": slot.image_no, "image_id": f"{slot.job_id}-{slot.image_no}",
                    "image_left": max(0, int(min(slot.wipe_at, slot.until) - _now()))}, job
        if slot.expired and slot.by_hand:
            return {**out, "state": "expired", "by_hand": True}, job
        if not slot.image_no:
            return {**out, "state": "loading"}, job
        # 앞의 그림은 시간이 지났다. 연결기가 새로 고치는 동안은 그림 없는 qr(새 그림을 기다리는 중)이다
        over = not out["left"] or _now() - slot.heard_at > NEWS_SECONDS
        return {**out, "state": "expired" if over else "qr"}, job
    if active is not None:
        return {**out, "state": "loading", "queued": active.status == "queued"}, active
    job = session.scalar(_jobs_for(user).where(
        models.Job.status.in_(jobs.RESULT_STATUSES),
        models.Job.finished_at >= jobs.now() - timedelta(minutes=SHOW_RESULT_MINUTES)).order_by(models.Job.id.desc()).limit(1))
    if job is None:
        return out, None
    result = jobs.loads(job.result)
    out.update(state=_ended_as(result), seen=result.get("seen") or "", message=job.message, home=_home(result.get("home")))
    if out["state"] == "ok":
        out["resumed"] = RESUME_LABELS.get(result.get("resumed"), "")
    return out, job


def _view(session: Session, user: models.User) -> dict:
    """관리자는 있는 그대로. 보통 계정에게는 관리자용 글을 빼고, can_start(누를 수 있는가), told(관리자에게 알렸는가)를 더한다."""
    out, job = _look(session, user)
    live = job is not None and job.status in jobs.ACTIVE
    if live:
        _saw(job.id)
    if user.is_admin:
        return out
    blocked = _blocked(session, user)
    if job is not None and not live and (out["state"] == "ok") == blocked:
        out.update(state="idle", resumed="")  # 로그인된 뒤 또 풀렸거나, 못 한 뒤 다른 길로 로그인됐다: 옛 결과를 보이지 않는다
        job = None
    if out["state"] == "expired" and out["by_hand"]:
        out["state"] = "manual"  # 노트북에서만 새로 고칠 수 있다
    told = job is not None and (jobs.loads(job.payload).get("told") is True or (job.kind != KIND and bool(job.message)))
    unsure = out["state"] == "failed" and jobs.loads(job.result).get("state") == "not_confirmed"
    return {**out, "seen": "qr" if out["state"] == "qr" else "", "by_hand": False, "message": "", "home": "",
            "can_start": live or blocked, "told": told, "unsure": unsure}


def _target(session: Session, admin: models.User) -> models.User | None:
    """어느 계정의 Aside 프로필에서 로그인할지: 로그인 때문에 멈춘 일이 있는 계정 → 정기 확인에서 풀린 계정 → 관리자 → 처음 계정."""
    users = session.scalars(select(models.User).where(models.User.active.is_(True), models.User.aside_profile != "")
                            .order_by(models.User.id)).all()
    stopped = [(job, u) for u in users if (job := _stopped_by_login(session, u.aside_profile))]
    if stopped:
        return max(stopped, key=lambda pair: pair[0].id)[1]
    states = login_check.states(session)
    bad = [u for u in users if states.get(u.username, {}).get("pdd") in login_check.BAD]
    own = [u for u in users if u.id == admin.id]
    return next(iter([*bad, *own, *users]), None)


@router.get("/pdd-login")
def state(user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    jobs.mark_stale(session)
    session.commit()
    return _view(session, user)


def _own_target(session: Session, user: models.User) -> models.User:
    """보통 계정은 자기 프로필에서만, 핀둬둬가 막혔을 때만 새로 시작한다. 안 되면 쉬운 말로 거절한다."""
    if not user.aside_profile:
        raise HTTPException(400, "아직 로그인할 준비가 안 됐어요. 아들에게 말해 주세요.", headers=NO_STORE)
    if not _blocked(session, user):
        raise HTTPException(400, "지금은 핀둬둬 로그인을 하지 않아도 돼요.", headers=NO_STORE)
    others = session.scalar(select(models.Job.id).where(models.Job.kind == KIND, models.Job.status.in_(jobs.ACTIVE)).limit(1))
    slot = _live(session)
    if others is not None or (slot is not None and slot.state != "ok"):  # 자기 프로필의 것이면 여기까지 오지 않는다
        raise HTTPException(400, "지금 다른 로그인을 하는 중이에요. 몇 분 뒤에 다시 눌러 주세요.", headers=NO_STORE)
    return user


@router.post("/pdd-login")
def start(user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    """[QR 보기]. 이미 QR 작업이 돌거나 고르기가 확인을 기다리는 중이면 새로 만들지 않고 그림만 다시 받는다."""
    jobs.mark_stale(session)
    slot, active = _slot_for(session, user), _active_job(session, user)
    if slot is not None and (slot.state != "ok" or not user.is_admin):
        with _lock:
            slot.resend = slot.resend or not slot.image
            slot.heard_at = _now()
    elif active is None:
        target = _target(session, user) if user.is_admin else _own_target(session, user)
        if target is None:
            raise HTTPException(400, "Aside 프로필이 정해진 계정이 없어요", headers=NO_STORE)
        active = jobs.enqueue(session, target, KIND, {})
    if active is not None and not user.is_admin:
        _mark(session, active, by_user=True)
    session.commit()
    return _view(session, user)


@router.get("/pdd-login/image")
def image(user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> Response:
    slot = _slot_for(session, user)
    data = slot.image if slot is not None else b""
    if slot is None or not data:
        raise HTTPException(404, "보여 줄 QR이 없어요", headers=NO_STORE)
    return Response(data, media_type=slot.media_type, headers={**NO_STORE, "X-Content-Type-Options": "nosniff"})
