"""알림 구독 API(공용, 메인 담당).

- GET    /api/push/key        → {enabled, public_key}
- POST   /api/push/subscribe  {endpoint, keys: {p256dh, auth}} → 이 기기 구독(이미 있으면 주인만 바꿈)
- POST   /api/push/unsubscribe {endpoint}
- POST   /api/push/test        → 내 기기로 시험 알림
- GET    /api/home             → 처음 화면용: 기능별 할 일 요약을 모은다(각 기능이 todo 함수를 등록), 지금 못 쓰는 사이트
"""

from collections.abc import Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import models, notify
from app.agent import login_check
from app.agent.routes import agent_state
from app.auth import current_user
from app.config import get_settings
from app.db import get_session

router = APIRouter(prefix="/api")

# 처음 화면 할 일: 기능이 todo 함수를 등록한다. 함수(session, user) -> list[dict]
#   dict: {"title": 한 줄, "detail": 작은 글(선택), "url": 누르면 갈 곳, "level": "action"|"wait"|"warn"}
#   "priority": 같은 level 안 순서(작을수록 먼저, 없으면 100), "button": 카드 단추 글(선택, 예: "사진 보기")
TodoFn = Callable[[Session, models.User], list[dict]]
_todo_sources: dict[str, TodoFn] = {}


def register_todo(name: str, fn: TodoFn) -> None:
    _todo_sources[name] = fn


class Keys(BaseModel):
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)


class SubscribeIn(BaseModel):
    endpoint: str = Field(max_length=1000)
    keys: Keys


class UnsubscribeIn(BaseModel):
    endpoint: str = Field(max_length=1000)


@router.get("/push/key")
def push_key(user: models.User = Depends(current_user)) -> dict:
    return {"enabled": notify.enabled(), "public_key": get_settings().vapid_public_key}


@router.post("/push/subscribe")
def subscribe(
    body: SubscribeIn,
    request: Request,
    user: models.User = Depends(current_user),
    session: Session = Depends(get_session),
) -> dict:
    if not body.endpoint.startswith("https://"):
        raise HTTPException(400, "알림 주소가 올바르지 않아요")
    sub = session.scalar(select(models.PushSubscription).where(models.PushSubscription.endpoint == body.endpoint))
    if sub is None:
        sub = models.PushSubscription(endpoint=body.endpoint, user_id=user.id, p256dh="", auth="")
        session.add(sub)
    sub.user_id = user.id
    sub.p256dh = body.keys.p256dh
    sub.auth = body.keys.auth
    sub.user_agent = request.headers.get("user-agent", "")[:300]
    session.commit()
    return {"ok": True}


@router.post("/push/unsubscribe")
def unsubscribe(body: UnsubscribeIn, user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    sub = session.scalar(select(models.PushSubscription).where(models.PushSubscription.endpoint == body.endpoint))
    if sub is not None and sub.user_id == user.id:
        session.delete(sub)
        session.commit()
    return {"ok": True}


@router.post("/push/test")
def push_test(user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    if not notify.enabled():
        raise HTTPException(503, "서버에 알림 키가 없어요. 관리자에게 알려 주세요")
    sent = notify.notify(session, user, "알림이 잘 와요", "이제 고르기·결제·신청 소식을 알려 드릴게요", "/")
    session.commit()
    if sent == 0:
        raise HTTPException(409, "이 기기에서 알림을 켜 주세요")
    return {"sent": sent}


def shipping_summary(session: Session, user: models.User) -> dict:
    """홈 '오는 중' 한 줄: 에이셉에 신청한 뒤 아직 받지 않은 상자 수."""
    rows = session.execute(
        select(models.Bundle.status, func.count())
        .where(models.Bundle.owner_id == user.id)
        .group_by(models.Bundle.status)
    ).all()
    counts = {status: n for status, n in rows}
    from app.asap import service as asap_service, status as asap_status  # 공용 파일이 asap를 늦게 부른다(순환 막기)

    boxes = [
        {"id": b.id, "name": asap_service.box_name(b), "text": asap_status.box_progress(b)}
        for b in asap_status.tracked_bundles(session, user.id)
    ]
    return {
        # 상자마다 한 줄: '11월 29일 상자 · 물건 9개' + '9개 중 8개 창고 도착'(2026-12-01 사용자: 상자 수만 보이면 어색)
        "boxes": boxes,
        "waiting": counts.get("applied", 0),  # 신청함, 창고 도착 기다림
        "in_warehouse": sum(counts.get(s, 0) for s in ("arrived", "payment_wait", "shipping_paid")),
        "to_korea": counts.get("shipped", 0),
    }


@router.get("/home")
def home(user: models.User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    items: list[dict] = []
    for name, fn in _todo_sources.items():
        try:
            for item in fn(session, user) or []:
                items.append({"source": name, **item})
        except Exception:  # 한 기능이 실패해도 처음 화면은 열린다
            items.append({"source": name, "title": "일부 정보를 불러오지 못했어요", "level": "warn", "url": "/"})
    # 같은 level 안에서는 priority(작을수록 먼저)로 줄 세운다. 홈 순서(2026-11-29 사용자):
    # 배송비 결제(10) → 창고 사진 확인(20) → 고른 물건(30) → 아직 안 보낸 물건(40) → 받았나요?(50)
    order = {"action": 0, "warn": 1, "wait": 2}
    items.sort(key=lambda i: (order.get(i.get("level", "wait"), 3), i.get("priority", 100)))
    return {
        "user": {"display_name": user.display_name, "is_admin": user.is_admin},
        "items": items,
        "shipping": shipping_summary(session, user),
        "agent": agent_state(),
        "blocked_sites": login_check.lost_services(session, user),  # 사이트 이름만("pdd", "asap")
        "asap_told": login_check.asap_gave_up(session, user),  # 에이셉 저절로 로그인을 그만두고 관리자에게 알렸는가
        "has_profile": bool(user.aside_profile),
        "push_enabled": notify.enabled(),
    }
