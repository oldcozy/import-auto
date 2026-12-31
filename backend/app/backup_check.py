"""DB 백업이 조용히 멈추면 관리자에게 알린다(공용, 메인 담당).

- `scripts/server/backup.sh`가 성공할 때마다 `/app/data/last_backup.json`에 {"at": 시간대가 붙은 시각, "size"}를 남긴다.
- 하루 한 번(09:30) 보고 마지막 성공이 48시간을 넘었으면 알린다. 같은 멈춤으로는 사흘에 한 번까지.
  알림 뒤에 다시 성공하면 새로 센다.
- 성공 기록이 처음부터 없으면 처음 본 시각부터 센다. 기록이 깨졌으면 '모름'이라 알리지 않는다.
- 셈은 `/app/data/backup_check.json`에 남겨 서버를 다시 켜도 알림이 되풀이되지 않는다.
- 운영에서만 돈다: DB가 docker-compose.yml의 운영 DB(/app/data/app.db, backup.sh가 백업하는 파일)일 때만 등록한다.
"""

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app import notify, schedule
from app.config import get_settings

logger = logging.getLogger("app")

DATA_DIR = Path("/app/data")
LAST_BACKUP = "last_backup.json"
STATE = "backup_check.json"
STALE_AFTER = timedelta(hours=48)
REPEAT_DAYS = 3
SCHEDULE_NAME = "backup_check"


def is_production(database_url: str) -> bool:
    url = make_url(database_url)
    return url.get_backend_name() == "sqlite" and url.database == (DATA_DIR / "app.db").as_posix()


def _time(value: object) -> datetime | None:
    """시간대가 붙은 ISO 시각. 아니면 None."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def _read(path: Path) -> dict:
    """JSON 객체. 파일이 없으면 FileNotFoundError, 못 읽거나 모양이 다르면 OSError·ValueError."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("JSON 객체가 아니에요")
    return data


def _save(path: Path, state: dict[str, datetime]) -> None:
    try:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({k: v.isoformat() for k, v in state.items()}), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        logger.warning("백업 확인 기록을 못 썼어요", exc_info=True)


def check(session: Session, now: datetime | None = None, data_dir: Path = DATA_DIR) -> bool:
    """알렸으면 True."""
    now = now or datetime.now().astimezone()
    try:
        saved = _read(data_dir / STATE)
    except (OSError, ValueError):
        saved = {}
    # since: 마지막으로 안 성공 시각(한 번도 없으면 처음 본 시각), alerted: 마지막으로 알린 시각
    state = {key: t for key in ("since", "alerted") if (t := _time(saved.get(key)))}

    try:
        success = _time(_read(data_dir / LAST_BACKUP).get("at"))
        if success is None:
            raise ValueError("성공 시각이 없어요")
        state["since"] = success
    except FileNotFoundError:
        state.setdefault("since", now)
    except (OSError, ValueError):
        logger.warning("백업 성공 기록을 못 읽었어요", exc_info=True)
        return False

    if "alerted" in state and state["since"] > state["alerted"]:
        del state["alerted"]  # 알린 뒤에 다시 성공했다

    alert = now - state["since"] > STALE_AFTER
    if alert and "alerted" in state:
        # 도는 시각이 몇 초씩 달라도 밀리지 않게 날짜로 센다
        alert = (now.date() - state["alerted"].astimezone(now.tzinfo).date()).days >= REPEAT_DAYS
    if alert:
        notify.notify_admins(session, "백업이 멈췄어요", "이틀 넘게 백업이 안 됐어요. 서버 노트북을 확인해 주세요", "/")
        state["alerted"] = now
    _save(data_dir / STATE, state)
    return alert


if is_production(get_settings().database_url):
    schedule.register(SCHEDULE_NAME, ["09:30"], check)
