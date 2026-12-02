"""정해진 시각에 할 일(공용, 메인 담당). 기능 쪽은 register()로 등록만 한다.

    from app import schedule
    schedule.register("pdd_auto_import", ["08:00", "12:30", "19:00"], run)   # run(session) — 작업을 줄 세우는 정도로 짧게

- 서버 시각(서버 노트북, 한국 시간) 기준. 1분마다 확인하고, 그 시각이 지난 뒤 처음 확인할 때 한 번 돈다
  (서버가 그 시각에 꺼져 있었으면 켜진 뒤 같은 날 안에 한 번 돈다).
- 같은 날 같은 시각은 한 번만 돈다. 돈 시각은 파일(`SCHEDULE_STATE`, 기본 data/schedule.json: DB와 같은 볼륨)에 남겨
  서버를 다시 켜도 이미 돈 시각은 다시 돌지 않는다(2026-12-02: 자동 배포로 다시 켤 때마다 가져오기·상태 읽기가
  한 번씩 더 돌던 것). 파일을 못 읽거나 못 쓰면 메모리만 쓴다(그때는 다시 켠 뒤 한 번 더 돌 수 있다).
- 등록한 함수가 실패해도 다른 일과 서버는 계속 돈다.
"""

import json
import logging
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import get_settings

logger = logging.getLogger("app")

Task = Callable[[Session], None]
_tasks: dict[str, tuple[list[str], Task]] = {}
_done: dict[str, str] = {}  # name → 마지막으로 돈 "YYYY-MM-DD HH:MM"
_SLOT = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d$")
_state_path: Path | None = Path(get_settings().schedule_state) if get_settings().schedule_state else None
_loaded = False


def _load() -> None:
    """파일에 남긴 '돈 시각'을 한 번 읽는다. 모양이 다른 값은 버린다."""
    global _loaded
    if _loaded:
        return
    _loaded = True
    if _state_path is None:
        return
    try:
        saved = json.loads(_state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(saved, dict):
        for name, slot in saved.items():
            if isinstance(name, str) and isinstance(slot, str) and _SLOT.match(slot) and name not in _done:
                _done[name] = slot


def _save() -> None:
    if _state_path is None:
        return
    try:
        _state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = _state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(_done, ensure_ascii=False), encoding="utf-8")
        tmp.replace(_state_path)
    except OSError:
        logger.warning("정해진 일 기록을 못 썼어요: %s", _state_path, exc_info=True)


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
    _load()
    ran = []
    for name, (_, fn) in list(_tasks.items()):
        slot = due(name, now)
        if slot is None:
            continue
        _done[name] = slot
        _save()
        try:
            fn(session)
            session.commit()
            ran.append(name)
        except Exception:
            session.rollback()
            logger.warning("정해진 일 실패: %s", name, exc_info=True)
    return ran


def reset_for_tests(state_path: Path | None = None) -> None:
    """메모리 기록을 비운다. 테스트는 기본으로 파일을 쓰지 않는다(state_path를 주면 그 파일을 쓴다)."""
    global _state_path, _loaded
    _done.clear()
    _state_path = state_path
    _loaded = False
