"""Local-only access control.

The server listens on loopback, but any web page in the user's browser can
still send requests to localhost. Two checks stop that:

- Host header must be a loopback name (defeats DNS rebinding).
- Every ``/api`` request except ``/api/health`` must carry the per-launch
  session token, which only the page Stenivo serves can read (cross-origin
  pages cannot, and CORS is not enabled).
"""

from __future__ import annotations

import hmac

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp

ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
PUBLIC_API_PATHS = frozenset({"/api/health"})
TOKEN_HEADER = "x-stenivo-token"  # noqa: S105 - header name, not a secret


def extract_token(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.headers.get(TOKEN_HEADER)


class TokenAuthMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: ASGIApp, token: str) -> None:
        super().__init__(app)
        self._token = token.encode()

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        path = request.url.path
        if path.startswith("/api") and path not in PUBLIC_API_PATHS:
            supplied = extract_token(request)
            if supplied is None or not hmac.compare_digest(supplied.encode(), self._token):
                return JSONResponse({"detail": "Missing or invalid session token"}, status_code=401)
        return await call_next(request)
