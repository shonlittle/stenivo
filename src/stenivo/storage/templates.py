"""Template persistence.

Built-in templates are upserted from code at startup, so improving a built-in
needs no migration. Custom templates are rows made by duplicating any template
(D28); built-ins are read-only. A meeting's notes use the snapshot it took when
recording started, else its current template, else General.
"""

from __future__ import annotations

import logging

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from stenivo.domain.template import (
    BUILTIN_TEMPLATES,
    GENERAL_TEMPLATE,
    MAX_NAME,
    Template,
    TemplateDefinition,
    TemplateDuplicate,
    TemplatePatch,
    slugify,
)
from stenivo.storage import models as m
from stenivo.storage.db import Database
from stenivo.storage.errors import ConflictError, NotFoundError

logger = logging.getLogger(__name__)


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

    # ----------------------------------------------------------------- reads

    async def list(self) -> list[Template]:
        async with self._db.session() as session:
            rows = await session.scalars(
                select(m.Template).order_by(m.Template.is_builtin.desc(), m.Template.name)
            )
            builtin_order = {t.id: i for i, t in enumerate(BUILTIN_TEMPLATES)}
            templates = [_model(row) for row in rows]
        # Built-ins in their defined order (General first), then custom by name.
        return sorted(
            templates,
            key=lambda t: (not t.is_builtin, builtin_order.get(t.id, 0), t.name.casefold()),
        )

    async def get(self, template_id: str) -> Template:
        async with self._db.session() as session:
            row = await session.get(m.Template, template_id)
            if row is None:
                raise NotFoundError(f"Template {template_id} not found")
            return _model(row)

    async def exists(self, template_id: str) -> bool:
        async with self._db.session() as session:
            return await session.get(m.Template, template_id) is not None

    async def for_meeting(self, meeting_id: str) -> Template:
        """The template a meeting's notes use: its snapshot, else its template."""
        async with self._db.session() as session:
            meeting = await session.get(m.Meeting, meeting_id)
            if meeting is None:
                raise NotFoundError("Meeting not found")
            if meeting.template_snapshot_json is not None:
                return Template.model_validate(meeting.template_snapshot_json)
            if meeting.template_id is None:
                return GENERAL_TEMPLATE
            row = await session.get(m.Template, meeting.template_id)
            return _model(row) if row is not None else GENERAL_TEMPLATE

    # ---------------------------------------------------------------- writes

    async def take_snapshot(self, meeting_id: str) -> Template:
        """Freeze the meeting's template the first time it records (D28)."""
        template = await self.for_meeting(meeting_id)
        async with self._db.session() as session, session.begin():
            await session.execute(
                update(m.Meeting)
                .where(m.Meeting.id == meeting_id, m.Meeting.template_snapshot_json.is_(None))
                .values(template_snapshot_json=template.model_dump(mode="json"))
                .execution_options(synchronize_session=False)
            )
        return template

    async def duplicate(self, data: TemplateDuplicate) -> Template:
        source = await self.get(data.from_id)
        name = data.name or _copy_name(source.name)
        async with self._db.session() as session, session.begin():
            template_id = await _free_id(session, slugify(name))
            template = Template(
                id=template_id,
                name=name,
                description=source.description,
                is_builtin=False,
                version=1,
                definition=source.definition,
            )
            session.add(_row(template))
        logger.info("Template created", extra={"template_id": template_id})
        return template

    async def update(self, template_id: str, patch: TemplatePatch) -> Template:
        async with self._db.session() as session, session.begin():
            row = await _custom(session, template_id)
            if patch.name is not None:
                row.name = patch.name
            if patch.description is not None:
                row.description = patch.description
            if patch.definition is not None:
                row.definition_json = patch.definition.model_dump(mode="json")
            row.version += 1
            await session.flush()
            template = _model(row)
        logger.info(
            "Template updated", extra={"template_id": template_id, "version": template.version}
        )
        return template

    async def delete(self, template_id: str) -> None:
        """Delete a custom template; meetings that used it fall back to General.

        Meetings that already recorded keep their snapshot, so their notes don't change.
        """
        async with self._db.session() as session, session.begin():
            row = await _custom(session, template_id)
            await session.execute(
                update(m.Meeting)
                .where(m.Meeting.template_id == template_id)
                .values(template_id=GENERAL_TEMPLATE.id)
                .execution_options(synchronize_session=False)
            )
            await session.delete(row)
        logger.info("Template deleted", extra={"template_id": template_id})


async def _custom(session: AsyncSession, template_id: str) -> m.Template:
    row = await session.get(m.Template, template_id)
    if row is None:
        raise NotFoundError(f"Template {template_id} not found")
    if row.is_builtin:
        raise ConflictError("Built-in templates can't be changed. Duplicate it to make your own.")
    return row


async def _free_id(session: AsyncSession, base: str) -> str:
    candidate, n = base, 2
    while await session.get(m.Template, candidate) is not None:
        suffix = f"-{n}"
        candidate = base[: 64 - len(suffix)] + suffix
        n += 1
    return candidate


def _copy_name(name: str) -> str:
    suffix = " (copy)"
    return name[: MAX_NAME - len(suffix)] + suffix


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
