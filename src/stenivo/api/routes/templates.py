from __future__ import annotations

from fastapi import APIRouter

from stenivo.api.deps import ServicesDep
from stenivo.domain.template import Template

router = APIRouter(prefix="/api/templates", tags=["templates"])


@router.get("")
async def list_templates(services: ServicesDep) -> list[Template]:
    return await services.templates.list()


@router.get("/{template_id}")
async def get_template(services: ServicesDep, template_id: str) -> Template:
    return await services.templates.get(template_id)
