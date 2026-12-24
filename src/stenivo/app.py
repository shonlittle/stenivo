"""FastAPI application factory."""

from __future__ import annotations

import asyncio
import contextlib
import html
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.middleware.trustedhost import TrustedHostMiddleware

from stenivo import __version__
from stenivo.api.routes import (
    action_items,
    calendar,
    chat,
    devices,
    export,
    followup,
    imports,
    library_chat,
    llm,
    meetings,
    notes,
    prep,
    retention,
    session,
    system,
    templates,
    topics,
    transcription,
)
from stenivo.api.routes import (
    reminders as reminder_routes,
)
from stenivo.api.routes import settings as settings_routes
from stenivo.api.security import ALLOWED_HOSTS, TokenAuthMiddleware
from stenivo.audio.backend import AudioBackend
from stenivo.chat.service import ChatError
from stenivo.config import Settings, ensure_data_dirs
from stenivo.domain.session import InvalidTransitionError
from stenivo.secrets import SecretStore, SecretStoreError
from stenivo.services import Overrides, Services
from stenivo.session.importer import UploadError
from stenivo.storage.errors import ConflictError, InvalidReferenceError, NotFoundError

logger = logging.getLogger(__name__)

TOKEN_META = "stenivo-token"  # noqa: S105 - meta tag name, not a secret

_SECURITY_HEADERS = {
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}

_NO_FRONTEND_PAGE = """<!doctype html><html><head><title>Stenivo</title></head>
<body style="font-family: system-ui; padding: 2rem">
<h1>Stenivo</h1>
<p>The API is running, but the frontend has not been built.</p>
<p>For development run <code>scripts/dev.sh</code>; otherwise
<code>cd frontend &amp;&amp; npm run build</code>.</p></body></html>"""


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        for name, value in _SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response


def create_app(
    settings: Settings | None = None,
    *,
    secret_store: SecretStore | None = None,
    audio_backend: AudioBackend | None = None,
    overrides: Overrides | None = None,
) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        ensure_data_dirs(settings)
        services = await Services.start(settings, secret_store, audio_backend, overrides)
        app.state.services = services
        retention = asyncio.create_task(services.retention.run_forever(), name="retention")
        reminders = asyncio.create_task(services.reminders.run_forever(), name="reminders")
        logger.info("Stenivo started", extra={"version": __version__})
        try:
            yield
        finally:
            for task in (retention, reminders):
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            await services.stop()
            logger.info("Stenivo stopped")

    app = FastAPI(
        title="Stenivo",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.settings = settings

    # Order: last added runs first. Host check → token check → headers.
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(TokenAuthMiddleware, token=settings.session_token.get_secret_value())
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)

    for router in (
        system.router,
        meetings.router,
        settings_routes.router,
        templates.router,
        devices.router,
        transcription.router,
        session.router,
        imports.router,
        notes.router,
        action_items.router,
        chat.router,
        followup.router,
        prep.router,
        topics.router,
        topics.meeting_router,
        library_chat.router,
        llm.router,
        calendar.router,
        reminder_routes.router,
        export.router,
        retention.router,
    ):
        app.include_router(router)
    _install_error_handlers(app)
    _mount_frontend(app, settings)
    return app


def _install_error_handlers(app: FastAPI) -> None:
    def handler(status_code: int):
        async def handle(_: Request, exc: Exception) -> Response:
            return JSONResponse({"detail": str(exc)}, status_code=status_code)

        return handle

    app.add_exception_handler(NotFoundError, handler(404))
    app.add_exception_handler(ConflictError, handler(409))
    app.add_exception_handler(InvalidTransitionError, handler(409))
    app.add_exception_handler(InvalidReferenceError, handler(422))
    app.add_exception_handler(SecretStoreError, handler(503))

    app.add_exception_handler(UploadError, handler(422))

    async def chat_error(_: Request, exc: Exception) -> Response:
        if not isinstance(exc, ChatError):  # pragma: no cover - registered for ChatError only
            raise exc
        return JSONResponse({"detail": str(exc), "code": exc.code}, status_code=exc.status_code)

    app.add_exception_handler(ChatError, chat_error)


def _mount_frontend(app: FastAPI, settings: Settings) -> None:
    """Serve the built SPA, injecting the session token into index.html."""
    dist = settings.frontend_dist.resolve()
    index = dist / "index.html"
    token = html.escape(settings.session_token.get_secret_value(), quote=True)

    def index_response() -> Response:
        if not index.is_file():
            return HTMLResponse(_NO_FRONTEND_PAGE)
        page = index.read_text(encoding="utf-8").replace(
            "</head>", f'<meta name="{TOKEN_META}" content="{token}" />\n</head>', 1
        )
        return HTMLResponse(page, headers={"Cache-Control": "no-store"})

    @app.get("/", include_in_schema=False)
    async def root() -> Response:  # pyright: ignore[reportUnusedFunction]
        return index_response()

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> Response:  # pyright: ignore[reportUnusedFunction]
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404)
        candidate = _safe_child(dist, path)
        if candidate is not None and candidate.is_file() and candidate != index:
            return FileResponse(candidate)
        return index_response()


def _safe_child(root: Path, relative: str) -> Path | None:
    """Resolve ``relative`` under ``root``; None if it escapes ``root``."""
    candidate = (root / relative).resolve()
    return candidate if candidate.is_relative_to(root) else None
