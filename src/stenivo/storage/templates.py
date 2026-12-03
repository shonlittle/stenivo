"""Template persistence. Built-in templates are upserted from code at startup,
so improving a built-in needs no migration; user templates (Phase 2) are rows."""

from __future__ import annotations

from sqlalchemy import select

from stenivo.domain.template import BUILTIN_TEMPLATES, Template, TemplateDefinition
from stenivo.storage import models as m
from stenivo.storage.db import Database
from stenivo.storage.errors import NotFoundError


class TemplateRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def sync_builtins(self) -> None:
        async with self._db.session() as session, session.begin():
            for template in BUILTIN_TEMPLATES:
                row = await session.get(m.Template, template.id)
                if row is None:
                    session.add(_row(template))
                elif row.version < template.version:
                    fresh = _row(template)
                    for field in ("name", "description", "definition_json", "version"):
                        setattr(row, field, getattr(fresh, field))

    async def list(self) -> list[Template]:
        async with self._db.session() as session:
            rows = await session.scalars(
                select(m.Template).order_by(m.Template.is_builtin.desc(), m.Template.name)
            )
            return [_model(row) for row in rows]

    async def get(self, template_id: str) -> Template:
        async with self._db.session() as session:
            row = await session.get(m.Template, template_id)
            if row is None:
                raise NotFoundError(f"Template {template_id} not found")
            return _model(row)


def _row(template: Template) -> m.Template:
    return m.Template(
        id=template.id,
        name=template.name,
        description=template.description,
        definition_json=template.definition.model_dump(mode="json"),
        is_builtin=template.is_builtin,
        version=template.version,
    )


def _model(row: m.Template) -> Template:
    return Template(
        id=row.id,
        name=row.name,
        description=row.description,
        is_builtin=row.is_builtin,
        version=row.version,
        definition=TemplateDefinition.model_validate(row.definition_json),
    )
