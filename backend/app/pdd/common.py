"""pdd 쪽 공용 도우미: 알림 보내기, 화면에 보일 막는 이유(어머니 말)와 관리자용 기술 설명.

화면 말(docs/tasks/launch.md C-13~15): 연결기 → 'PC', Aside → '자동 도우미', 트래킹 번호 → '운송장 번호',
영문상품명·품목번호 → '영문 이름·품목'. 어머니가 할 수 없는 일(프로필, 토큰, 연결기 켜기)은 어머니 화면에 설명하지 않고
관리자(is_admin)에게만 admin_detail로 보인다.
"""

from decimal import Decimal, InvalidOperation

from sqlalchemy.orm import Session

from app import models, notify
from app.agent.routes import agent_state
from app.config import get_settings as app_settings

PROFILE_MISSING = "자동 도우미 준비가 아직 안 됐어요."
PROFILE_MISSING_SENT = "자동 도우미 준비가 아직 안 됐어요."
PROFILE_DETAIL = "이 계정의 users.aside_profile이 비어 있어요. 관리자 화면이나 python -m app.users로 정해 주세요."
OFFLINE = "PC가 꺼져 있어요. PC가 켜지면 바로 시작해요."
OFFLINE_DETAIL = "연결기(scripts/agent.py serve)가 1분 넘게 서버에 연락하지 않았어요. 작업은 줄에 남아 있다가 켜지면 돌아요."
NEED_ADMIN = "핀둬둬 로그인이나 보안 확인이 필요해서 멈췄어요."
WAIT_HINT = "화면을 닫아도 돼요. 끝나면 알림이 와요."
# 작업이 멈췄을 때 어머니에게 보이는 말. 원문(작업 메시지)은 관리자에게만(admin_detail, 관리자 알림)
STOPPED = "잠시 멈췄어요."

# 묶음 status 중 에이셉에 신청한 뒤(순서는 models.Bundle 주석). 이 묶음에 든 주문은 세관 신고가 끝났으므로
# 구매 목록의 '묶음 안 됨'·'영문 이름·품목 확인'과 홈 할 일에서 뺀다(docs/tasks/asap-match.md).
APPLIED_STATUSES = ("applied", "arrived", "payment_wait", "shipping_paid", "shipped", "received")
# 이미 에이셉에 신청한 주문 찾기(asap 담당 작업). pdd는 가져오기 뒤 줄 세우기만 한다.
ASAP_MATCH_KIND = "asap_match"
# 사람이 지운 주문은 행을 남겨 다음 가져오기에 되살아나지 않게 한다(이슈 #49). status는 'deleted:<지우기 전 status>'.
DELETED_PREFIX = "deleted:"
NOT_DELETED = ~models.Order.status.startswith(DELETED_PREFIX)


def is_deleted(order: models.Order) -> bool:
    return order.status.startswith(DELETED_PREFIX)


def usd_per_cny() -> Decimal:
    """150달러 알림에 쓰는 환율(config.usd_per_cny). 못 읽으면 0이고, 0이면 달러 합계를 보이지 않는다."""
    try:
        return Decimal(str(app_settings().usd_per_cny))
    except (InvalidOperation, ValueError):
        return Decimal("0")


def krw_per_cny() -> Decimal:
    """원화 환산(화면 '약 ○원'용, config.krw_per_cny). 없거나 못 읽으면 0."""
    try:
        return Decimal(str(getattr(app_settings(), "krw_per_cny", 0) or 0))
    except (InvalidOperation, ValueError):
        return Decimal("0")


def back_to_pick_ok(order: models.Order) -> bool:
    """옛 [결제하기](2026-12-02에 지움)에서 결제를 누르지 않고 멈춘 고르기 주문인가. 이런 주문은 [고르기로 되돌리기]만 된다.
    눌렀을 수 있는 주문(needs_check)과 결제된 주문은 아니다."""
    return order.status == "failed" and order.source == "pick" and order.approved_total_cny is not None


def is_applied(order: models.Order) -> bool:
    """에이셉에 신청한 묶음에 든 주문인가."""
    return order.bundle is not None and order.bundle.status in APPLIED_STATUSES


def needs_asap_match(order: models.Order) -> bool:
    """운송장이 있고 묶음이 없는데 아직 에이셉 신청 내역에서 찾아보지 않은 주문(asap_match 대상)."""
    return bool(order.tracking_no) and order.bundle_id is None and order.asap_checked_at is None


def tell(session: Session, owner_id: int, title: str, body: str = "", url: str = "/") -> None:
    """작업 주인에게 알림을 보낸다. 개인정보(주소·전화·통관번호)는 넣지 않는다. 실패해도 흐름을 막지 않는다."""
    try:
        notify.notify(session, owner_id, title, body[:150], url)
    except Exception:  # 알림은 덤이다
        pass


def notify_admins_once(session: Session, title: str, body: str) -> None:
    try:
        notify.notify_admins(session, title, body[:150], "/")
    except Exception:
        pass


def agent_notice(user: models.User) -> dict:
    """PC(연결기)·자동 도우미(프로필) 상태를 어머니 말로. 관리자에게는 기술 설명을 더한다."""
    online = agent_state()["online"]
    notice = ""
    detail = ""
    if not user.aside_profile:
        notice, detail = PROFILE_MISSING, PROFILE_DETAIL
    elif not online:
        notice, detail = OFFLINE, OFFLINE_DETAIL
    out = {"agent_notice": notice}
    if user.is_admin:
        out["admin_detail"] = detail
    return out


def job_view(job_out: dict | None, user: models.User) -> dict | None:
    """작업 상태를 화면용으로: 멈춘 작업(failed·needs_check)은 어머니 말로 바꾸고, 원래 글은 관리자에게만.
    로그인·보안 확인이면 NEED_ADMIN, 그 밖에는 STOPPED(예: '연결기를 다시 켜는 사이에 끊김' 같은 원문을 숨김)."""
    if job_out is None:
        return None
    result = job_out.get("result") or {}
    if job_out.get("status") in ("failed", "needs_check"):
        view = {**job_out, "message": NEED_ADMIN if result.get("need_admin") else STOPPED}
        if user.is_admin:
            view["admin_detail"] = job_out.get("message", "")
        return view
    return job_out
