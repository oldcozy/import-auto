"""영문 이름·품목 채우기(pdd_fill): 영문상품명(name_en)·품목번호(hs_no)를 자동 도우미가 채운다.

왜 따로 하나(2026-11-29 사용자 요청 4, 비용)
- 가져오기는 주문 목록·운송장만 읽는다. 오래된 주문은 대부분 이미 에이셉으로 받은 것이라 asap_match가 찾아
  '받음' 묶음에 넣으므로, 그 물건의 품목번호를 조회하는 것은 낭비다.
- 그래서 가져오기가 끝나면 asap_match 다음에 이 작업을 줄 세우고, 작업을 시작할 때(연결기가 대상을 물을 때) 고른다.
  연결기는 오래된 작업부터 하나씩 하므로 그때는 찾기가 끝나 있다.

대상 물건: 결제함(paid), 묶음 없음, 에이셉에서 찾아봤는데 못 찾음(asap_checked_at 있음), 주문번호 날짜가 FILL_DAYS 안
(날짜를 모르는 주문번호는 넣음), 영문상품명이나 품목번호가 비었고 사람이 고친 칸이 아님. 한 작업에 MAX_ITEMS개.

연결기
- GET /api/agent/pdd/fill/{job_id} → {items: [{item_id, title, option}]} (처음 물을 때 고른 것을 payload에 적어 둔다)
- 결과 result.items = [{item_id, name_en, hs_no, hs_name}] → 빈 칸만 채우고 ai_filled에 넣는다(사람 확인 전 '확인 필요').
상품명은 판매자가 쓴 글이라 자료일 뿐이다(연결기 지시문에 적는다).
"""

import json
import re
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import models
from app.agent import jobs
from app.agent.routes import require_agent
from app.db import get_session
from app.pdd import common

router = APIRouter()

KIND = "pdd_fill"
MAX_ITEMS = 30
FILL_DAYS = 60
NAME_EN_RE = re.compile(r"^[ -~]{1,200}$")
ORDER_DATE_RE = re.compile(r"^(\d{2})(\d{2})(\d{2})-")


def _load_list(text: str | None) -> list[str]:
    try:
        value = json.loads(text or "[]")
    except ValueError:
        return []
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def order_date(order_no: str) -> date | None:
    """핀둬둬 주문번호 앞 6자리(YYMMDD). 모양이 다르면 None."""
    m = ORDER_DATE_RE.match(order_no or "")
    if not m:
        return None
    try:
        return date(2000 + int(m[1]), int(m[2]), int(m[3]))
    except ValueError:
        return None


def _missing(item: models.OrderItem) -> list[str]:
    edited = set(_load_list(item.edited_fields))
    out = []
    if not item.name_en.strip() and "name_en" not in edited:
        out.append("name_en")
    if item.hs_no is None and "hs_no" not in edited:
        out.append("hs_no")
    return out


def _orders(session: Session, owner_id: int, checked_only: bool) -> list[models.Order]:
    query = (
        select(models.Order)
        .where(models.Order.owner_id == owner_id, models.Order.status == "paid", models.Order.bundle_id.is_(None))
        .options(selectinload(models.Order.items))
        .order_by(models.Order.pdd_order_no.desc(), models.Order.id.desc())
    )
    if checked_only:
        query = query.where(models.Order.asap_checked_at.is_not(None))
    since = jobs.now().date() - timedelta(days=FILL_DAYS)
    out = []
    for order in session.scalars(query):
        day = order_date(order.pdd_order_no)
        if day is not None and day < since:
            continue
        out.append(order)
    return out


def needs_fields(order: models.Order) -> bool:
    """영문 이름·품목이 비어서 사람이 채워야 신청할 수 있는 주문(화면 '영문 이름·품목이 비었어요').

    자동 채우기 대상이 될 때까지(에이셉에서 찾기 전, 채우는 중)는 알리지 않는다. 이미 신청한 주문, 결제 전 주문,
    FILL_DAYS보다 오래된 주문(묶음에 넣지 않았으면)은 알리지 않는다. 사람이 채운 확인 여부(ai_filled)는 보지 않는다."""
    if common.is_applied(order) or order.status != "paid":
        return False
    if not any(not i.name_en.strip() or i.hs_no is None for i in order.items):
        return False
    if order.bundle_id is not None:
        return True  # 묶음에 넣었으면 엑셀에 꼭 필요하다
    if order.asap_checked_at is None:
        return False
    day = order_date(order.pdd_order_no)
    return day is None or day >= jobs.now().date() - timedelta(days=FILL_DAYS)


def target_items(session: Session, owner_id: int) -> list[models.OrderItem]:
    """지금 채울 물건(asap_match에서 못 찾은 주문만)."""
    items = [i for o in _orders(session, owner_id, checked_only=True) for i in o.items if _missing(i)]
    return items[:MAX_ITEMS]


def enqueue_if_needed(session: Session, user: models.User) -> models.Job | None:
    """빈 칸이 있는 결제 주문이 있으면 줄 세운다(찾기 전이라도: 대상은 작업을 시작할 때 고른다). 진행 중이면 그것."""
    if not any(_missing(i) for o in _orders(session, user.id, checked_only=False) for i in o.items):
        return None
    return jobs.enqueue(session, user, KIND, {})


def _job(session: Session, job_id: int) -> models.Job:
    job = session.get(models.Job, job_id)
    if job is None or job.kind != KIND:
        raise HTTPException(404, "작업이 없어요")
    if job.status != "running":
        raise HTTPException(409, "진행 중인 작업이 아니에요")
    return job


@router.get("/agent/pdd/fill/{job_id}", dependencies=[Depends(require_agent)])
def fill_targets(job_id: int, session: Session = Depends(get_session)) -> dict:
    job = _job(session, job_id)
    payload = jobs.loads(job.payload)
    if isinstance(payload.get("item_ids"), list):  # 같은 작업에서 다시 물으면 처음 고른 것
        ids = [i for i in payload["item_ids"] if isinstance(i, int)]
        items = [session.get(models.OrderItem, i) for i in ids]
        items = [i for i in items if i is not None and i.order.owner_id == job.owner_id]
    else:
        items = target_items(session, job.owner_id)
        job.payload = json.dumps({**payload, "item_ids": [i.id for i in items]}, ensure_ascii=False)
    session.commit()
    return {"items": [{"item_id": i.id, "title": i.title, "option": " / ".join(x for x in (i.color, i.size) if x)}
                      for i in items]}


def apply_fill(session: Session, job: models.Job, raw_items: object) -> int:
    """result.items를 빈 칸에만 넣는다. 작업이 고른 물건만 받는다. 채운 물건 수."""
    allowed = {i for i in jobs.loads(job.payload).get("item_ids") or [] if isinstance(i, int)}
    filled = 0
    for raw in (raw_items if isinstance(raw_items, list) else [])[:MAX_ITEMS * 2]:
        if not isinstance(raw, dict) or raw.get("item_id") not in allowed:
            continue
        item = session.get(models.OrderItem, raw["item_id"])
        if item is None or item.order.owner_id != job.owner_id:
            continue
        missing = _missing(item)
        ai = set(_load_list(item.ai_filled))
        changed = False
        name_en = raw.get("name_en")
        if "name_en" in missing and isinstance(name_en, str) and NAME_EN_RE.fullmatch(name_en.strip() or ""):
            item.name_en = " ".join(name_en.split())[:200]
            ai.add("name_en")
            changed = True
        hs_no = raw.get("hs_no")
        if isinstance(hs_no, str) and hs_no.strip().isdigit():
            hs_no = int(hs_no.strip())
        if "hs_no" in missing and isinstance(hs_no, int) and not isinstance(hs_no, bool) and 0 < hs_no < 10**9:
            item.hs_no = hs_no
            hs_name = raw.get("hs_name")
            if not item.hs_name and isinstance(hs_name, str):
                item.hs_name = " ".join(hs_name.split())[:100]
            ai.add("hs_no")
            changed = True
        if changed:
            item.ai_filled = json.dumps(sorted(ai), ensure_ascii=False)
            filled += 1
    session.flush()
    return filled


def handle_result(session: Session, job: models.Job, status: str, result: dict) -> None:
    """채우기는 조용히 한다(사람이 따로 확인하지 않아도 된다, 2026-11-29 사용자). 멈추면 공용 jobs가 관리자에게 알린다."""
    if status == "done":
        filled = apply_fill(session, job, result.get("items"))
        job.result = json.dumps({**result, "filled": filled}, ensure_ascii=False)


jobs.on_result(KIND, handle_result)
