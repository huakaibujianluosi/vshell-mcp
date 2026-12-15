"""streamable-http 传输的共享令牌鉴权中间件。"""

from __future__ import annotations

import secrets
from urllib.parse import parse_qs

from starlette.types import ASGIApp, Receive, Scope, Send

_UNAUTHORIZED_BODY = (
    b'{"error":"unauthorized","hint":"send Authorization: Bearer <token>, '
    b'X-MCP-Token: <token> or ?token=<token>"}'
)


class TokenAuthMiddleware:
    """纯 ASGI 中间件，避免 BaseHTTPMiddleware 干扰 streamable-http 的 SSE 流。

    令牌来源（按优先级）：Authorization: Bearer、X-MCP-Token、URL 查询参数 ?token=。
    """

    def __init__(self, app: ASGIApp, token: str):
        self.app = app
        self._token = token.strip().encode("utf-8")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }
        supplied = ""
        auth = headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            supplied = auth[7:].strip()
        if not supplied:
            supplied = headers.get("x-mcp-token", "").strip()
        if not supplied:
            query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
            supplied = (query.get("token") or [""])[0].strip()

        if supplied and secrets.compare_digest(supplied.encode("utf-8"), self._token):
            await self.app(scope, receive, send)
            return

        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(_UNAUTHORIZED_BODY)).encode("ascii")),
                    (b"www-authenticate", b"Bearer"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": _UNAUTHORIZED_BODY})
