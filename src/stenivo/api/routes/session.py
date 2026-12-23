"""Recording controls and the live event stream."""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import logging
from urllib.parse import urlsplit

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status
from pydantic import BaseModel

from stenivo.api.deps import ServicesDep
from stenivo.api.security import ALLOWED_HOSTS
from stenivo.domain.session import KeepRequest, SessionSnapshot, StartRequest
from stenivo.storage.errors import NotFoundError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["session"])

WS_PROTOCOL = "stenivo"
WS_NOT_FOUND = 4404
PING_SECONDS = 20.0


class ActiveSession(BaseModel):
    meeting_id: str | None


@router.get("/session")
async def active_session(services: ServicesDep) -> ActiveSession:
    """Which meeting (if any) is recording now; drives the global REC indicator."""
    return ActiveSession(meeting_id=services.sessions.active_meeting_id)


@router.get("/meetings/{meeting_id}/session")
async def get_session(services: ServicesDep, meeting_id: str) -> SessionSnapshot:
    return await services.sessions.snapshot(meeting_id)


@router.post("/meetings/{meeting_id}/session/start")
async def start(
    services: ServicesDep, meeting_id: str, body: StartRequest | None = None
) -> SessionSnapshot:
    return await services.sessions.start(meeting_id, body or StartRequest())


@router.post("/meetings/{meeting_id}/session/pause")
async def pause(services: ServicesDep, meeting_id: str) -> SessionSnapshot:
    return await services.sessions.pause(meeting_id)


@router.post("/meetings/{meeting_id}/session/resume")
async def resume(services: ServicesDep, meeting_id: str) -> SessionSnapshot:
    return await services.sessions.resume(meeting_id)


@router.post("/meetings/{meeting_id}/session/stop")
async def stop(services: ServicesDep, meeting_id: str) -> SessionSnapshot:
    return await services.sessions.stop(meeting_id)


@router.post("/meetings/{meeting_id}/session/keep")
async def keep(
    services: ServicesDep, meeting_id: str, body: KeepRequest | None = None
) -> SessionSnapshot:
    """The meeting hasn't ended: answer "has the meeting ended?" (M17)."""
    request = body or KeepRequest()
    return await services.sessions.keep(meeting_id, stop_asking=request.stop_asking)


@router.post("/meetings/{meeting_id}/session/record-everything")
async def record_everything(services: ServicesDep, meeting_id: str) -> SessionSnapshot:
    """Record everything this Mac plays instead of one app, without stopping (M23)."""
    return await services.sessions.record_everything(meeting_id)


@router.post("/meetings/{meeting_id}/session/finish")
async def finish(services: ServicesDep, meeting_id: str) -> SessionSnapshot:
    return await services.sessions.finish(meeting_id)


# ------------------------------------------------------------------ WebSocket


def _origin_allowed(origin: str | None) -> bool:
    """Browsers always send Origin; only pages served from this machine may connect."""
    if origin is None:
        return True  # non-browser client (tests, CLI); the token still applies
    host = urlsplit(origin).hostname
    return host in ALLOWED_HOSTS


def _token_from_protocols(websocket: WebSocket) -> str | None:
    """Browsers can't set headers on WebSockets, so the token rides in
    Sec-WebSocket-Protocol as ``["stenivo", "<token>"]`` (never in the URL)."""
    raw = websocket.headers.get("sec-websocket-protocol", "")
    protocols = [p.strip() for p in raw.split(",") if p.strip()]
    if len(protocols) == 2 and protocols[0] == WS_PROTOCOL:
        return protocols[1]
    return None


@router.websocket("/meetings/{meeting_id}/events")
async def events(websocket: WebSocket, meeting_id: str) -> None:
    services = websocket.app.state.services
    token = websocket.app.state.settings.session_token.get_secret_value()
    supplied = _token_from_protocols(websocket)
    if (
        not _origin_allowed(websocket.headers.get("origin"))
        or supplied is None
        or not hmac.compare_digest(supplied.encode(), token.encode())
    ):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    try:
        snapshot = await services.sessions.snapshot(meeting_id)
    except NotFoundError:
        await websocket.close(code=WS_NOT_FOUND)
        return
    subscription = services.hub.subscribe(meeting_id)
    await websocket.accept(subprotocol=WS_PROTOCOL)
    receiver: asyncio.Task[None] | None = None
    try:
        await websocket.send_json(
            {"type": "hello", "seq": services.hub.seq, "snapshot": snapshot.model_dump(mode="json")}
        )
        receiver = asyncio.create_task(_drain_client(websocket))
        while not receiver.done():
            try:
                event = await asyncio.wait_for(subscription.queue.get(), PING_SECONDS)
            except TimeoutError:
                await websocket.send_json({"type": "ping", "seq": services.hub.seq})
                continue
            await websocket.send_json(event)
            if event.get("type") == "resync":
                break  # client fell too far behind; it reconnects and refetches
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        if receiver is not None:
            receiver.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await receiver
        services.hub.unsubscribe(subscription)
        with contextlib.suppress(RuntimeError):
            await websocket.close()


async def _drain_client(websocket: WebSocket) -> None:
    """Read (and ignore) client messages so a disconnect is noticed promptly."""
    with contextlib.suppress(WebSocketDisconnect, RuntimeError):
        while True:
            await websocket.receive_text()
