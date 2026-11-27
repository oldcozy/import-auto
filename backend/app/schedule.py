"""정해진 시각에 할 일(공용, 메인 담당). 기능 쪽은 register()로 등록만 한다.

    from app import schedule
    schedule.register("pdd_auto_import", ["08:00", "12:30", "19:00"], run)   # run(session) — 작업을 줄 세우는 정도로 짧게

- 서버 시각(서버 노트북, 한국 시간) 기준. 1분마다 확인하고, 그 시각이 지난 뒤 처음 확인할 때 한 번 돈다
  (서버가 그 시각에 꺼져 있었으면 켜진 뒤 같은 날 안에 한 번 돈다).
- 같은 날 같은 시각은 한 번만 돈다. 서버를 다시 켜도 그날 이미 돈 시각은 다시 돌지 않게 jobs 표가 아니라
  schedule_runs 기록(메모리 + 작업 쪽 중복 방지)에 기댄다. 작업 만들기는 jobs.enqueue의 중복 방지로 안전하다.
- 등록한 함수가 실패해도 다른 일과 서버는 계속 돈다.
"""

import logging
from collections.abc import Callable
from datetime import datetime

from sqlalchemy.orm import Session

logger = logging.getLogger("app")

Task = Callable[[Session], None]
_tasks: dict[str, tuple[list[str], Task]] = {}
_done: dict[str, str] = {}  # name → 마지막으로 돈 "YYYY-MM-DD HH:MM"


def register(name: str, times: list[str], fn: Task) -> None:
    for t in times:
        datetime.strptime(t, "%H:%M")  # 형식 확인
    _tasks[name] = (sorted(times), fn)


def due(name: str, now: datetime) -> str | None:
    """지금 돌 차례인 시각 표시("YYYY-MM-DD HH:MM") 또는 None. 오늘 지난 시각 중 가장 늦은 것이 아직 안 돌았으면 그것."""
    times, _ = _tasks[name]
    today = now.strftime("%Y-%m-%d")
    passed = [t for t in times if t <= now.strftime("%H:%M")]
    if not passed:
        return None
    slot = f"{today} {passed[-1]}"
    if name not in _done:
        # 서버가 막 켜졌을 때: 이미 지난 시각을 한꺼번에 돌리지 않고, 마지막 시각 하나만 돈다
        return slot
    return slot if _done[name] < slot else None


def tick(session: Session, now: datetime | None = None) -> list[str]:
    now = now or datetime.now()
    ran = []
    for name, (_, fn) in list(_tasks.items()):
        slot = due(name, now)
        if slot is None:
            continue
        _done[name] = slot
        try:
            fn(session)
            session.commit()
            ran.append(name)
        except Exception:
            session.rollback()
            logger.warning("정해진 일 실패: %s", name, exc_info=True)
    return ran


def reset_for_tests() -> None:
    _done.clear()
