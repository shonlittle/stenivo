"""User settings and write-only provider credentials."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Body, HTTPException, Response, status

from stenivo.api.deps import ServicesDep
from stenivo.domain.mcp_access import McpClientConfig
from stenivo.domain.user_settings import CredentialIn, CredentialStatus, SettingsView
from stenivo.mcp.config import mcp_client_config
from stenivo.secrets import Provider

router = APIRouter(prefix="/api/settings", tags=["settings"])

RETENTION_FIELDS = frozenset({"audio_retention_days", "meeting_retention_days"})
# Start reminders (M20) depend on these: check the calendar again at once.
REMINDER_FIELDS = frozenset(
    {"calendar_enabled", "calendar_ids", "start_reminders", "reminder_lead_minutes"}
)


@router.get("")
async def get_settings(services: ServicesDep) -> SettingsView:
    return await services.settings.get()


@router.patch("")
async def update_settings(
    services: ServicesDep, body: Annotated[dict[str, Any], Body()]
) -> SettingsView:
    """Partial update. ``null`` resets a field to its default."""
    try:
        view = await services.settings.update(body)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if RETENTION_FIELDS & body.keys():
        services.retention.kick()  # apply the new retention now, not tomorrow
    if REMINDER_FIELDS & body.keys():
        services.reminders.kick()
    return view


@router.get("/mcp-config")
async def mcp_config(services: ServicesDep) -> McpClientConfig:
    """What to paste into Claude Desktop or Claude Code (M21): a path, no secrets."""
    return mcp_client_config(services.env)


@router.get("/credentials")
async def credential_status(services: ServicesDep) -> list[CredentialStatus]:
    return services.credentials.status()


@router.put("/credentials/{provider}", status_code=status.HTTP_204_NO_CONTENT)
async def set_credential(services: ServicesDep, provider: Provider, body: CredentialIn) -> Response:
    services.credentials.set(provider, body.api_key)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/credentials/{provider}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_credential(services: ServicesDep, provider: Provider) -> Response:
    services.credentials.delete(provider)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
