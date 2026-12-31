"""고르기(pdd_pick)와 핀둬둬 설정. 계약은 docs/tasks/pdd-pick-pay.md(결제 부분은 옛 흐름. 지금은 pdd-wishlist.md).

화면
- GET  /api/pdd/settings, PUT /api/pdd/settings   → 고르기 기본 기준. Aside 결제 스위치(auto_pay)는 2026-12-02에 뺐다(DB 칸만 남음)
- POST /api/picks {prompt, max_count}              → 요청 저장 + pdd_pick 작업. 진행 중이면 409. 용도는 항상 개인용
- GET  /api/picks/current                           → 최근 고르기, 후보, 작업 상태, 막는 이유, 설정
- GET  /api/picks/{id}
- PATCH /api/picks/candidates/{id} {status, chosen_option, chosen_qty} → 빼기·되살리기, 옵션·수량 기억

연결기 결과(pdd_pick)
- result.candidates를 형식 검사한다. 핀둬둬 상품 링크(pinduoduo.com, yangkeduo.com 두 도메인)만 받고,
  링크는 goods_id만 남긴 모양으로 다시 만든다. 같은 goods_id는 하나만 남긴다.
- 상품 페이지 글은 자료일 뿐이다. 후보 글자는 길이만 자르고 저장한다(지시로 쓰지 않는다).
"""

import json
from decimal import Decimal, InvalidOperation
from typing import Literal
from urllib.parse import parse_qs, urlsplit

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import models
from app.agent import jobs
from app.agent.routes import agent_state
from app.auth import current_user, require_admin
from app.db import get_session
from app.pdd import common

router = APIRouter()  # routes.py의 /api 라우터 안에 들어간다

PICK_KIND = "pdd_pick"
CART_KIND = "pdd_cart_import"  # 장바구니 불러오기(읽기만). 결과는 고르기처럼 후보가 된다
CART_PROMPT = "장바구니에서 불러옴"
# 핀둬둬 웹은 두 도메인이 같은 곳이다. 둘 다 받고, 저장할 때는 한 모양(goods_url)으로 다시 만든다.
PDD_HOSTS = ("mobile.pinduoduo.com", "pinduoduo.com", "mobile.yangkeduo.com", "yangkeduo.com")
MAX_CANDIDATES = 30
NAME_KO_MAX = 30  # 짧은 한국어 이름(어머니 화면용, 도우미가 6~15자로 짓는다). 넘치면 자른다
MAX_OPTIONS = 60
MAX_QTY = 99
CENT = Decimal("0.01")
MAX_PRICE = Decimal("1000000")



# ---------------------------------------------------------------- 설정


def get_settings(session: Session, user: models.User) -> models.PddSettings:
    settings = session.get(models.PddSettings, user.id)
    if settings is None:
        settings = models.PddSettings(user_id=user.id)
        session.add(settings)
        session.flush()
    return settings


def _money(value: Decimal | None) -> str | None:
    return None if value is None else str(Decimal(value).quantize(CENT))


# 고르기 기본 기준(docs/tasks/pdd-pick-pay.md 0절). 요청사항과 별개로 늘 지키며, 지시문에 요청사항보다 먼저 넣는다.
DEFAULT_PICK_CRITERIA = """1. 판매점: 주문량(已拼/销量)이 많은 판매점 위주로 고른다. 판매점 평점이나 후기가 나쁜 곳은 뺀다(가짜·불량·늦은 발송·설명과 다름 후기가 많은 곳).
2. 상품 후기: 판매량이 많고 후기가 괜찮은 상품 위주로 고른다. 후기가 거의 없는 상품은 되도록 뺀다.
3. 가격: 같은 상품이나 거의 같은 상품을 몇 군데 비교한다. 비교한 것보다 너무 비싼 곳은 뺀다. 너무 싼데 후기가 나쁜 것도 뺀다.
4. 후보마다 판매점 정보(shop_text: 판매점 이름·주문량·평점 등 화면 글)와 가격 비교 한 줄(price_note: 예 "비슷한 상품 ¥35~¥48 중 ¥39")을 남긴다."""
MAX_CRITERIA = 4000


def effective_criteria(settings: models.PddSettings) -> str:
    return (settings.pick_criteria or "").strip() or DEFAULT_PICK_CRITERIA


def settings_out(settings: models.PddSettings) -> dict:
    return {
        "pick_prompt": settings.pick_prompt,
        # 사람이 고친 기준(비면 기본 기준을 쓴다)과 기본 기준
        "pick_criteria": settings.pick_criteria or "",
        "default_pick_criteria": DEFAULT_PICK_CRITERIA,
    }


class SettingsIn(BaseModel):
    # 고르기 기본 기준. 빈 글자면 기본으로 되돌린다. 보내지 않으면(None) 그대로 둔다.
    pick_criteria: str | None = Field(None, max_length=MAX_CRITERIA)


@router.get("/pdd/settings")
def read_settings(user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    settings = get_settings(session, user)
    session.commit()
    return settings_out(settings)


@router.put("/pdd/settings")
def write_settings(
    body: SettingsIn, user: models.User = Depends(require_admin), session: Session = Depends(get_session)
) -> dict:
    settings = get_settings(session, user)
    if body.pick_criteria is not None:
        text = body.pick_criteria.strip()
        settings.pick_criteria = "" if text == DEFAULT_PICK_CRITERIA else text
    session.commit()
    return settings_out(settings)


# ---------------------------------------------------------------- 후보 형식 검사


def goods_url(raw: object) -> tuple[str, str] | None:
    """핀둬둬 상품 링크면 (정리한 링크, goods_id). 아니면 None."""
    if not isinstance(raw, str) or len(raw) > 2000:
        return None
    try:
        parts = urlsplit(raw.strip())
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("https", "http") or host not in PDD_HOSTS or parts.username or parts.port:
        return None
    if not parts.path.startswith("/goods"):
        return None
    ids = parse_qs(parts.query).get("goods_id", [])
    if len(ids) != 1 or not ids[0].isdigit() or len(ids[0]) > 30:
        return None
    return f"https://mobile.yangkeduo.com/goods.html?goods_id={ids[0]}", ids[0]


def _text(value: object, limit: int) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


# 후보 사진: 핀둬둬 계열 https 주소만 받는다(사진은 서버에 저장하지 않고 주소만 둔다).
IMAGE_HOSTS = ("yangkeduo.com", "pinduoduo.com", "pddpic.com", "pddugc.com")
MAX_IMAGES = 10


def pdd_image(value: object) -> str:
    """핀둬둬 계열 https 사진 주소면 그대로, 아니면 빈 글자."""
    text = _text(value, 500)
    try:
        parts = urlsplit(text)
    except ValueError:
        return ""
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or parts.username or not any(host == h or host.endswith("." + h) for h in IMAGE_HOSTS):
        return ""
    return text


def clean_images(first: object, more: object) -> list[str]:
    """대표 사진 + 사진 목록을 합쳐 핀둬둬 계열 주소만, 중복 없이, 최대 10장."""
    out: list[str] = []
    for value in [first, *(more if isinstance(more, list) else [])][: MAX_IMAGES * 3]:
        url = pdd_image(value)
        if url and url not in out:
            out.append(url)
        if len(out) >= MAX_IMAGES:
            break
    return out


def _price(value: object) -> Decimal | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        value = value.replace("¥", "").replace("￥", "").replace(",", "").strip()
    try:
        price = Decimal(str(value)).quantize(CENT)
    except (InvalidOperation, ValueError):
        return None
    return price if Decimal("0") < price < MAX_PRICE else None


def _options(value: object) -> list[str]:
    """고를 수 있는 옵션 목록. 글자 목록이나 {색상: .., 사이즈: ..} 목록을 받아 '흰색 / L' 모양 글자로 만든다."""
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value[:MAX_OPTIONS]:
        if isinstance(item, dict):
            text = " / ".join(_text(v, 60) for v in item.values() if _text(v, 60))
        else:
            text = _text(item, 100)
        text = text[:100]
        if text and text not in out:
            out.append(text)
    return out


def _image_fields(item: dict) -> dict:
    images = clean_images(item.get("image_url"), item.get("images"))
    return {"image_url": images[0] if images else "", "images_json": json.dumps(images, ensure_ascii=False)}


def clean_candidates(raw: object, limit: int) -> tuple[list[dict], int]:
    """연결기 결과의 후보 목록을 검사한다. (받은 후보, 버린 개수)."""
    if not isinstance(raw, list):
        return [], 0
    kept: list[dict] = []
    seen: set[str] = set()
    dropped = 0
    for item in raw[: MAX_CANDIDATES * 3]:
        if not isinstance(item, dict):
            dropped += 1
            continue
        link = goods_url(item.get("url"))
        if link is None:
            dropped += 1
            continue
        url, goods_id = link
        if goods_id in seen or len(kept) >= limit:
            dropped += 1
            continue
        seen.add(goods_id)
        kept.append(
            {
                "url": url,
                "goods_id": goods_id,
                "title": _text(item.get("title"), 300),
                "name_ko": _text(item.get("name_ko"), NAME_KO_MAX),
                **_image_fields(item),
                "price_cny": _price(item.get("price_cny")),
                "options_json": json.dumps(_options(item.get("options")), ensure_ascii=False),
                "sales_text": _text(item.get("sales_text"), 100),
                "rating_text": _text(item.get("rating_text"), 50),
                "seller": _text(item.get("seller"), 200),
                "reason": _text(item.get("reason"), 1000),
                "shop_text": _text(item.get("shop_text"), 300),
                "price_note": _text(item.get("price_note"), 300),
            }
        )
    return kept, dropped


def stopped(session: Session, job: models.Job, status: str, result: dict, what: str, url: str, kept: int = 0) -> None:
    """작업이 멈췄을 때 주인에게 알린다. 로그인·보안 확인이면 관리자에게 알렸다고 말한다(관리자 알림은 공용 jobs가 보냄).
    kept: 멈추기 전에 목록에 남긴 후보 수(고르기)."""
    if result.get("need_admin"):
        left = f" 그 전에 고른 {kept}개는 목록에 있어요." if kept else ""
        common.tell(session, job.owner_id, f"{what}가 멈췄어요", common.NEED_ADMIN + left, url)
    elif status == "needs_check":
        common.tell(session, job.owner_id, f"{what} 확인이 필요해요", "확인이 필요해서 멈췄어요.", url)
    else:
        # 원문(작업 메시지)은 관리자에게만. 어머니에게는 '아들에게 알렸어요'까지만(docs/ui-guide.md 화면 말)
        common.tell(session, job.owner_id, f"{what}가 멈췄어요", common.STOPPED, url)
        common.notify_admins_once(session, f"{what}가 멈췄어요", job.message or job.kind)


def save_candidates(session: Session, pick: models.PickRequest, job: models.Job, raw: object) -> tuple[int, int]:
    """연결기가 보낸 후보를 걸러 목록에 넣는다. (넣은 수, 버린 수)."""
    kept, dropped = clean_candidates(raw, MAX_CANDIDATES * 3)
    # 다시 고르기: 이미 본 상품(exclude_goods_ids)은 서버에서도 거른다
    exclude = jobs.loads(job.payload).get("exclude_goods_ids")
    exclude = {str(g) for g in exclude} if isinstance(exclude, list) else set()
    fresh = [v for v in kept if v["goods_id"] not in exclude]
    dropped += len(kept) - len(fresh)
    limit = min(pick.max_count, MAX_CANDIDATES)
    dropped += max(0, len(fresh) - limit)
    kept = fresh[:limit]
    for values in kept:
        session.add(models.Candidate(pick_id=pick.id, owner_id=pick.owner_id, **values))
    return len(kept), dropped


# [다시 고르기]가 뺀 후보 id. 작업 payload에 두고, 새로 고른 것 없이 끝나면 되돌린다.
REPICK_REMOVED = "repick_removed_ids"


def restore_repicked(session: Session, job: models.Job, pick: models.PickRequest) -> int:
    """이번 다시 고르기가 뺀 후보를 목록에 되돌린다(지운 것·산 것은 상태가 달라 빠진다). 한 번만 한다."""
    payload = jobs.loads(job.payload)
    ids = payload.pop(REPICK_REMOVED, None)
    if not ids:
        return 0
    job.payload = json.dumps(payload, ensure_ascii=False)
    rows = session.scalars(
        select(models.Candidate).where(
            models.Candidate.owner_id == job.owner_id,
            models.Candidate.id.in_(ids),
            models.Candidate.status == "removed",
        )
    ).all()
    for c in rows:
        c.status = "new"
        c.pick_id = pick.id  # 화면은 마지막 고르기만 보인다
    return len(rows)


def handle_pick_result(session: Session, job: models.Job, status: str, result: dict) -> None:
    pick = session.scalar(select(models.PickRequest).where(models.PickRequest.job_id == job.id))
    if pick is None or pick.owner_id != job.owner_id:
        return
    if status != "done":
        # 로그인·보안 확인으로 멈췄어도 그 전에 다 읽은 후보는 목록에 남긴다(2026-12-02 사용자: 멈추면 다 없어짐)
        kept = 0
        if result.get("stage") in ("security", "login") and result.get("candidates"):
            kept, dropped = save_candidates(session, pick, job, result.get("candidates"))
            # 후보 원본은 남기지 않는다(이미 표에 들어갔다). 종류·화면 글 같은 관리자용 값은 둔다
            rest = {k: v for k, v in result.items() if k != "candidates"}
            job.result = json.dumps({**rest, "kept": kept, "dropped": dropped}, ensure_ascii=False)
            if kept:
                job.message = f"{job.message} 그 전에 고른 {kept}개는 목록에 남겼어요."[:2000]
        restore_repicked(session, job, pick)
        stopped(session, job, status, result, "고르기", "/pick", kept)
        return
    kept, dropped = save_candidates(session, pick, job, result.get("candidates"))
    # 화면에 보일 요약. 받은 후보 원본은 남기지 않는다(이미 표에 들어갔다).
    # 관리자용: 사람을 기다린 결과·횟수·시간(분), 이어 고르기가 실패한 까닭(연결기 PickWaits)
    notes = {k: result[k] for k in ("wait", "waits", "wait_min", "error") if k in result}
    job.result = json.dumps({"stage": "picked", "kept": kept, "dropped": dropped, **notes}, ensure_ascii=False)
    if kept:
        common.tell(session, job.owner_id, "고르기가 끝났어요", f"후보 {kept}개를 골랐어요. 살 것을 체크하고 앱에서 찜해요.", "/pick")
    else:
        back = restore_repicked(session, job, pick)
        body = "조건에 맞는 물건을 찾지 못했어요." + (" 전에 고른 물건은 그대로 뒀어요." if back else "")
        common.tell(session, job.owner_id, "고르기가 끝났어요", body, "/pick")


jobs.on_result(PICK_KIND, handle_pick_result)


def late_pick_block(session: Session, job: models.Job, status: str, result: dict) -> str:
    """신호가 끊긴 뒤 늦게 온 고르기 결과를 넣지 않을 까닭. 화면은 마지막 고르기만 보이므로 새로 시작했으면 넣지 않는다."""
    pick = session.scalar(select(models.PickRequest).where(models.PickRequest.job_id == job.id))
    if pick is not None and session.scalar(
        select(models.PickRequest.id).where(models.PickRequest.owner_id == pick.owner_id, models.PickRequest.id > pick.id).limit(1)
    ) is None:
        return ""
    found = result.get("candidates")
    return f"그 사이 고르기를 새로 시작했어요(후보 {len(found) if isinstance(found, list) else 0}개)."


jobs.on_late_result(PICK_KIND, late_pick_block)


# ---------------------------------------------------------------- 장바구니 불러오기(pdd_cart_import)


def clean_cart(raw: object) -> tuple[list[dict], int]:
    """장바구니 줄 검사. 옵션·수량은 장바구니 값으로 미리 채운다. 같은 goods_id+옵션은 하나만. (받은 줄, 버린 수)."""
    if not isinstance(raw, list):
        return [], 0
    kept: list[dict] = []
    seen: set[tuple[str, str]] = set()
    dropped = 0
    for item in raw[: MAX_CANDIDATES * 3]:
        link = goods_url(item.get("url")) if isinstance(item, dict) else None
        if link is None:
            dropped += 1
            continue
        url, goods_id = link
        option = _text(item.get("option"), 100)
        qty = item.get("qty", 1)
        if isinstance(qty, bool) or not isinstance(qty, int) or not 1 <= qty <= MAX_QTY:
            qty = 1
        key = (goods_id, option)
        if key in seen or len(kept) >= MAX_CANDIDATES:
            dropped += 1
            continue
        seen.add(key)
        kept.append(
            {
                "url": url,
                "goods_id": goods_id,
                "title": _text(item.get("title"), 300),
                "name_ko": _text(item.get("name_ko"), NAME_KO_MAX),
                **_image_fields(item),
                "price_cny": _price(item.get("price_cny")),
                "options_json": json.dumps([option] if option else [], ensure_ascii=False),
                "shop_text": _text(item.get("shop_text"), 300),
                "reason": CART_REASON,
                "chosen_option": option,
                "chosen_qty": qty,
            }
        )
    return kept, dropped


def handle_cart_result(session: Session, job: models.Job, status: str, result: dict) -> None:
    pick = session.scalar(select(models.PickRequest).where(models.PickRequest.job_id == job.id))
    if pick is None or pick.owner_id != job.owner_id:
        return
    if status != "done":
        stopped(session, job, status, result, "장바구니 불러오기", "/pick")
        return
    kept, dropped = clean_cart(result.get("items"))
    # '진행 중 목록' = 아직 결제하지 않고 빼지도 않은 후보(new). 앞 고르기의 것도 이 목록으로 옮겨 화면에서 사라지지 않게 한다.
    waiting = session.scalars(
        select(models.Candidate).where(
            models.Candidate.owner_id == pick.owner_id,
            models.Candidate.status == "new",
            models.Candidate.pick_id != pick.id,
        )
    ).all()
    for c in waiting:
        c.pick_id = pick.id
    have = {(c.goods_id, c.chosen_option) for c in waiting}
    added = skipped = 0
    for values in kept:
        if (values["goods_id"], values["chosen_option"]) in have:
            skipped += 1
            continue
        session.add(models.Candidate(pick_id=pick.id, owner_id=pick.owner_id, **values))
        added += 1
    job.result = json.dumps(
        {"stage": "cart_imported", "added": added, "already": skipped, "dropped": dropped}, ensure_ascii=False
    )
    body = f"{added}개를 목록에 넣었어요." + (f" 이미 있던 {skipped}개는 넣지 않았어요." if skipped else "")
    common.tell(session, job.owner_id, "장바구니를 불러왔어요", body, "/pick")
    # 장바구니 화면에는 작은 사진 한 장뿐이다. 사진 1장 이하 후보는 상품 페이지에서 큰 사진을 더 가져온다(자동).
    session.flush()
    owner = session.get(models.User, job.owner_id)
    if owner is not None and owner.aside_profile:
        from app.pdd import images  # 순환 불러오기를 피하려고 여기서

        images.enqueue_for_pick(session, owner, pick)


jobs.on_result(CART_KIND, handle_cart_result)


# ---------------------------------------------------------------- 고르기 API


class PickIn(BaseModel):
    prompt: str = Field(min_length=1, max_length=2000)
    max_count: int = Field(10, ge=1, le=MAX_CANDIDATES)
    # 용도는 받지 않는다(2026-11-27 사용자: 고르기는 개인용). 판매용은 구매 목록에서 주문서마다 바꾼다.

class CandidatePatch(BaseModel):
    status: Literal["new", "removed"] | None = None
    chosen_option: str | None = Field(None, max_length=200)
    chosen_qty: int | None = Field(None, ge=1, le=MAX_QTY)


def _image_list(c: models.Candidate) -> list[str]:
    try:
        value = json.loads(c.images_json or "[]")
    except ValueError:
        value = []
    images = [v for v in value if isinstance(v, str)] if isinstance(value, list) else []
    if not images and c.image_url:
        images = [c.image_url]
    return images[:MAX_IMAGES]


CART_REASON = "장바구니에 담아 둔 물건"


def _source(c: models.Candidate) -> dict:
    """카드에 작게 보일 출처: 장바구니 / 고르기(요청 문구)."""
    if c.reason == CART_REASON:
        return {"source": "cart", "source_text": "장바구니"}
    prompt = c.pick.prompt if c.pick is not None else ""
    if not prompt or prompt == CART_PROMPT:
        return {"source": "pick", "source_text": "고르기"}
    return {"source": "pick", "source_text": f"고르기: {prompt[:30]}"}


def candidate_out(c: models.Candidate) -> dict:
    return {
        "id": c.id,
        "pick_id": c.pick_id,
        "url": c.url,
        "goods_id": c.goods_id,
        "title": c.title,
        "name_ko": c.name_ko,
        "image_url": c.image_url,
        "images": _image_list(c),
        "price_cny": _money(c.price_cny),
        "options": jobs.loads('{"o":' + (c.options_json or "[]") + "}").get("o", []),
        "sales_text": c.sales_text,
        "rating_text": c.rating_text,
        "seller": c.seller,
        "reason": c.reason,
        "shop_text": c.shop_text,
        "price_note": c.price_note,
        "status": c.status,
        **_source(c),
        "chosen_option": c.chosen_option,
        "chosen_qty": c.chosen_qty,
        "order_id": c.order_id,
        # 앱 찜: ''(아직) / opened(앱에서 열어 봄) / wished(찜됨) / missing(찜 안 됨)
        "wish_status": c.wish_status or "",
        "wish_price_cny": _money(c.wish_price_cny),
        "wish_checked_at": c.wish_checked_at.isoformat() if c.wish_checked_at else None,
    }


def active_pick_job(session: Session, user: models.User) -> models.Job | None:
    """진행 중인 고르기 또는 장바구니 불러오기(둘 다 후보 목록을 만든다)."""
    return session.scalar(
        select(models.Job)
        .where(
            models.Job.owner_id == user.id,
            models.Job.kind.in_((PICK_KIND, CART_KIND)),
            models.Job.status.in_(jobs.ACTIVE),
        )
        .limit(1)
    )


def pick_block(session: Session, user: models.User) -> str:
    """[고르기]·[장바구니 불러오기]를 막는 이유(어머니 말). 없으면 빈 글자.

    PC(연결기)가 꺼져 있어도 막지 않는다. 작업은 줄에 남아 있다가 켜지면 돌고, 오래 꺼져 있으면 공용 쪽이 관리자에게 알린다.
    """
    if not user.aside_profile:
        return common.PROFILE_MISSING
    if active_pick_job(session, user):
        return "고르기가 이미 진행 중이에요."
    return ""


def check_can_start(session: Session, user: models.User) -> None:
    if active_pick_job(session, user):
        raise HTTPException(409, "고르기가 이미 진행 중이에요.")
    if not user.aside_profile:
        common.notify_admins_once(session, "자동 도우미 프로필이 없어요", f"{user.display_name or user.username} 계정")
        session.commit()
        raise HTTPException(400, common.PROFILE_MISSING_SENT)


def _own_pick(session: Session, user: models.User, pick_id: int) -> models.PickRequest:
    pick = session.scalar(
        select(models.PickRequest)
        .where(models.PickRequest.id == pick_id, models.PickRequest.owner_id == user.id)
        .options(selectinload(models.PickRequest.candidates))
    )
    if pick is None:
        raise HTTPException(404, "고르기를 찾지 못했어요")
    return pick


# 다른 모듈이 더하는 칸: 고르기마다 산 물건(pick_orders.py, pick_extras), 화면 전체에 금액 합계·찜 확인(state_extras).
pick_extras: list = []
state_extras: list = []


def pick_out(session: Session, pick: models.PickRequest) -> dict:
    job = session.get(models.Job, pick.job_id) if pick.job_id else None
    out = {
        "id": pick.id,
        "prompt": pick.prompt,
        "max_count": pick.max_count,
        "purpose": pick.purpose,
        "created_at": pick.created_at.isoformat() if pick.created_at else None,
        "job": jobs.job_out(job) if job else None,
        "candidates": [candidate_out(c) for c in pick.candidates if c.status != "deleted"],
    }
    for extra in pick_extras:
        out.update(extra(session, pick))
    return out


def state(session: Session, user: models.User, pick: models.PickRequest | None) -> dict:
    settings = get_settings(session, user)
    agent = agent_state()
    out = {
        "pick": pick_out(session, pick) if pick else None,
        "agent_online": agent["online"],
        "has_aside_profile": bool(user.aside_profile),
        "is_admin": bool(user.is_admin),
        "pick_block": pick_block(session, user),
        "settings": settings_out(settings),
        **common.agent_notice(user),
    }
    if out["pick"]:
        out["pick"]["job"] = common.job_view(out["pick"]["job"], user)
    for extra in state_extras:
        out.update(extra(session, user))
    return out


@router.post("/picks", status_code=201)
def create_pick(body: PickIn, user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    jobs.mark_stale(session)
    check_can_start(session, user)
    prompt = body.prompt.strip()
    if not prompt:
        raise HTTPException(400, "요청사항을 적어 주세요.")
    settings = get_settings(session, user)
    settings.pick_prompt = prompt
    pick = models.PickRequest(owner_id=user.id, prompt=prompt, max_count=body.max_count, purpose="personal")
    session.add(pick)
    session.flush()
    job = jobs.enqueue(
        session,
        user,
        PICK_KIND,
        {"pick_id": pick.id, "criteria": effective_criteria(settings), "prompt": prompt, "max_count": body.max_count},
    )
    pick.job_id = job.id
    session.commit()
    return state(session, user, _own_pick(session, user, pick.id))


@router.post("/picks/cart", status_code=201)
def import_cart(user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    """[장바구니 불러오기]: 자동 도우미가 핀둬둬 장바구니를 읽기만 해서 후보로 넣는다. 장바구니는 지우거나 바꾸지 않는다."""
    jobs.mark_stale(session)
    check_can_start(session, user)
    pick = models.PickRequest(owner_id=user.id, prompt=CART_PROMPT, max_count=MAX_CANDIDATES, purpose="personal")
    session.add(pick)
    session.flush()
    job = jobs.enqueue(session, user, CART_KIND, {"pick_id": pick.id})
    pick.job_id = job.id
    session.commit()
    return state(session, user, _own_pick(session, user, pick.id))


@router.get("/picks/current")
def current_pick(user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    jobs.mark_stale(session)
    pick_id = session.scalar(
        select(models.PickRequest.id)
        .where(models.PickRequest.owner_id == user.id)
        .order_by(models.PickRequest.id.desc())
        .limit(1)
    )
    if pick_id:
        # 취소는 결과 처리 함수를 부르지 않는다. 화면을 읽을 때 되돌린다
        latest = session.get(models.PickRequest, pick_id)
        job = session.get(models.Job, latest.job_id) if latest.job_id else None
        if job and job.status == "cancelled" and restore_repicked(session, job, latest):
            session.commit()
            session.expire_all()
    result = state(session, user, _own_pick(session, user, pick_id) if pick_id else None)
    session.commit()
    return result


@router.get("/picks/{pick_id}")
def read_pick(pick_id: int, user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    result = state(session, user, _own_pick(session, user, pick_id))
    session.commit()
    return result


@router.patch("/picks/candidates/{candidate_id}")
def patch_candidate(
    candidate_id: int,
    body: CandidatePatch,
    user: models.User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    c = session.get(models.Candidate, candidate_id)
    if c is None or c.owner_id != user.id or c.status == "deleted":
        raise HTTPException(404, "후보를 찾지 못했어요")
    if c.status == "ordered":
        raise HTTPException(409, "이미 주문서가 된 물건은 바꿀 수 없어요.")
    if body.status is not None:
        c.status = body.status
    if body.chosen_option is not None:
        option = body.chosen_option.strip()
        options = candidate_out(c)["options"]
        if option and options and option not in options:
            raise HTTPException(400, "목록에 없는 색상·사이즈예요.")
        c.chosen_option = option
    if body.chosen_qty is not None:
        c.chosen_qty = body.chosen_qty
    session.commit()
    return candidate_out(c)
