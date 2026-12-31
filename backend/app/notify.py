"""휴대폰 앱 알림(웹 푸시). 공용(메인 담당). 기능 쪽은 notify()와 notify_admins()만 부른다.

    from app import notify
    notify.notify(session, user, "고르기가 끝났어요", "후보 8개를 골랐어요", "/pick")
    notify.notify_admins(session, "핀둬둬 로그인이 풀렸어요", "Aside에서 다시 로그인해 주세요", "/")

- 알림을 못 보내도(키 없음, 구독 없음, 네트워크 오류) 예외를 내지 않는다. 앱 흐름을 막지 않는다.
- 만료된 구독(404/410)은 지운다.
- 알림 글에 통관번호·주소·전화 같은 개인정보를 넣지 않는다.
- 키 만들기: python -m app.notify keys  → .env에 VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY를 넣는다.
"""

import json
import logging
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models
from app.config import get_settings

logger = logging.getLogger("app")
# 보낸 결과 한 줄(수만). 운영의 uvicorn은 "app" 기록을 경고부터 보이므로 이 기록만 INFO 출력 자리를 따로 둔다
sent_logger = logging.getLogger("app.push")
sent_logger.setLevel(logging.INFO)
if not sent_logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(levelname)s [%(name)s] %(message)s"))
    sent_logger.addHandler(_handler)
_sent_for_tests: list[dict] = []  # 테스트에서 보낸 알림을 확인하려고 남긴다(키가 없을 때만)


def enabled() -> bool:
    s = get_settings()
    return bool(s.vapid_public_key and s.vapid_private_key)


def _send_one(sub: models.PushSubscription, payload: dict) -> str:
    """'ok' / 'gone'(구독 만료) / 'error'."""
    from pywebpush import WebPushException, webpush

    s = get_settings()
    try:
        webpush(
            subscription_info={"endpoint": sub.endpoint, "keys": {"p256dh": sub.p256dh, "auth": sub.auth}},
            data=json.dumps(payload, ensure_ascii=False),
            vapid_private_key=s.vapid_private_key,
            vapid_claims={"sub": s.vapid_subject},
            timeout=10,
        )
        return "ok"
    except WebPushException as e:
        status = getattr(e.response, "status_code", None)
        if status in (404, 410):
            return "gone"
        logger.warning("알림을 보내지 못했어요(%s)", status)
        return "error"
    except Exception as e:  # 네트워크 등. 오류 글에는 기기 주소가 들어 있을 수 있어 종류만 남긴다
        logger.warning("알림을 보내지 못했어요(%s)", type(e).__name__)
        return "error"


def notify(session: Session, user: models.User | int, title: str, body: str = "", url: str = "/") -> int:
    """그 사람의 모든 기기로 보낸다. 보낸 기기 수를 돌려준다."""
    user_id = user if isinstance(user, int) else user.id
    payload = {"title": title[:80], "body": body[:200], "url": url if url.startswith("/") else "/"}
    if not enabled():
        _sent_for_tests.append({"user_id": user_id, **payload})
        return 0
    subs = session.scalars(select(models.PushSubscription).where(models.PushSubscription.user_id == user_id)).all()
    counts = {"ok": 0, "gone": 0, "error": 0}
    for sub in subs:
        result = _send_one(sub, payload)
        counts[result] += 1
        if result == "gone":
            session.delete(sub)
    session.flush()
    if subs:
        sent_logger.info("알림 보냄: 기기 %d, 성공 %d, 만료 %d, 실패 %d", len(subs), counts["ok"], counts["gone"], counts["error"])
    return counts["ok"]


def notify_admins(session: Session, title: str, body: str = "", url: str = "/") -> int:
    admins = session.scalars(select(models.User).where(models.User.is_admin.is_(True), models.User.active.is_(True))).all()
    return sum(notify(session, admin, title, body, url) for admin in admins)


def generate_keys() -> tuple[str, str]:
    """(공개키, 개인키) — 둘 다 base64url. 공개키는 브라우저 구독에, 개인키는 서버 서명에 쓴다."""
    import base64

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    private = key.private_numbers().private_value.to_bytes(32, "big")
    public = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)

    def b64(b: bytes) -> str:
        return base64.urlsafe_b64encode(b).rstrip(b"=").decode()

    return b64(public), b64(private)


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if args[:1] == ["keys"]:
        public, private = generate_keys()
        print(f"VAPID_PUBLIC_KEY={public}")
        print(f"VAPID_PRIVATE_KEY={private}")
        return 0
    print("사용법: python -m app.notify keys")
    return 2


if __name__ == "__main__":
    sys.exit(main())
