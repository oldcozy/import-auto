"""관리자가 남의 상자를 연 것과 누른 것의 기록(bundle_help_logs, 이슈 #48).

- 언제, 누가, 어느 상자, 무엇만 남긴다. 이름·주소·통관번호 같은 내용은 적지 않는다.
- 화면은 저절로 새로 고친다. 이어 보는 동안은 한 줄이고(last_at만 옮긴다), VISIT_MINUTES 넘게 쉬었다 다시 열면 새 줄이다.
- 저장(commit)은 부르는 쪽이 한다: 누른 일과 그 기록이 함께 남거나 함께 없어진다.
"""

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models
from app.agent import jobs

OPEN = "open"  # 상자를 엶
EXCEL = "excel"  # 엑셀을 받음
APPLIED = "applied"  # [에이셉에 올렸어요]
NOT_IN_ASAP = "not_in_asap"  # [에이셉에 없음]

VISIT_MINUTES = 10
TOUCH_SECONDS = 60  # 이어 보는 동안 last_at을 이보다 자주 쓰지 않는다


def record(session: Session, admin: models.User, bundle: models.Bundle, action: str) -> None:
    now = jobs.now()
    session.add(
        models.BundleHelpLog(
            at=now, last_at=now, admin_id=admin.id, owner_id=bundle.owner_id,
            bundle_id=bundle.id, bundle_no=bundle.bundle_no, action=action,
        )
    )


def _last_open(session: Session, admin: models.User, bundle: models.Bundle) -> models.BundleHelpLog | None:
    log = models.BundleHelpLog
    return session.scalar(
        select(log)
        .where(
            log.admin_id == admin.id,
            log.owner_id == bundle.owner_id,
            log.bundle_id == bundle.id,
            log.bundle_no == bundle.bundle_no,
            log.action == OPEN,
        )
        .order_by(log.id.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )


def opened(session: Session, admin: models.User, bundle: models.Bundle) -> None:
    """상자를 연 것을 남긴다. 이어 보는 중이면 새 줄을 만들지 않는다."""
    now = jobs.now()

    def new_visit(last: models.BundleHelpLog | None) -> bool:
        return last is None or now - last.last_at > timedelta(minutes=VISIT_MINUTES)

    last = _last_open(session, admin, bundle)
    if new_visit(last):
        jobs._lock(session)  # 화면이 한꺼번에 두 번 물어도 한 줄
        last = _last_open(session, admin, bundle)
        if new_visit(last):
            record(session, admin, bundle, OPEN)
    elif now - last.last_at >= timedelta(seconds=TOUCH_SECONDS):
        last.last_at = now
