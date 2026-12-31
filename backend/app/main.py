import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI

from app import auth, backup_check, schedule  # noqa: F401 (backup_check: 백업 확인 일 등록)
from app.config import get_settings
from app.agent.qr_login import router as qr_login_router
from app.agent.routes import router as agent_router
from app.asap.routes import router as asap_router
from app.agent.routes import check_offline
from app.db import SessionLocal, init_db
from app.push_routes import router as push_router
from app.pdd.routes import router as pdd_router


async def _watch_agent() -> None:
    """1분마다: 연결기가 꺼져 있는지 보고(기다리는 작업이 있을 때만 관리자에게 알림), 정해진 시각의 일(app/schedule.py)을 돌린다."""
    while True:
        await asyncio.sleep(60)
        try:
            with SessionLocal() as session:
                check_offline(session)
                if get_settings().schedule_enabled:
                    schedule.tick(session)
        except Exception:
            logging.getLogger("app").warning("연결기 확인 실패", exc_info=True)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    task = asyncio.create_task(_watch_agent())
    yield
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


app = FastAPI(title="import-auto", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(agent_router)
app.include_router(qr_login_router)
app.include_router(push_router)
app.include_router(pdd_router)
app.include_router(asap_router)


@app.get("/api/health")
def health() -> dict:
    return {"ok": True}
