from __future__ import annotations

from fastapi import APIRouter, Response, status

from stenivo.api.deps import ServicesDep
from stenivo.domain.template import GENERAL_TEMPLATE, Template, TemplateDuplicate, TemplatePatch

router = APIRouter(prefix="/api/templates", tags=["templates"])


@router.get("")
async def list_templates(services: ServicesDep) -> list[Template]:
    return await services.templates.list()


@router.post("", status_code=status.HTTP_201_CREATED)
async def duplicate_template(services: ServicesDep, body: TemplateDuplicate) -> Template:
    return await services.templates.duplicate(body)


@router.get("/{template_id}")
async def get_template(services: ServicesDep, template_id: str) -> Template:
    return await services.templates.get(template_id)


@router.patch("/{template_id}")
async def update_template(services: ServicesDep, template_id: str, body: TemplatePatch) -> Template:
    return await services.templates.update(template_id, body)


@router.delete("/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_template(services: ServicesDep, template_id: str) -> Response:
    await services.templates.delete(template_id)
    view = await services.settings.get()
    if view.values.default_template_id == template_id and "default_template_id" not in view.locked:
        await services.settings.update({"default_template_id": GENERAL_TEMPLATE.id})
    return Response(status_code=status.HTTP_204_NO_CONTENT)
