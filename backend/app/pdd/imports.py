"""핀둬둬에서 가져오기(pdd_import). 계약은 docs/tasks/pdd-import.md.

화면
- GET  /api/pdd/import  → 최근 가져오기 작업, 연결기·프로필 상태, 막는 이유
- POST /api/pdd/import  → 작업을 만든다. 진행 중이면 그 작업을 돌려준다(공용 jobs.enqueue 중복 합치기)

읽는 범위(2026-11-29 사용자, docs/tasks/pdd-import.md '전체 가져오기와 이어 읽기')
- 계정마다 처음 한 번은 '내 주문' 전체(mode=full)를 읽는다. 한 작업에 page_size건씩 읽고, 결과의 last_order_no부터
  다음 작업이 이어 읽는다(서버가 줄 세움). 목록 끝까지 읽은 작업(reached_end)이 있으면 전체 가져오기가 끝난 것이다.
  이 기록은 jobs 표(payload.mode, result.reached_end)로 알아낸다. DB 칸을 따로 두지 않는다.
- 그 뒤(mode=update)는 목록 맨 위부터 새 주문과 배송이 안 끝난 주문만 읽는다. 배송이 끝난 주문은 다시 읽지 않고,
  배송이 안 끝난 가장 오래된 주문(stop_after)을 지나면 멈춘다. 자동 일정(하루 3번)도 같다.
- 영문 이름·품목(영문상품명·품목번호)은 가져오기에서 채우지 않는다. 가져오기가 끝나면 asap_match(이미 신청한 주문 찾기)를
  먼저 줄 세우고, 그 뒤에 pdd_fill(fill.py)이 찾기에서 못 찾은 주문의 물건만 채운다(오래된 주문은 대부분 이미 받은 것).
연결기
- POST /api/agent/pdd/import/{job_id} {orders, skipped} → 읽은 주문을 형식 검사해 구매 목록에 합치고 요약을 돌려준다.

합치기 규칙
- 같은 pdd_order_no가 있으면 새로 만들지 않고 빈 칸만 채운다. edited_fields(사람이 고친 칸)는 절대 덮어쓰지 않는다.
- 트래킹 번호: 비어 있으면 채운다. 이미 다른 값이 있으면 바꾸지 않고 '트래킹 번호가 달라요' 알림을 남긴다.
- 없으면 새 주문서(source=import, status=paid, purpose=personal).
- AI가 채운 영문상품명·품목번호는 ai_filled에 넣는다(사람이 확인하기 전까지 '확인 필요').
- 사람이 지운 주문(common.is_deleted)은 다시 만들지도 고치지도 않는다.
- 결제 대기·취소·환불 주문은 건너뛴다. 공동구매 모이는 중(拼单中)은 결제됨으로 본다. 상품 글은 자료일 뿐이라 글자로만 저장한다.
"""

import json
import re
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app import models, notify, schedule
from app.agent import hold, jobs, login_check
from app.agent.routes import agent_state, require_agent
from app.auth import current_user
from app.db import get_session
from app.pdd import common, fill
from app.pdd.pick import NAME_KO_MAX, goods_url, stopped

router = APIRouter()

KIND = "pdd_import"
MAX_KNOWN = 500
# 한 작업(aside exec 한 번)에 읽는 주문 수. 전체 가져오기는 Track order를 많이 열어야 해서 적게 잡는다.
PAGE_SIZE = {"full": 20, "update": 30}
MAX_PAGES = 100  # 한 번 누른 가져오기가 이어 읽는 최대 작업 수(끝없이 돌지 않게)
STOP_RUN = 5  # update에서 stop_after가 없을 때, 배송이 끝난 아는 주문이 이만큼 연달아 나오면 멈춘다
MAX_ORDERS = 300
CENT = Decimal("0.01")
ORDER_NO_RE = re.compile(r"^[0-9A-Za-z-]{6,50}$")
TRACKING_RE = re.compile(r"^[A-Za-z0-9-]{8,40}$")
NAME_EN_RE = re.compile(r"^[ -~]{1,200}$")  # 영문·숫자·기호(ASCII 글자)만
# 배송이 끝났다고 보는 상태 글. 이 주문은 Track order를 다시 읽지 않는다.
DELIVERED_RE = re.compile(r"签收|已收货|delivered", re.IGNORECASE)
TRACKING_DIFF = "트래킹 넘버가 달라요"
AI_FIELDS = ("name_en", "hs_no", "name_ko")


def load_list(text: str | None) -> list[str]:
    try:
        value = json.loads(text or "[]")
    except ValueError:
        return []
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def dump_list(values) -> str:
    return json.dumps(sorted(set(values)), ensure_ascii=False)


# ---------------------------------------------------------------- 화면 API


def import_block(user: models.User) -> str:
    """[핀둬둬에서 가져오기]를 막는 이유(어머니 말). PC가 꺼져 있어도 막지 않는다(켜지면 돈다)."""
    if not user.aside_profile:
        return common.PROFILE_MISSING
    return ""


def latest_job(session: Session, user: models.User) -> models.Job | None:
    return session.scalar(
        select(models.Job)
        .where(models.Job.owner_id == user.id, models.Job.kind == KIND)
        .order_by(models.Job.id.desc())
        .limit(1)
    )


# 운송장 자동 가져오기(docs/tasks/delivery-tracking.md): 사람이 누르지 않아도 하루 3번 채운다.
AUTO_NAME = "pdd_auto_import"
AUTO_TIMES = ["08:00", "12:30", "19:00"]


def next_auto_at(now: datetime | None = None) -> str:
    """다음 자동 가져오기 시각(서버 시각, ISO)."""
    now = (now or jobs.now()).replace(second=0, microsecond=0)
    for t in AUTO_TIMES:
        h, m = map(int, t.split(":"))
        slot = now.replace(hour=h, minute=m)
        if slot > now:
            return slot.isoformat()
    h, m = map(int, AUTO_TIMES[0].split(":"))
    return (now.replace(hour=h, minute=m) + timedelta(days=1)).isoformat()


def last_synced_at(session: Session, user: models.User) -> str | None:
    """마지막으로 가져오기를 끝낸 시각."""
    finished = session.scalar(
        select(models.Job.finished_at)
        .where(models.Job.owner_id == user.id, models.Job.kind == KIND, models.Job.status == "done")
        .order_by(models.Job.finished_at.desc())
        .limit(1)
    )
    return finished.isoformat() if finished else None


def is_delivered(order: models.Order) -> bool:
    """핀둬둬 배송이 끝난 주문(운송장이 있고 已签收 등) 또는 이미 에이셉에 신청한 묶음에 든 주문. 다시 읽지 않는다."""
    return bool(order.tracking_no and DELIVERED_RE.search(order.delivery_status or "")) or common.is_applied(order)


# 결제했고 핀둬둬 배송은 끝났는데(已签收 등) 트래킹 넘버를 끝내 못 읽은 주문(2026-11-29 실제: 9월 주문 1건).
# 에이셉에서 찾을 수 없어 '아직 안 보낸 것'에 계속 남으므로, 다시 읽어도 없고 결제 30일이 넘었으면 이 상태로 둔다.
# status가 paid가 아니라서 아직 안 보낸 것·홈 할 일·상자 넣기(asap BUNDLEABLE_ORDER_STATUSES=paid)에서 빠지고,
# 구매 목록에는 관리자에게만 '트래킹 없음, 확인 필요'로 보인다. 30일 전이면 다음 가져오기가 Track order를 다시 읽는다.
NO_TRACKING_STATUS = "no_tracking"
NO_TRACKING_DAYS = 30


def _paid_day(order: models.Order):
    day = fill.order_date(order.pdd_order_no)
    if day is None:
        when = order.approved_at or order.created_at
        day = when.date() if when else None
    return day


def mark_no_tracking(session: Session, job: models.Job) -> int:
    """이번 가져오기 작업에서 다시 읽었는데도(synced_at이 작업 시작 뒤) 트래킹이 빈 배송 완료 주문 중
    결제 30일이 넘은 것을 no_tracking으로 바꾼다. 바꾼 수."""
    started = job.claimed_at or job.created_at
    if started is None:
        return 0
    limit = jobs.now().date() - timedelta(days=NO_TRACKING_DAYS)
    rows = session.scalars(
        select(models.Order).where(
            models.Order.owner_id == job.owner_id,
            models.Order.status == "paid",
            models.Order.tracking_no == "",
            models.Order.bundle_id.is_(None),
            models.Order.synced_at >= started,
        )
    ).all()
    changed = 0
    for order in rows:
        day = _paid_day(order)
        if DELIVERED_RE.search(order.delivery_status or "") and day is not None and day < limit:
            order.status = NO_TRACKING_STATUS
            _add_note(order, "트래킹 없음, 확인 필요(배송 완료인데 핀둬둬에서 트래킹 넘버를 읽지 못함)")
            changed += 1
    session.flush()
    return changed


def _open_orders(session: Session, owner_id: int | None = None) -> list[models.Order]:
    """결제했고 핀둬둬 배송이 아직 안 끝난 주문(운송장 없음 포함)."""
    query = select(models.Order).where(models.Order.status == "paid").options(selectinload(models.Order.bundle))
    if owner_id is not None:
        query = query.where(models.Order.owner_id == owner_id)
    return [o for o in session.scalars(query) if not is_delivered(o)]


def auto_import(session: Session) -> list[int]:
    """정해진 시각에 부른다. 배송이 안 끝난 결제 주문(운송장 없음 포함)이 있는 계정만 pdd_import를 줄 세운다.
    핀둬둬 로그인이 풀린 것을 아는 계정은 이번 회차를 조용히 건너뛴다(이슈 #35).
    읽는 범위는 사람이 누를 때와 같다(import_payload). 프로필이 없는 계정은 건너뛰고, 이미 진행 중이면 새로 만들지 않는다.
    줄 세운 계정 id를 돌려준다."""
    queued = []
    for owner_id in sorted({o.owner_id for o in _open_orders(session)}):
        user = session.get(models.User, owner_id)
        if user is None or not user.active or not user.aside_profile:
            continue
        active = latest_job(session, user)
        if active is not None and active.status in jobs.ACTIVE:
            continue
        if login_check.lost(session, user, "pdd") is not None:
            continue
        jobs.enqueue(session, user, KIND, import_payload(session, user, auto=True))
        queued.append(owner_id)
    session.flush()
    return queued


schedule.register(AUTO_NAME, AUTO_TIMES, auto_import)


def full_state(session: Session, user: models.User) -> dict:
    """전체 가져오기 상태 {done, after}. jobs 표에서 알아낸다(DB 칸 없음).
    끝난(done) full 작업 중 가장 최근 것이 목록 끝까지 읽었으면 done. 아니면 그 작업이 마지막으로 읽은 주문부터 이어 읽는다."""
    rows = session.scalars(
        select(models.Job)
        .where(models.Job.owner_id == user.id, models.Job.kind == KIND, models.Job.status == "done",
               # 끝난 update 작업까지 읽지 않는다(작업 기록이 계속 쌓임). jobs.enqueue가 만드는 JSON 모양
               models.Job.payload.contains('"mode": "full"'))
        .order_by(models.Job.id.desc())
    )
    for job in rows:
        payload = jobs.loads(job.payload)
        if payload.get("mode") != "full":
            continue
        result = jobs.loads(job.result)
        if result.get("reached_end") is True:
            return {"done": True, "after": ""}
        last = result.get("last_order_no")
        if isinstance(last, str) and ORDER_NO_RE.fullmatch(last):
            return {"done": False, "after": last}
        after = payload.get("after")
        return {"done": False, "after": after if isinstance(after, str) else ""}
    return {"done": False, "after": ""}


def oldest_open_order_no(session: Session, user: models.User) -> str:
    """배송이 안 끝난 가장 오래된 주문번호(핀둬둬 주문번호는 앞 6자리가 날짜라 글자 순서가 날짜 순서다)."""
    nos = [o.pdd_order_no for o in _open_orders(session, user.id) if ORDER_NO_RE.fullmatch(o.pdd_order_no or "")]
    return min(nos) if nos else ""


def import_payload(session: Session, user: models.User, auto: bool = False) -> dict:
    """첫 작업 payload. 전체 가져오기가 안 끝났으면 full(이어 읽을 위치부터), 끝났으면 update."""
    full = full_state(session, user)
    mode = "update" if full["done"] else "full"
    return {
        "mode": mode,
        "after": full["after"] if mode == "full" else "",
        "stop_after": oldest_open_order_no(session, user) if mode == "update" else "",
        "stop_run": STOP_RUN,
        "page": 1,
        "page_size": PAGE_SIZE[mode],
        "known": known_orders(session, user),
        "auto": auto,
        "totals": {"created": 0, "filled": 0, "tracking_new": 0},
    }


def import_state(session: Session, user: models.User) -> dict:
    job = latest_job(session, user)
    agent = agent_state()
    payload = jobs.loads(job.payload) if job else {}
    return {
        "job": common.job_view(jobs.job_out(job), user) if job else None,
        # 전체 가져오기(계정마다 처음 한 번)를 끝냈는가, 지금 작업이 몇 번째 묶음인가
        "full_done": full_state(session, user)["done"],
        "mode": payload.get("mode") or "",
        "page": payload.get("page") if isinstance(payload.get("page"), int) else 1,
        "last_synced_at": last_synced_at(session, user),
        "next_auto_at": next_auto_at(),
        "auto_times": AUTO_TIMES,
        "agent_online": agent["online"],
        "has_aside_profile": bool(user.aside_profile),
        "is_admin": bool(user.is_admin),
        "block": import_block(user),
        **({"dropped": dropped_lines(session)} if user.is_admin else {}),
        **common.agent_notice(user),
    }


def known_orders(session: Session, user: models.User) -> list[dict]:
    """이미 있는 주문번호(최근 것부터). track=false면 배송이 끝나(is_delivered) 다시 읽지 않아도 된다."""
    rows = session.scalars(
        select(models.Order)
        .where(models.Order.owner_id == user.id, models.Order.pdd_order_no != "")
        .options(selectinload(models.Order.bundle))
        .order_by(models.Order.pdd_order_no.desc())
        .limit(MAX_KNOWN)
    ).all()
    # 배송 완료인데 트래킹이 빈 주문은 track=true(다시 읽음). 끝내 못 읽어 no_tracking이 된 주문은 더 읽지 않는다.
    return [
        {"order_no": o.pdd_order_no,
         "track": o.status != NO_TRACKING_STATUS and not common.is_deleted(o) and not is_delivered(o)}
        for o in rows
    ]


@router.get("/pdd/import")
def get_import(user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    jobs.mark_stale(session)
    session.commit()
    return import_state(session, user)


@router.post("/pdd/import")
def start_import(user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    jobs.mark_stale(session)
    active = latest_job(session, user)
    if active is None or active.status not in jobs.ACTIVE:
        if not user.aside_profile:
            common.notify_admins_once(session, "자동 도우미 프로필이 없어요", f"{user.display_name or user.username} 계정")
            session.commit()
            raise HTTPException(400, common.PROFILE_MISSING_SENT)
        jobs.enqueue(session, user, KIND, import_payload(session, user))
    else:
        hold.by_person(active)
    session.commit()
    return import_state(session, user)


# ---------------------------------------------------------------- 형식 검사


def _text(value: object, limit: int) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


def _money(value: object) -> Decimal | None:
    """0보다 큰 돈. 아니면 None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        value = value.replace("¥", "").replace("￥", "").replace(",", "").strip()
    try:
        d = Decimal(str(value)).quantize(CENT)
    except (InvalidOperation, ValueError):
        return None
    return d if Decimal("0") < d < Decimal("1000000") else None


def _tracking(value: object) -> str:
    text = re.sub(r"\s+", "", value) if isinstance(value, str) else ""
    return text if TRACKING_RE.fullmatch(text) else ""


def _image(value: object) -> str:
    text = _text(value, 500)
    return text if text.startswith("https://") else ""


def split_option(option: str) -> tuple[str, str]:
    """옵션 글을 (색상, 사이즈)로. 두 부분으로 나뉘면 나누고, 아니면 색상 칸에 통째로."""
    parts = [p.strip() for p in re.split(r"\s*(?:/|;|；|,|，)\s*", option) if p.strip()]
    if len(parts) == 2:
        clean = [re.sub(r"^(颜色|顏色|颜色分类|尺码|尺寸|규격|color|size)\s*[:：]\s*", "", p, flags=re.I) for p in parts]
        return clean[0][:100], clean[1][:100]
    return option[:100], ""


def clean_item(raw: object) -> dict | None:
    if not isinstance(raw, dict):
        return None
    price = _money(raw.get("unit_price_cny"))
    qty = raw.get("qty", 1)
    if price is None or isinstance(qty, bool) or not isinstance(qty, int) or not 1 <= qty <= 999:
        return None
    link = goods_url(raw.get("url"))
    name_en = _text(raw.get("name_en"), 200)
    hs_no = raw.get("hs_no")
    if isinstance(hs_no, str) and hs_no.strip().isdigit():
        hs_no = int(hs_no.strip())
    color, size = split_option(_text(raw.get("option"), 200))
    return {
        "title": _text(raw.get("title"), 300),
        "unit_price_cny": price,
        "qty": qty,
        "url": link[0] if link else "",
        "goods_id": link[1] if link else "",
        "image_url": _image(raw.get("image_url")),
        "color": color,
        "size": size,
        "name_en": name_en if NAME_EN_RE.fullmatch(name_en or "") else "",
        "hs_no": hs_no if isinstance(hs_no, int) and not isinstance(hs_no, bool) and 0 < hs_no < 10**9 else None,
        "hs_name": _text(raw.get("hs_name"), 100),
        "name_ko": _text(raw.get("name_ko"), NAME_KO_MAX),
    }


def clean_order(raw: object) -> tuple[dict | None, str]:
    """(검사한 주문, 건너뛴 이유). 이유: pending / cancelled / invalid."""
    if not isinstance(raw, dict):
        return None, "invalid"
    state = raw.get("state")
    # 拼单中(공동구매 모이는 중)은 결제됨(paid)으로 보내고 트래킹은 나중에 채운다. 환불·취소는 건너뛴다.
    if state in ("pending", "cancelled"):
        return None, state
    if state == "refunded":
        return None, "cancelled"
    if state != "paid":
        return None, "invalid"
    order_no = _text(raw.get("order_no"), 50)
    if not ORDER_NO_RE.fullmatch(order_no):
        return None, "invalid"
    raw_items = raw.get("items")
    if not isinstance(raw_items, list) or not 1 <= len(raw_items) <= 50:
        return None, "invalid"
    items = [clean_item(i) for i in raw_items]
    if any(i is None for i in items):
        return None, "invalid"
    return {
        "order_no": order_no,
        "items": items,
        "paid_total_cny": _money(raw.get("paid_total_cny")),
        "service_fee_cny": _money(raw.get("service_fee_cny")),
        "carrier": _text(raw.get("carrier"), 50),
        "tracking_no": _tracking(raw.get("tracking_no")),
        "delivery_status": _text(raw.get("delivery_status"), 100),
    }, ""


# ---------------------------------------------------------------- 버린 주문(관리자에게만)

# 값이 이상해 뺀 주문은 작업의 payload.dropped에 {주문번호: 까닭}으로 남긴다(result는 연결기 결과가 덮는다).
DROPPED_DAYS = 30
DROPPED_KEYS = ("dropped", "dropped_at", "dropped_told")


def drop_reason(raw: object) -> str:
    """clean_order가 invalid라고 한 까닭(관리자에게 보일 말). 버리는 기준은 clean_order·clean_item에 있다."""
    if not isinstance(raw, dict):
        return "주문 모양이 이상해요"
    if raw.get("state") != "paid":
        return "주문 상태를 모르겠어요"
    if not ORDER_NO_RE.fullmatch(_text(raw.get("order_no"), 50)):
        return "주문번호가 이상해요"
    items = raw.get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= 50:
        return "물건이 없거나 50개가 넘어요"
    for item in items:
        if clean_item(item) is None:
            if not isinstance(item, dict):
                return "물건 모양이 이상해요"
            if _money(item.get("unit_price_cny")) is None:
                return "단가가 0이거나 이상해요"
            return "수량이 1~999가 아니에요"
    return "값이 이상해요"


def _recent_imports(session: Session, days: int, text: str) -> list[models.Job]:
    since = session.scalar(select(func.now())).replace(tzinfo=None) - timedelta(days=days)
    return list(session.scalars(
        select(models.Job)
        .where(models.Job.kind == KIND, models.Job.created_at >= since, models.Job.payload.contains(text))
        .order_by(models.Job.id)
    ))


def dropped_lines(session: Session) -> list[str]:
    """모든 계정의 최근 버린 주문. 한 계정에 한 줄(몇 건, 까닭과 주문번호). 뒤에 제대로 들어온 주문은 뺀다."""
    found: dict[int, dict[str, tuple[str, str]]] = {}
    for job in _recent_imports(session, DROPPED_DAYS, '"dropped":'):
        payload = jobs.loads(job.payload)
        for key, reason in (payload.get("dropped") or {}).items():
            found.setdefault(job.owner_id, {})[key] = (reason, payload.get("dropped_at") or "")
    lines = []
    for owner_id, entries in found.items():
        synced = dict(session.execute(
            select(models.Order.pdd_order_no, models.Order.synced_at)
            .where(models.Order.owner_id == owner_id, models.Order.pdd_order_no.in_(list(entries)))
        ).all())
        deleted = set(session.scalars(
            select(models.Order.pdd_order_no)
            .where(models.Order.owner_id == owner_id, models.Order.pdd_order_no.in_(list(entries)), ~common.NOT_DELETED)
        ))
        by_reason: dict[str, list[str]] = {}
        for key, (reason, at) in entries.items():
            if key in deleted or (synced.get(key) and synced[key].isoformat() >= at):
                continue
            by_reason.setdefault(reason, []).append("번호 없음" if key.startswith("?") else key)
        if not by_reason:
            continue
        owner = session.get(models.User, owner_id)
        name = (owner.display_name or owner.username) if owner else str(owner_id)
        detail = " / ".join(f"{reason} {len(nos)}건({', '.join(nos)})" for reason, nos in by_reason.items())
        lines.append(f"{name} 계정 {sum(map(len, by_reason.values()))}건: {detail}")
    return lines


def record_dropped(session: Session, job: models.Job, dropped: dict[str, str]) -> None:
    """버린 주문을 작업에 남기고, 관리자에게 하루 한 번 알린다(어머니에게는 알리지 않는다)."""
    if not dropped:
        return
    now = jobs.now()
    today = now.date().isoformat()
    told = _recent_imports(session, 2, f'"dropped_told": "{today}"')
    payload = jobs.loads(job.payload)
    payload["dropped"] = {**(payload.get("dropped") or {}), **dropped}
    payload["dropped_at"] = now.isoformat()
    if not told:
        payload["dropped_told"] = today
        reasons: dict[str, int] = {}
        for reason in dropped.values():
            reasons[reason] = reasons.get(reason, 0) + 1
        owner = session.get(models.User, job.owner_id)
        who = f"{owner.display_name or owner.username} 계정: " if owner else ""
        body = who + ", ".join(f"{reason} {count}건" for reason, count in reasons.items())
        notify.notify_admins(session, f"가져오기에서 주문 {len(dropped)}건이 빠졌어요", body[:150], "/orders")
    job.payload = json.dumps(payload, ensure_ascii=False)


# ---------------------------------------------------------------- 합치기


def _new_item(values: dict) -> models.OrderItem:
    ai = [f for f in AI_FIELDS if values.get(f)]
    return models.OrderItem(
        title=values["title"],
        unit_price_cny=values["unit_price_cny"],
        qty=values["qty"],
        url=values["url"],
        image_url=values["image_url"],
        color=values["color"],
        size=values["size"],
        name_en=values["name_en"],
        hs_no=values["hs_no"],
        hs_name=values["hs_name"] if values["hs_no"] else "",
        name_ko=values["name_ko"],
        ai_filled=dump_list(ai),
    )


def _match_items(order: models.Order, incoming: list[dict]) -> list[tuple[models.OrderItem, dict]]:
    """있는 물건 줄과 읽은 물건 줄을 짝짓는다. 줄 수가 같으면 차례대로, 아니면 goods_id로."""
    if len(order.items) == len(incoming):
        return list(zip(order.items, incoming))
    pairs = []
    for item in order.items:
        link = goods_url(item.url)
        for values in incoming:
            if link and values["goods_id"] == link[1]:
                pairs.append((item, values))
                break
    return pairs


def _fill_item(item: models.OrderItem, values: dict) -> bool:
    edited = set(load_list(item.edited_fields))
    ai = set(load_list(item.ai_filled))
    changed = False
    for field in ("title", "url", "image_url", "color", "size"):
        if field not in edited and not getattr(item, field) and values[field]:
            setattr(item, field, values[field])
            changed = True
    if "name_en" not in edited and not item.name_en and values["name_en"]:
        item.name_en = values["name_en"]
        ai.add("name_en")
        changed = True
    if "hs_no" not in edited and item.hs_no is None and values["hs_no"]:
        item.hs_no = values["hs_no"]
        if "hs_name" not in edited and not item.hs_name:
            item.hs_name = values["hs_name"]
        ai.add("hs_no")
        changed = True
    if "name_ko" not in edited and not item.name_ko and values["name_ko"]:
        item.name_ko = values["name_ko"]
        ai.add("name_ko")
        changed = True
    item.ai_filled = dump_list(ai)
    return changed


def _add_note(order: models.Order, text: str) -> None:
    if text not in (order.note or ""):
        order.note = f"{order.note}\n{text}".strip()


def merge_orders(session: Session, owner_id: int, raw_orders: object, skipped_in: object,
                 dropped: dict[str, str] | None = None, page: int = 1) -> dict:
    summary = {"created": 0, "filled": 0, "tracking_new": 0, "tracking_diff": [], "skipped": {}, "invalid": 0}
    skipped = {"pending": 0, "cancelled": 0}
    if isinstance(skipped_in, dict):
        for key in skipped:
            value = skipped_in.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 10000:
                skipped[key] = value
    now = jobs.now()
    seen: set[str] = set()
    touched: list[tuple[models.Order, list[str]]] = []  # 찜한 후보와 잇기(wish.link_wished)
    for index, raw in enumerate((raw_orders if isinstance(raw_orders, list) else [])[:MAX_ORDERS]):
        data, why = clean_order(raw)
        if data is None:
            if why == "invalid":
                summary["invalid"] += 1
                if dropped is not None:
                    order_no = _text(raw.get("order_no"), 50) if isinstance(raw, dict) else ""
                    key = order_no if ORDER_NO_RE.fullmatch(order_no) else f"?{page}-{index}"
                    dropped[key] = drop_reason(raw)
            else:
                skipped[why] += 1
            continue
        if data["order_no"] in seen:
            continue
        seen.add(data["order_no"])
        order = session.scalar(
            select(models.Order)
            .where(models.Order.owner_id == owner_id, models.Order.pdd_order_no == data["order_no"])
            .options(selectinload(models.Order.items))
            .order_by(~common.NOT_DELETED, models.Order.id)  # 같은 번호가 둘이면 안 지운 것
            .limit(1)
        )
        if order is None:
            order = models.Order(
                owner_id=owner_id,
                source="import",
                status="paid",
                purpose="personal",
                pdd_order_no=data["order_no"],
                carrier=data["carrier"],
                tracking_no=data["tracking_no"],
                delivery_status=data["delivery_status"],
                service_fee_cny=data["service_fee_cny"] or Decimal("0"),
                paid_total_cny=data["paid_total_cny"],
                synced_at=now,
            )
            for values in data["items"]:
                order.items.append(_new_item(values))
            session.add(order)
            touched.append((order, [v["goods_id"] for v in data["items"]]))
            summary["created"] += 1
            if data["tracking_no"]:
                summary["tracking_new"] += 1
            continue
        if common.is_deleted(order):
            continue

        edited = set(load_list(order.edited_fields))
        changed = False
        incoming = data["tracking_no"]
        if incoming and "tracking_no" not in edited and not order.tracking_no:
            order.tracking_no = incoming
            summary["tracking_new"] += 1
            changed = True
        elif incoming and order.tracking_no and order.tracking_no != incoming:
            summary["tracking_diff"].append(order.pdd_order_no)
            _add_note(order, f"{TRACKING_DIFF}: 핀둬둬 {incoming}")
        for field in ("carrier",):
            if field not in edited and not getattr(order, field) and data[field]:
                setattr(order, field, data[field])
                changed = True
        if "service_fee_cny" not in edited and not order.service_fee_cny and data["service_fee_cny"]:
            order.service_fee_cny = data["service_fee_cny"]
            changed = True
        if "paid_total_cny" not in edited and order.paid_total_cny is None and data["paid_total_cny"]:
            order.paid_total_cny = data["paid_total_cny"]
            changed = True
        if data["delivery_status"] and data["delivery_status"] != order.delivery_status:
            order.delivery_status = data["delivery_status"]
            changed = True
        for item, values in _match_items(order, data["items"]):
            changed = _fill_item(item, values) or changed
        order.synced_at = now
        touched.append((order, [v["goods_id"] for v in data["items"]]))
        if changed:
            summary["filled"] += 1
    summary["skipped"] = skipped
    session.flush()
    from app.pdd import wish  # 찜한 후보 → '샀어요'(docs/tasks/pdd-wishlist.md 6)

    linked = sum(wish.link_wished(session, owner_id, o, ids) for o, ids in touched)
    if linked:
        summary["wish_linked"] = linked
    session.flush()
    return summary


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def next_page(session: Session, job: models.Job, result: dict, totals: dict) -> models.Job | None:
    """더 읽을 것이 있으면 이어 읽을 작업을 줄 세운다. 목록 끝(reached_end), 진전 없음, MAX_PAGES면 None."""
    payload = jobs.loads(job.payload)
    page = payload.get("page") if isinstance(payload.get("page"), int) else 1
    last = result.get("last_order_no")
    if result.get("reached_end") is True or not isinstance(last, str) or not ORDER_NO_RE.fullmatch(last):
        return None
    if last == payload.get("after") or page >= MAX_PAGES:
        return None
    owner = session.get(models.User, job.owner_id)
    if owner is None or not owner.active or not owner.aside_profile:
        return None
    kept = {k: v for k, v in payload.items() if k not in DROPPED_KEYS}
    nxt = {**kept, "after": last, "page": page + 1, "known": known_orders(session, owner), "totals": totals}
    return jobs.enqueue(session, owner, KIND, nxt)


def handle_import_result(session: Session, job: models.Job, status: str, result: dict) -> None:
    """한 묶음(작업)이 끝나면 이어 읽기를 줄 세우고, 마지막 묶음에서만 알림·찾기·영문 이름·품목 채우기를 한다.
    합치기는 receive_import에서 이미 했다."""
    auto = hold.is_auto(job)
    if status != "done":
        if auto and result.get("need_admin"):
            return  # 저절로 돈 일이 로그인·보안 확인에 걸리면 어머니가 할 일이 없다(관리자 알림은 jobs가 보냄)
        stopped(session, job, status, result, "가져오기", "/orders?filter=all")
        return
    mark_no_tracking(session, job)
    payload = jobs.loads(job.payload)
    before = payload.get("totals") if isinstance(payload.get("totals"), dict) else {}
    totals = {k: _count(before.get(k)) + _count(result.get(k)) for k in ("created", "filled", "tracking_new")}
    if next_page(session, job, result, totals) is not None:
        return  # 이어 읽는 중에는 조용히 둔다
    # 화면(ImportPanel)이 여러 묶음을 합친 수를 보이게 결과에 남긴다
    job.result = json.dumps({**result, "totals": totals, "pages": payload.get("page") or 1}, ensure_ascii=False)
    created, tracking = totals["created"], totals["tracking_new"]
    if tracking:
        common.tell(session, job.owner_id, f"트래킹 넘버 {tracking}건이 들어왔어요", f"새 주문 {created}건도 함께 가져왔어요."
                    if created else "구매 목록에서 볼 수 있어요.", "/orders?filter=all")
    elif not auto:  # 자동 가져오기에서 새것이 없으면 조용히 둔다
        common.tell(session, job.owner_id, "가져오기가 끝났어요", f"새 주문 {created}건", "/orders?filter=all")
    elif created:
        common.tell(session, job.owner_id, "새 주문을 가져왔어요", f"새 주문 {created}건", "/orders?filter=all")
    owner = session.get(models.User, job.owner_id)
    if owner is not None:
        if has_unmatched(session, job.owner_id):
            # 이미 에이셉에 신청한 주문일 수 있다. 찾기는 asap_match(asap 담당)가 하고, 진행 중이면 그것을 쓴다.
            # 이번 묶음의 새 주문 수(totals)와 상관없이 본다: 앞 묶음에서 들어왔거나 중간에 다시 시작해 totals가 0이어도
            # 찾아보지 않은 주문이 남지 않게(2026-11-29 실제: 마지막 묶음 created 0으로 24건이 남음).
            match_job = jobs.enqueue(session, owner, common.ASAP_MATCH_KIND, hold.auto_mark(auto))
            if not auto:
                hold.by_person(match_job)
        # 찾기 뒤에 돈다(연결기는 오래된 작업부터 하나씩 한다). 채울 물건은 작업을 시작할 때 고른다(못 찾은 주문만).
        fill_job = fill.enqueue_if_needed(session, owner, hold.auto_mark(auto))
        if not auto:
            hold.by_person(fill_job)
    if tracking and ready_to_bundle(session, job.owner_id):
        # asap match.py의 같은 알림과 같은 말(docs/ui-guide.md 화면 말)
        common.tell(session, job.owner_id, "상자에 모아 보낼까요?", "산 물건에 트래킹 넘버가 다 들어왔어요.", "/bundles")


def _unbundled_paid(session: Session, owner_id: int) -> list[models.Order]:
    return list(session.scalars(
        select(models.Order).where(
            models.Order.owner_id == owner_id, models.Order.status == "paid", models.Order.bundle_id.is_(None)
        )
    ).all())


def has_unmatched(session: Session, owner_id: int) -> bool:
    """에이셉 신청 내역에서 아직 찾아보지 않은 주문(common.needs_asap_match)이 있는가."""
    return any(common.needs_asap_match(o) for o in _unbundled_paid(session, owner_id))


def ready_to_bundle(session: Session, owner_id: int) -> bool:
    """결제한 주문 중 아직 상자에 넣지 않은 것이 있고, 그 주문 모두에 트래킹 넘버가 있고, 모두 에이셉에서 찾아봤는가.

    찾아보지 않은 주문은 이미 에이셉에 신청한 것일 수 있어 '상자에 모아 보낼까요?'를 보내지 않는다.
    asap_match가 끝난 뒤 asap 쪽이 이 함수로 다시 확인해 알릴 수 있다."""
    rows = _unbundled_paid(session, owner_id)
    return bool(rows) and all(o.tracking_no and o.asap_checked_at is not None for o in rows)


jobs.on_result(KIND, handle_import_result)


class ImportIn(BaseModel):
    orders: list = Field(default_factory=list, max_length=MAX_ORDERS)
    skipped: dict = Field(default_factory=dict)


@router.post("/agent/pdd/import/{job_id}", dependencies=[Depends(require_agent)])
def receive_import(job_id: int, body: ImportIn, session: Session = Depends(get_session)) -> dict:
    job = session.get(models.Job, job_id)
    if job is None or job.kind != KIND:
        raise HTTPException(404, "가져오기 작업이 없어요")
    if job.status != "running":
        raise HTTPException(409, "진행 중인 작업이 아니에요")
    dropped: dict[str, str] = {}
    page = jobs.loads(job.payload).get("page") or 1
    summary = merge_orders(session, job.owner_id, body.orders, body.skipped, dropped, page)
    record_dropped(session, job, dropped)
    session.commit()
    return summary
