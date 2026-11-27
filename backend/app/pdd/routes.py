"""핀둬둬 쪽 API. pdd 에이전트가 채운다. 주소는 /api/orders/..., /api/pdd/... 를 쓴다."""

from fastapi import APIRouter

router = APIRouter(prefix="/api")
