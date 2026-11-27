"""에이셉 쪽 API. asap 에이전트가 채운다. 주소는 /api/bundles/..., /api/asap/... 를 쓴다."""

from fastapi import APIRouter

router = APIRouter(prefix="/api")
