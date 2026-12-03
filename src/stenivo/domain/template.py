"""Meeting templates: what a meeting's notes should contain.

Phase 1 ships only the built-in General template, but the notes engine reads
its sections from here so Phase 2 templates need no engine changes.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from stenivo.domain.enums import NoteKind

Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")]


class TemplateSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: NoteKind
    title: str
    guidance: str = ""


class TemplateDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary_guidance: str
    sections: list[TemplateSection] = Field(min_length=1)


class Template(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: Slug
    name: str
    description: str
    is_builtin: bool
    version: int
    definition: TemplateDefinition


GENERAL_TEMPLATE = Template(
    id="general",
    name="General meeting",
    description="Summary, discussion points, decisions, action items, open questions, "
    "risks and follow-ups.",
    is_builtin=True,
    version=1,
    definition=TemplateDefinition(
        summary_guidance="A short executive summary of what the meeting covered and concluded.",
        sections=[
            TemplateSection(kind=NoteKind.DISCUSSION_POINT, title="Key discussion points"),
            TemplateSection(
                kind=NoteKind.DECISION,
                title="Decisions",
                guidance="Only decisions the participants explicitly made.",
            ),
            TemplateSection(
                kind=NoteKind.ACTION_ITEM,
                title="Action items",
                guidance="Owner and due date only when explicitly stated.",
            ),
            TemplateSection(kind=NoteKind.OPEN_QUESTION, title="Open questions"),
            TemplateSection(kind=NoteKind.RISK, title="Risks and concerns"),
            TemplateSection(kind=NoteKind.FOLLOW_UP, title="Follow-up items"),
        ],
    ),
)

BUILTIN_TEMPLATES: tuple[Template, ...] = (GENERAL_TEMPLATE,)
