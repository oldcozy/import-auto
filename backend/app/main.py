import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI

from app import auth, backup_check, schedule  # noqa: F401 (backup_check: 백업 확인 일 등록)
from app.config import get_settings
from app.agent import jobs
from app.agent.qr_login import router as qr_login_router
from app.agent.routes import router as agent_router
from app.asap.routes import router as asap_router
from app.agent.routes import check_offline
from app.db import SessionLocal, init_db
from app.push_routes import router as push_router
from app.pdd.routes import router as pdd_router
from app.request_guard import RequestGuard


WATCH_SECONDS = 60


def _watch_once() -> None:
    try:
        with SessionLocal() as session:
            check_offline(session)
            if jobs.mark_stale(session):  # 연결기가 죽은 채면 화면을 열지 않아도 닫고 알린다
                session.commit()
            if get_settings().schedule_enabled:
                schedule.tick(session)
    except Exception:
        logging.getLogger("app").warning("연결기 확인 실패", exc_info=True)


async def _watch_agent(stop: asyncio.Event) -> None:
    """1분마다: 연결기가 꺼져 있는지 보고(기다리는 작업이 있을 때만 관리자에게 알림), 신호가 끊긴 작업을 닫고,
    정해진 시각의 일(app/schedule.py)을 돌린다."""
    while True:
        with suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), WATCH_SECONDS)
        if stop.is_set():
            return
        # DB와 웹 푸시(휴대폰마다 최대 10초)는 다른 스레드에서: 그동안에도 화면은 답한다
        await asyncio.to_thread(_watch_once)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    stop = asyncio.Event()
    task = asyncio.create_task(_watch_agent(stop))
    yield
    stop.set()
    await task  # 도는 중인 확인은 마치고 끈다


app = FastAPI(title="import-auto", lifespan=lifespan)
app.add_middleware(RequestGuard)
app.include_router(auth.router)
app.include_router(agent_router)
app.include_router(qr_login_router)
app.include_router(push_router)
app.include_router(pdd_router)
app.include_router(asap_router)


@app.get("/api/health")
def health() -> dict:
    return {"ok": True}
