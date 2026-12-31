"""알린 시각 기록(공용). 서버를 다시 켜도 같은 알림이 되풀이되지 않게 파일에 남긴다(2026-12-31: 합칠 때마다 다시 켜진다).

- 파일은 정해진 일 기록(`SCHEDULE_STATE`) 옆의 alerts.json이다(DB와 같은 볼륨). 그 파일의 모양은 건드리지 않는다.
- 파일을 못 읽거나 못 쓰면 메모리만 쓴다(그때는 다시 켠 뒤 한 번 더 알릴 수 있다).
"""

import json
import logging
import math
import threading
from pathlib import Path

from app.config import get_settings

logger = logging.getLogger("app")


def _default_path() -> Path | None:
    state = get_settings().schedule_state
    return Path(state).with_name("alerts.json") if state else None


_told: dict[str, float] = {}  # 무엇 → 알린 시각(time.time())
_path: Path | None = _default_path()
_loaded = False
_lock = threading.Lock()  # 요청 스레드와 1분 확인 스레드가 함께 쓴다


def _load() -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    if _path is None:
        return
    try:
        saved = json.loads(_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return
    except (OSError, ValueError, RecursionError):
        logger.warning("알린 기록을 못 읽었어요: %s", _path, exc_info=True)
        return
    if isinstance(saved, dict):
        for key, at in saved.items():
            if type(at) in (int, float) and 0 <= at < math.inf and key not in _told:
                _told[key] = at


def _save() -> None:
    if _path is None:
        return
    try:
        _path.parent.mkdir(parents=True, exist_ok=True)
        tmp = _path.with_suffix(".tmp")
        tmp.write_text(json.dumps(_told), encoding="utf-8")
        tmp.replace(_path)
    except OSError:
        logger.warning("알린 기록을 못 썼어요: %s", _path, exc_info=True)


def at(key: str) -> float | None:
    """알린 시각. 알린 적이 없으면(또는 forget했으면) None."""
    with _lock:
        _load()
        return _told.get(key)


def mark(key: str, now: float) -> None:
    with _lock:
        _load()
        _told[key] = now
        _save()


def forget(key: str) -> None:
    with _lock:
        _load()
        if _told.pop(key, None) is not None:
            _save()


def reset_for_tests(path: Path | None = None) -> None:
    """메모리 기록을 비운다(서버를 다시 켠 것처럼). path를 주면 그 파일을 쓴다."""
    global _path, _loaded
    _told.clear()
    _path = path
    _loaded = False
