"""알림을 보낸 결과가 수만 서버 기록에 남는다(이슈 #69). 실제 알림은 보내지 않는다. 값은 모두 가짜다."""

import subprocess
import sys
from pathlib import Path

from app import models, notify
from app.db import SessionLocal
from tests.conftest import make_user

TITLE, BODY, ENDPOINT = "가짜제목", "가짜내용", "https://push.example.com/fake-device"


def subscribe(count: int) -> int:
    user_id = make_user("mom").id
    with SessionLocal() as s:
        for i in range(count):
            s.add(models.PushSubscription(user_id=user_id, endpoint=f"{ENDPOINT}-{i}", p256dh="p", auth="a"))
        s.commit()
    return user_id


def send(user_id: int) -> int:
    with SessionLocal() as s:
        sent = notify.notify(s, user_id, TITLE, BODY)
        s.commit()
        return sent


def test_one_line_with_counts_only(monkeypatch, caplog):
    user_id = subscribe(4)
    answers = iter(["ok", "ok", "gone", "error"])
    monkeypatch.setattr(notify, "enabled", lambda: True)
    monkeypatch.setattr(notify, "_send_one", lambda sub, payload: next(answers))
    assert send(user_id) == 2
    assert [r.getMessage() for r in caplog.records if r.name == "app.push"] == [
        "알림 보냄: 기기 4, 성공 2, 만료 1, 실패 1"
    ]


def test_no_line_without_devices(monkeypatch, caplog):
    user_id = subscribe(0)
    monkeypatch.setattr(notify, "enabled", lambda: True)
    send(user_id)
    assert [r for r in caplog.records if r.name == "app.push"] == []


def test_network_error_log_hides_device_address(monkeypatch, caplog):
    import pywebpush

    def fail(**kwargs):
        raise ConnectionError(f"{ENDPOINT} {TITLE}")

    user_id = subscribe(1)
    monkeypatch.setattr(notify, "enabled", lambda: True)
    monkeypatch.setattr(pywebpush, "webpush", fail)
    send(user_id)
    assert "ConnectionError" in caplog.text and "실패 1" in caplog.text
    assert not [v for v in (ENDPOINT, TITLE, BODY, "mom") if v in caplog.text]


def test_line_is_printed_under_uvicorn_logging():
    """운영처럼 uvicorn의 기록 설정만 있는 새 프로세스에서도 찍힌다."""
    code = (
        "import logging.config, uvicorn.config\n"
        "logging.config.dictConfig(uvicorn.config.LOGGING_CONFIG)\n"
        "from app import notify\n"
        "notify.sent_logger.info('가짜 줄')\n"
    )
    done = subprocess.run([sys.executable, "-X", "utf8", "-c", code], cwd=Path(__file__).resolve().parents[1],
                          capture_output=True, encoding="utf-8", timeout=60)
    assert done.stderr.count("INFO [app.push] 가짜 줄") == 1, done.stderr
