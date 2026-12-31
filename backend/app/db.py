from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings

_url = get_settings().database_url
_is_sqlite = _url.startswith("sqlite")

engine = create_engine(
    _url,
    pool_pre_ping=True,
    hide_parameters=True,  # DB 오류 글(서버 기록)에 저장하던 값(받는 사람, 통관번호 등)을 찍지 않는다
    connect_args={"check_same_thread": False} if _is_sqlite else {"connect_timeout": 3},
)
SessionLocal = sessionmaker(engine, expire_on_commit=False)

if _is_sqlite:

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_connection, _record):  # pragma: no cover - 연결 설정
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


class Base(DeclarativeBase):
    pass


ALEMBIC_INI = Path(__file__).resolve().parent.parent / "alembic.ini"


def init_db() -> None:
    """스키마를 최신으로 올린다(alembic upgrade head). 앱 시작 때 부른다."""
    from alembic import command
    from alembic.config import Config

    if _is_sqlite:
        db_file = engine.url.database
        if db_file and db_file != ":memory:":
            Path(db_file).parent.mkdir(parents=True, exist_ok=True)
    config = Config(str(ALEMBIC_INI))
    config.set_main_option("script_location", str(ALEMBIC_INI.parent / "alembic"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")


def get_session() -> Iterator[Session]:
    with SessionLocal() as session:
        yield session
