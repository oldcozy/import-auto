"""앱 찜(Wishlist)으로 사기(docs/tasks/pdd-wishlist.md, 사용자 2026-11-30).

웹 상품 페이지가 가격·구매 단추를 가려서 루다가 Aside로 Pay Now를 누르는 [결제하기]는 쓰지 않는다.
흐름: 고르기 → 살 후보 체크 → [찜하러 가기](하나씩 앱으로 열기, wish_status=opened) → [찜 다 했어요]
→ pdd_wish_check(웹 Wishlist 읽기만) → 체크한 후보마다 wished/missing, 합계 → 어머니가 앱 Wishlist에서 결제
→ 가져오기에서 같은 goods_id 주문이 들어오면 후보를 ordered로 잇는다.

화면
- POST /api/picks/wish/open {candidate_id}      → 그 후보를 앱으로 열었다(opened)
- POST /api/picks/wish/check {candidate_ids}    → pdd_wish_check 작업(진행 중이면 그 작업)
연결기 결과(pdd_wish_check, result.items: [{goods_id, url, price_cny, title, image_url}])
- 서버가 형식을 검사하고, 체크한 후보만 맞춘다(Wishlist에 원래 있던 다른 상품은 세지 않는다).
- 합계는 Wishlist 가격 기준 대략값이다. 150달러 이상이면 나눠서 결제하라고 알린다(막지 않음).
"""

import json
import re
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app import models
from app.agent import jobs
from app.asap.rules import DUTY_FREE_USD
from app.auth import current_user
from app.db import get_session
from app.pdd import common, pick

router = APIRouter()

KIND = "pdd_wish_check"
WISH_HOSTS = ("mobile.yangkeduo.com", "yangkeduo.com", "mobile.pinduoduo.com", "pinduoduo.com")
MAX_WISH_ITEMS = 500
GOODS_ID_RE = re.compile(r"[?&]goods_id=(\d{1,30})(?:&|$|#)")
CENT = Decimal("0.01")


def _own_live(session: Session, user: models.User, ids: list[int]) -> list[models.Candidate]:
    cands = [session.get(models.Candidate, cid) for cid in dict.fromkeys(ids)]
    if any(c is None or c.owner_id != user.id or c.status == "deleted" for c in cands):
        raise HTTPException(404, "물건을 찾지 못했어요")
    if any(c.status != "new" for c in cands):
        raise HTTPException(409, "이미 산 물건이 들어 있어요. 화면을 새로 읽어 주세요.")
    return cands


class OpenIn(BaseModel):
    candidate_id: int


@router.post("/picks/wish/open")
def mark_opened(body: OpenIn, user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    """[찜하러 가기]·[다음 상품]: 앱으로 연 후보를 표시한다(이미 찜 확인된 것은 그대로)."""
    (c,) = _own_live(session, user, [body.candidate_id])
    if c.wish_status != "wished":
        c.wish_status = "opened"
    session.commit()
    return pick.candidate_out(c)


class CheckIn(BaseModel):
    candidate_ids: list[int] = Field(min_length=1, max_length=pick.MAX_CANDIDATES * 3)


@router.post("/picks/wish/check")
def start_check(body: CheckIn, user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    """[찜 다 했어요]: 자동 도우미가 웹 Wishlist를 읽기만 해서 찜됐는지 본다."""
    jobs.mark_stale(session)
    cands = _own_live(session, user, body.candidate_ids)
    if not user.aside_profile:
        common.notify_admins_once(session, "자동 도우미 프로필이 없어요", f"{user.display_name or user.username} 계정")
        session.commit()
        raise HTTPException(400, common.PROFILE_MISSING_SENT)
    jobs.enqueue(session, user, KIND, {"candidate_ids": [c.id for c in cands]})
    session.commit()
    latest = session.scalars(
        select(models.Candidate.pick_id).where(models.Candidate.id == cands[0].id)
    ).first()
    return pick.state(session, user, pick._own_pick(session, user, latest))


# ---------------------------------------------------------------- 결과


def goods_id_of(item: dict) -> str:
    """Wishlist 한 줄의 goods_id(숫자). goods_id 칸이 없으면 핀둬둬 링크에서 꺼낸다."""
    raw = item.get("goods_id")
    if isinstance(raw, int) and not isinstance(raw, bool):
        raw = str(raw)
    if isinstance(raw, str) and raw.strip().isdigit() and len(raw.strip()) <= 30:
        return raw.strip()
    url = item.get("url")
    if isinstance(url, str) and len(url) < 2000:
        from urllib.parse import urlsplit

        try:
            host = (urlsplit(url).hostname or "").lower()
        except ValueError:
            return ""
        if host in WISH_HOSTS:
            m = GOODS_ID_RE.search(url)
            if m:
                return m.group(1)
    return ""


def wishlist_prices(raw: object) -> dict[str, Decimal | None]:
    """goods_id → Wishlist 가격(못 읽으면 None). 같은 goods_id가 여러 줄이면 읽힌 첫 가격."""
    out: dict[str, Decimal | None] = {}
    for item in (raw if isinstance(raw, list) else [])[:MAX_WISH_ITEMS]:
        if not isinstance(item, dict):
            continue
        gid = goods_id_of(item)
        if not gid:
            continue
        price = pick._price(item.get("price_cny"))
        if out.get(gid) is None:
            out[gid] = price
    return out


def summary_of(cands: list[models.Candidate]) -> dict:
    """체크한 후보의 찜 결과 요약(화면·알림용)."""
    wished = [c for c in cands if c.wish_status == "wished"]
    missing = [c for c in cands if c.wish_status == "missing"]
    total = sum((c.wish_price_cny * (c.chosen_qty or 1) for c in wished if c.wish_price_cny is not None), Decimal("0"))
    no_price = [c for c in wished if c.wish_price_cny is None]
    rate = common.usd_per_cny()  # 고르기 화면 spend와 같은 값
    usd = (total * rate).quantize(CENT) if rate > 0 else None
    return {
        "stage": "wish_checked",
        "checked": len(cands),
        "wished": len(wished),
        "missing": len(missing),
        "missing_names": [(c.name_ko or c.title or c.goods_id)[:60] for c in missing][:10],
        "no_price": len(no_price),
        "total_cny": str(total.quantize(CENT)),
        "total_usd": str(usd) if usd is not None else None,
        "duty_free_usd": str(DUTY_FREE_USD),
        "over_limit": bool(usd is not None and usd >= DUTY_FREE_USD),
    }


def summary_text(s: dict) -> str:
    text = f"{s['checked']}개 중 {s['wished']}개 찜됨"
    if s.get("total_usd") is not None:
        text += f", 약 {Decimal(s['total_usd']):.0f}달러"
    if s.get("over_limit"):
        text += ". 한 번에 결제하면 세금이 붙어요. 나눠서 결제하세요"
    return text


def handle_result(session: Session, job: models.Job, status: str, result: dict) -> None:
    if status != "done":
        pick.stopped(session, job, status, result, "찜 확인하기", "/pick")
        return
    ids = jobs.loads(job.payload).get("candidate_ids")
    ids = [i for i in ids if isinstance(i, int)] if isinstance(ids, list) else []
    prices = wishlist_prices(result.get("items"))
    now = jobs.now()
    cands = []
    for cid in ids:
        c = session.get(models.Candidate, cid)
        if c is None or c.owner_id != job.owner_id or c.status != "new":
            continue
        if c.goods_id in prices:
            c.wish_status = "wished"
            c.wish_price_cny = prices[c.goods_id]
        else:
            c.wish_status = "missing"
            c.wish_price_cny = None
        c.wish_checked_at = now
        cands.append(c)
    summary = summary_of(cands)
    summary["wishlist_count"] = len(prices)  # 관리자용: Wishlist에서 읽은 상품 수
    # 화면에 보일 요약만 남긴다(Wishlist 원본은 남기지 않는다)
    job.result = json.dumps({**summary, "host": result.get("host", "")}, ensure_ascii=False)
    common.tell(session, job.owner_id, "찜 확인이 끝났어요", summary_text(summary), "/pick")


jobs.on_result(KIND, handle_result)


def latest_wish(session: Session, user: models.User) -> dict:
    """고르기 화면용: 마지막 찜 확인 작업과 요약."""
    job = session.scalar(
        select(models.Job)
        .where(models.Job.owner_id == user.id, models.Job.kind == KIND)
        .order_by(models.Job.id.desc())
        .limit(1)
    )
    if job is None:
        return {"wish_job": None}
    out = jobs.job_out(job)
    if job.status == "done" and out["result"].get("stage") == "wish_checked":
        # 산 것·뺀 것·지운 것은 안내와 합계에서 빼고, 수량은 지금 값으로 다시 센다
        ids = jobs.loads(job.payload).get("candidate_ids") or []
        cands = session.scalars(
            select(models.Candidate)
            .where(
                models.Candidate.owner_id == user.id,
                models.Candidate.id.in_(ids),
                models.Candidate.status == "new",
            )
            .order_by(models.Candidate.id)
        ).all()
        out["result"] = {**out["result"], **summary_of(cands)}
    return {"wish_job": common.job_view(out, user)}


pick.state_extras.append(latest_wish)


# ---------------------------------------------------------------- 가져오기 연결


def link_wished(session: Session, owner_id: int, order: models.Order, goods_ids: list[str]) -> int:
    """가져온 주문의 상품이 찜한(wished/opened) 후보와 같으면 후보를 ordered로 잇는다('샀어요').
    이미 주문서와 이어진 후보는 그대로 둔다. 이은 수를 돌려준다."""
    wanted = {g for g in goods_ids if g}
    if not wanted or order.id is None:
        return 0
    # 다시 고르는 동안 잠깐 빠진 후보도 산 것이면 잇는다(고르기가 실패해도 다시 목록에 나오지 않게)
    repicking: set[int] = set()
    for payload in session.scalars(
        select(models.Job.payload).where(
            models.Job.owner_id == owner_id, models.Job.kind == pick.PICK_KIND, models.Job.status.in_(jobs.ACTIVE)
        )
    ):
        repicking.update(jobs.loads(payload).get(pick.REPICK_REMOVED, []))
    rows = session.scalars(
        select(models.Candidate).where(
            models.Candidate.owner_id == owner_id,
            or_(
                models.Candidate.status == "new",
                and_(models.Candidate.status == "removed", models.Candidate.id.in_(repicking)),
            ),
            models.Candidate.order_id.is_(None),
            models.Candidate.wish_status.in_(("wished", "opened")),
            models.Candidate.goods_id.in_(wanted),
        )
    ).all()
    for c in rows:
        c.status = "ordered"
        c.order_id = order.id
    return len(rows)
