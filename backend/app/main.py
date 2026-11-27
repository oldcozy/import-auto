from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import auth
from app.agent.routes import router as agent_router
from app.asap.routes import router as asap_router
from app.db import init_db
from app.pdd.routes import router as pdd_router


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="import-auto", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(agent_router)
app.include_router(pdd_router)
app.include_router(asap_router)


@app.get("/api/health")
def health() -> dict:
    return {"ok": True}
