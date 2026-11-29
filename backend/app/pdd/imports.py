"""핀둬둬에서 가져오기(pdd_import). 계약은 docs/tasks/pdd-import.md.

화면
- GET  /api/pdd/import  → 최근 가져오기 작업, 연결기·프로필 상태, 막는 이유
- POST /api/pdd/import  → 작업을 만든다. 진행 중이면 그 작업을 돌려준다(공용 jobs.enqueue 중복 합치기)
연결기
- POST /api/agent/pdd/import/{job_id} {orders, skipped} → 읽은 주문을 형식 검사해 구매 목록에 합치고 요약을 돌려준다.

합치기 규칙
- 같은 pdd_order_no가 있으면 새로 만들지 않고 빈 칸만 채운다. edited_fields(사람이 고친 칸)는 절대 덮어쓰지 않는다.
- 트래킹 번호: 비어 있으면 채운다. 이미 다른 값이 있으면 바꾸지 않고 '트래킹 번호가 달라요' 알림을 남긴다.
- 없으면 새 주문서(source=import, status=paid, purpose=personal).
- AI가 채운 영문상품명·품목번호는 ai_filled에 넣는다(사람이 확인하기 전까지 '확인 필요').
- 결제 대기·취소·환불 주문은 건너뛴다. 공동구매 모이는 중(拼单中)은 결제됨으로 본다. 상품 글은 자료일 뿐이라 글자로만 저장한다.
"""

import json
import re
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import models, schedule
from app.agent import jobs
from app.agent.routes import agent_state, require_agent
from app.auth import current_user
from app.db import get_session
from app.pdd import common
from app.pdd.pick import goods_url, stopped

router = APIRouter()

KIND = "pdd_import"
DEFAULT_DAYS = 30
MAX_KNOWN = 500
MAX_ORDERS = 300
CENT = Decimal("0.01")
ORDER_NO_RE = re.compile(r"^[0-9A-Za-z-]{6,50}$")
TRACKING_RE = re.compile(r"^[A-Za-z0-9-]{8,40}$")
NAME_EN_RE = re.compile(r"^[ -~]{1,200}$")  # 영문·숫자·기호(ASCII 글자)만
# 배송이 끝났다고 보는 상태 글. 이 주문은 Track order를 다시 읽지 않는다.
DELIVERED_RE = re.compile(r"签收|已收货|delivered", re.IGNORECASE)
TRACKING_DIFF = "운송장 번호가 달라요"
AI_FIELDS = ("name_en", "hs_no")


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


def _missing_tracking_owner_ids(session: Session) -> list[int]:
    rows = session.scalars(
        select(models.Order.owner_id)
        .where(models.Order.status == "paid", models.Order.tracking_no == "")
        .distinct()
    ).all()
    return sorted(set(rows))


def auto_import(session: Session) -> list[int]:
    """정해진 시각에 부른다. 결제됨인데 운송장 번호가 없는 주문이 있는 계정만 pdd_import를 줄 세운다.
    프로필이 없는 계정은 건너뛰고, 이미 진행 중이면 새로 만들지 않는다. 줄 세운 계정 id를 돌려준다."""
    queued = []
    for owner_id in _missing_tracking_owner_ids(session):
        user = session.get(models.User, owner_id)
        if user is None or not user.active or not user.aside_profile:
            continue
        active = latest_job(session, user)
        if active is not None and active.status in jobs.ACTIVE:
            continue
        jobs.enqueue(session, user, KIND, {"days": DEFAULT_DAYS, "known": known_orders(session, user), "auto": True})
        queued.append(owner_id)
    session.flush()
    return queued


schedule.register(AUTO_NAME, AUTO_TIMES, auto_import)


def import_state(session: Session, user: models.User) -> dict:
    job = latest_job(session, user)
    agent = agent_state()
    return {
        "job": common.job_view(jobs.job_out(job), user) if job else None,
        "last_synced_at": last_synced_at(session, user),
        "next_auto_at": next_auto_at(),
        "auto_times": AUTO_TIMES,
        "agent_online": agent["online"],
        "has_aside_profile": bool(user.aside_profile),
        "is_admin": bool(user.is_admin),
        "block": import_block(user),
        **common.agent_notice(user),
    }


def known_orders(session: Session, user: models.User) -> list[dict]:
    """이미 있는 주문번호. track=false면 트래킹이 있고 배송이 끝나 Track order를 다시 읽지 않아도 된다."""
    rows = session.scalars(
        select(models.Order)
        .where(models.Order.owner_id == user.id, models.Order.pdd_order_no != "")
        .order_by(models.Order.id.desc())
        .limit(MAX_KNOWN)
    ).all()
    return [
        {"order_no": o.pdd_order_no, "track": not (o.tracking_no and DELIVERED_RE.search(o.delivery_status or ""))}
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
        jobs.enqueue(session, user, KIND, {"days": DEFAULT_DAYS, "known": known_orders(session, user)})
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
    item.ai_filled = dump_list(ai)
    return changed


def _add_note(order: models.Order, text: str) -> None:
    if text not in (order.note or ""):
        order.note = f"{order.note}\n{text}".strip()


def merge_orders(session: Session, owner_id: int, raw_orders: object, skipped_in: object) -> dict:
    summary = {"created": 0, "filled": 0, "tracking_new": 0, "tracking_diff": [], "skipped": {}, "invalid": 0}
    skipped = {"pending": 0, "cancelled": 0}
    if isinstance(skipped_in, dict):
        for key in skipped:
            value = skipped_in.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 10000:
                skipped[key] = value
    now = jobs.now()
    seen: set[str] = set()
    for raw in (raw_orders if isinstance(raw_orders, list) else [])[:MAX_ORDERS]:
        data, why = clean_order(raw)
        if data is None:
            if why == "invalid":
                summary["invalid"] += 1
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
            .order_by(models.Order.id)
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
            summary["created"] += 1
            if data["tracking_no"]:
                summary["tracking_new"] += 1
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
        if changed:
            summary["filled"] += 1
    summary["skipped"] = skipped
    session.flush()
    return summary


def handle_import_result(session: Session, job: models.Job, status: str, result: dict) -> None:
    """가져오기 끝·멈춤 알림. 합치기는 receive_import에서 이미 했다."""
    if status != "done":
        stopped(session, job, status, result, "가져오기", "/orders")
        return
    created = result.get("created") if isinstance(result.get("created"), int) else 0
    tracking = result.get("tracking_new") if isinstance(result.get("tracking_new"), int) else 0
    auto = bool(jobs.loads(job.payload).get("auto"))
    if tracking:
        common.tell(session, job.owner_id, f"운송장 {tracking}건이 들어왔어요", f"새 주문 {created}건도 함께 가져왔어요."
                    if created else "구매 목록에서 볼 수 있어요.", "/orders")
    elif not auto:  # 자동 가져오기에서 새것이 없으면 조용히 둔다
        common.tell(session, job.owner_id, "가져오기가 끝났어요", f"새 주문 {created}건, 운송장 번호 0건", "/orders")
    elif created:
        common.tell(session, job.owner_id, "새 주문을 가져왔어요", f"새 주문 {created}건", "/orders")
    if (created or tracking) and has_unmatched(session, job.owner_id):
        # 이미 에이셉에 신청한 주문일 수 있다. 찾기는 asap_match(asap 담당)가 하고, 진행 중이면 그것을 쓴다.
        owner = session.get(models.User, job.owner_id)
        if owner is not None:
            jobs.enqueue(session, owner, common.ASAP_MATCH_KIND, {})
    if tracking and ready_to_bundle(session, job.owner_id):
        common.tell(session, job.owner_id, "묶어서 보낼까요?", "결제한 주문에 운송장 번호가 다 들어왔어요.", "/bundles")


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
    """결제한 주문 중 아직 묶지 않은 것이 있고, 그 주문 모두에 운송장 번호가 있고, 모두 에이셉에서 찾아봤는가.

    찾아보지 않은 주문은 이미 에이셉에 신청한 것일 수 있어 '묶어서 보낼까요?'를 보내지 않는다.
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
    summary = merge_orders(session, job.owner_id, body.orders, body.skipped)
    session.commit()
    return summary
