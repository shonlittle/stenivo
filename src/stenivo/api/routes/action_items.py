"""Action items across meetings (M14). Edits go through the notes routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from stenivo.api.deps import ServicesDep
from stenivo.domain.action_items import ActionItemPage, ActionItemQuery

router = APIRouter(prefix="/api/action-items", tags=["action-items"])


@router.get("")
async def list_action_items(
    services: ServicesDep, query: Annotated[ActionItemQuery, Query()]
) -> ActionItemPage:
    return await services.action_items.list(query)


@router.get("/owners")
async def action_item_owners(services: ServicesDep) -> list[str]:
    return await services.action_items.owners()
