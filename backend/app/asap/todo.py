"""처음 화면 할 일(에이셉 쪽). app/push_routes.py의 register_todo('asap', ...)로 등록한다.

level: action(사람이 누를 것) / warn(확인할 것) / wait(기다리는 중). 글에는 상자 이름('11월 29일 상자 · 물건 N개')만 넣는다(묶음번호·개인정보 없음).
"""

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app import models
from app.asap import service, status, upload
from app.push_routes import register_todo

EDITABLE = ("draft", "excel_made")
# 홈 순서(2026-11-29 사용자, push_routes): 배송비 결제 10 → 창고 사진 20 → 결제 기다림 30(pdd) → 아직 안 보낸 것 40 → 받았나요? 50
PRIORITY_READY = 35  # 신청 준비 끝(상자를 다 만들었으니 아직 안 보낸 것보다 먼저)
PRIORITY_LOOSE = 40
PRIORITY_OTHERS = 1  # 관리자: 다른 사람이 기다리는 확인. '살펴봐 주세요' 가운데 맨 위


def owner_name(user: models.User) -> str:
    return user.display_name or user.username


def _others_todo(session: Session, admin: models.User) -> list[dict]:
    """관리자 처음 화면: 다른 사람의 상자 가운데 신청됐는지 모르게 끝난 것."""
    rows = session.scalars(
        select(models.Bundle)
        .where(models.Bundle.owner_id != admin.id, models.Bundle.status.in_(EDITABLE))
        .order_by(models.Bundle.id)
    ).all()
    items = []
    for bundle in rows:
        owner = session.get(models.User, bundle.owner_id)
        if owner is None or upload.help_needed(session, bundle) != upload.HELP_UNKNOWN:
            continue
        items.append(
            {
                "title": f"{owner_name(owner)}님 상자가 에이셉에 신청됐는지 확인해 주세요",
                "detail": service.box_name(bundle),
                "url": f"/bundles/{bundle.id}",
                "level": "warn",
                "priority": PRIORITY_OTHERS,
                "button": "확인하러 가기",
            }
        )
    return items


def asap_todo(session: Session, user: models.User) -> list[dict]:
    items: list[dict] = _others_todo(session, user) if user.is_admin else []
    bundles = session.scalars(
        select(models.Bundle)
        .where(models.Bundle.owner_id == user.id, models.Bundle.status.in_(EDITABLE))
        .order_by(models.Bundle.id)
    ).all()
    for bundle in bundles:
        state = upload.job_state(upload.latest_job(session, bundle))
        if state is None or bundle.asap_request_no:
            continue
        url = f"/bundles/{bundle.id}"
        name = service.box_name(bundle)
        view = state["view"]
        if view == "ready":
            items.append(
                {
                    "title": "에이셉 신청 준비가 끝났어요. [신청하기]를 눌러요",
                    "detail": name,
                    "url": url,
                    "level": "action",
                    "priority": PRIORITY_READY,
                    "button": "신청하러 가기",
                }
            )
        elif view in ("waiting", "running"):
            items.append(
                {"title": "에이셉에 신청서를 채우는 중이에요", "detail": f"{name} · 끝나면 알림이 와요", "url": url, "level": "wait"}
            )
        elif view == "needs_check" and not user.is_admin:
            # 관리자가 확인한다. 주인은 할 일이 없다
            items.append(
                {"title": "에이셉에 신청됐는지 확인하고 있어요", "detail": f"{name} · 다시 누르지 마세요", "url": url, "level": "wait"}
            )
        elif view == "needs_check":
            items.append(
                {"title": "에이셉에 신청됐는지 확인이 필요해요", "detail": f"{name}", "url": url, "level": "warn"}
            )
        elif view in ("failed", "already_applied", "rejected"):
            items.append(
                {"title": "에이셉 신청서 채우기가 멈췄어요", "detail": name, "url": url, "level": "warn", "button": "상자 보기"}
            )

    loose_orders = session.scalars(
        select(models.Order).where(
            models.Order.owner_id == user.id,
            models.Order.purpose == "personal",
            models.Order.bundle_id.is_(None),
            models.Order.status.in_(service.BUNDLEABLE_ORDER_STATUSES),
            # 에이셉 신청 내역에서 아직 찾아보지 않은 주문(pdd common.needs_asap_match)은 이미 신청한 것일 수 있어 뺀다
            or_(models.Order.tracking_no == "", models.Order.asap_checked_at.is_not(None)),
        )
    ).all()
    loose = len(loose_orders)
    loose_items = sum(len(o.items) for o in loose_orders) or loose
    if loose:
        items.append(
            {
                "title": f"아직 안 보낸 물건 {loose_items}개",
                "detail": "상자 하나로 모아 에이셉에 보낼까요?",
                "url": "/bundles",
                "level": "action",
                "priority": PRIORITY_LOOSE,
                "button": "상자 만들기",
            }
        )

    # 에이셉에 신청한 뒤(배송내역): 입고 사진 확인, 배송비 결제, 받았는지 확인
    items.extend(status.shipment_todo(session, user))

    has_any = bool(bundles) or loose > 0
    if has_any and settings_missing(session.get(models.AsapSettings, user.id)):
        items.append(
            {
                "title": "신청 정보가 비었어요",
                "detail": "받는 사람·주소·개인통관고유부호를 적어 주세요",
                "url": "/asap/settings",
                "level": "warn",
                "button": "적으러 가기",
            }
        )
    return items


def settings_missing(settings: models.AsapSettings | None) -> bool:
    if settings is None or not settings.personal_customs_no:
        return True
    return bool(service.check_recipient(service.recipient_of(settings)))


register_todo("asap", asap_todo)
