"""들어온 요청을 기능 코드보다 먼저 거른다(main.py가 건다).

- 쓰기 요청(POST·PUT·PATCH·DELETE)은 이 앱 화면에서 보낸 것만 받는다. 브라우저가 붙이는 Sec-Fetch-Site를 먼저 보고,
  없으면 Origin을 요청이 들어온 주소와 견준다. 둘 다 없으면(연결기 등 브라우저가 아닌 것) 가릴 수 없으므로 그대로 둔다.
- 로그인 요청은 본문 크기를 제한한다.
"""

from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from app.config import get_settings

READ_METHODS = {"GET", "HEAD", "OPTIONS"}
LOGIN_PATH = "/api/login"
LOGIN_BODY_LIMIT = 64 * 1024  # auth.LoginIn의 길이 제한까지 채워도 넉넉한 크기

ORIGIN_MESSAGE = "이 앱 화면에서 보낸 요청이 아니라서 받지 않았어요. 앱을 다시 열어 주세요"
SIZE_MESSAGE = "보낸 내용이 너무 커요"


def _host(url: str) -> str:
    try:
        return urlsplit(url).netloc.lower()
    except ValueError:
        return ""


def from_other_site(headers: Headers) -> bool:
    """다른 곳에서 보낸 것이 분명할 때만 True."""
    site = headers.get("sec-fetch-site", "").strip().lower()
    if site in ("same-origin", "none"):
        return False
    if site in ("same-site", "cross-site"):
        return True
    origin = _host(headers.get("origin", ""))
    # 프런트(Next)가 넘기면 Host는 백엔드 주소로 바뀌고 원래 주소는 X-Forwarded-Host에 남는다
    here = headers.get("x-forwarded-host") or headers.get("host", "")
    here = here.split(",")[0].strip().lower()
    if not origin or not here:
        return False
    return origin not in (here, _host(get_settings().public_url))


class RequestGuard:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in READ_METHODS:
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        if from_other_site(headers):
            return await JSONResponse({"detail": ORIGIN_MESSAGE}, 403)(scope, receive, send)
        if scope["path"].rstrip("/") != LOGIN_PATH:
            return await self.app(scope, receive, send)

        # 크기를 적지 않고 나눠 보내는 요청도 있어 실제로 받은 만큼 센다. 넘으면 더 읽지 않는다
        too_big = JSONResponse({"detail": SIZE_MESSAGE}, 413, headers={"Connection": "close"})
        length = headers.get("content-length", "")
        if length.isdigit() and int(length) > LOGIN_BODY_LIMIT:
            return await too_big(scope, receive, send)
        chunks, size, more = [], 0, True
        while more:
            message = await receive()
            if message["type"] != "http.request":  # 받는 중에 끊김
                return None
            chunks.append(message.get("body", b""))
            size += len(chunks[-1])
            more = message.get("more_body", False)
            if size > LOGIN_BODY_LIMIT:
                return await too_big(scope, receive, send)
        body: bytes | None = b"".join(chunks)

        async def replay():
            nonlocal body
            if body is None:
                return await receive()
            message, body = {"type": "http.request", "body": body, "more_body": False}, None
            return message

        return await self.app(scope, replay, send)
