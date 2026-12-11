"""Meeting templates: what a meeting's notes should contain.

A template picks which of the six note kinds a meeting's notes use, what each
section is called and what to look for, and how to write the summary (D26).
Built-ins live here and are upserted at startup; custom templates are rows
made by duplicating one (D28). A meeting stores a snapshot of its template
when recording starts, so editing a template never changes old notes.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from stenivo.domain.enums import MeetingType, NoteKind

Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")]

MAX_SECTIONS = 8
MAX_TITLE = 80
MAX_GUIDANCE = 500
MAX_SUMMARY_GUIDANCE = 1000
MAX_NAME = 120
MAX_DESCRIPTION = 500

SectionTitle = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_TITLE)
]
Guidance = Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_GUIDANCE)]
SummaryGuidance = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_SUMMARY_GUIDANCE)
]
TemplateName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_NAME)
]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_DESCRIPTION)]


class TemplateSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: NoteKind
    title: SectionTitle
    guidance: Guidance = ""


class TemplateDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary_guidance: SummaryGuidance
    sections: list[TemplateSection] = Field(min_length=1, max_length=MAX_SECTIONS)

    @field_validator("sections")
    @classmethod
    def _unique_kinds(cls, sections: list[TemplateSection]) -> list[TemplateSection]:
        kinds = [s.kind for s in sections]
        if len(kinds) != len(set(kinds)):
            raise ValueError("each note kind can be used by one section only")
        return sections

    @property
    def kinds(self) -> frozenset[NoteKind]:
        return frozenset(s.kind for s in self.sections)

    def title_for(self, kind: NoteKind) -> str | None:
        return next((s.title for s in self.sections if s.kind is kind), None)


class Template(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: Slug
    name: str
    description: str
    is_builtin: bool
    version: int
    definition: TemplateDefinition


class TemplateDuplicate(BaseModel):
    """Make a custom template from any template (D28)."""

    model_config = ConfigDict(extra="forbid")

    from_id: str
    name: TemplateName | None = None  # default: "<name> (copy)"


class TemplatePatch(BaseModel):
    """Edit a custom template; omitted fields stay as they are."""

    model_config = ConfigDict(extra="forbid")

    name: TemplateName | None = None
    description: Description | None = None
    definition: TemplateDefinition | None = None


def slugify(name: str) -> str:
    """An id from a name: lower-case ASCII words joined by dashes."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")
    return slug[:48].strip("-") or "template"


def _s(kind: NoteKind, title: str, guidance: str = "") -> TemplateSection:
    return TemplateSection(kind=kind, title=title, guidance=guidance)


DP, DEC, ACT, OQ, RISK, FU = (
    NoteKind.DISCUSSION_POINT,
    NoteKind.DECISION,
    NoteKind.ACTION_ITEM,
    NoteKind.OPEN_QUESTION,
    NoteKind.RISK,
    NoteKind.FOLLOW_UP,
)

_ACTION_RULE = "Owner and due date only when explicitly stated."


def _builtin(
    id: str, name: str, description: str, summary: str, *sections: TemplateSection
) -> Template:
    return Template(
        id=id,
        name=name,
        description=description,
        is_builtin=True,
        version=1,
        definition=TemplateDefinition(summary_guidance=summary, sections=list(sections)),
    )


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
            _s(DP, "Key discussion points"),
            _s(DEC, "Decisions", "Only decisions the participants explicitly made."),
            _s(ACT, "Action items", _ACTION_RULE),
            _s(OQ, "Open questions"),
            _s(RISK, "Risks and concerns"),
            _s(FU, "Follow-up items"),
        ],
    ),
)

TECHNICAL_TEMPLATE = _builtin(
    "technical",
    "Technical discussion",
    "Design topics, technical decisions, open problems, risks and engineering tasks.",
    "Summarise the technical problem, the options discussed and what was decided, "
    "naming systems and components as they were named in the meeting.",
    _s(DP, "Design and technical topics", "One item per system, component or problem discussed."),
    _s(
        DEC,
        "Technical decisions",
        "Only choices the participants explicitly agreed, with the reason when it was said.",
    ),
    _s(ACT, "Engineering tasks", _ACTION_RULE),
    _s(OQ, "Unresolved technical questions"),
    _s(RISK, "Technical risks", "Risks, limits or trade-offs someone raised."),
    _s(FU, "To investigate"),
)

CLIENT_DISCOVERY_TEMPLATE = _builtin(
    "client_discovery",
    "Client discovery",
    "The client's goals, requirements, concerns and next steps.",
    "Summarise what the client needs and why, their constraints as stated, and the "
    "agreed next steps.",
    _s(
        DP,
        "Client goals and requirements",
        "What the client said they need or want, in their terms.",
    ),
    _s(RISK, "Client concerns and constraints", "Budget, timing or other limits only as stated."),
    _s(DEC, "Agreements", "Only what both sides explicitly agreed."),
    _s(OQ, "Questions to clarify with the client"),
    _s(ACT, "Next steps", _ACTION_RULE),
    _s(FU, "Follow-ups"),
)

JOB_INTERVIEW_TEMPLATE = _builtin(
    "job_interview",
    "Job interview",
    "Strengths shown, concerns, questions to follow up and next steps.",
    "Summarise the role discussed, the main topics covered and the agreed next steps. "
    "Report what was said; give no hiring verdict and no scores.",
    _s(
        DP,
        "Strengths shown",
        "Experience, skills or examples the candidate described, as said.",
    ),
    _s(
        RISK,
        "Concerns",
        "Gaps or doubts that were actually voiced in the interview; never judge the candidate.",
    ),
    _s(OQ, "Questions to follow up", "Questions left unanswered or to come back to."),
    _s(ACT, "Next steps", _ACTION_RULE),
    _s(FU, "To check afterwards", "References, materials or details someone said to check."),
)

RECRUITER_CALL_TEMPLATE = _builtin(
    "recruiter_call",
    "Recruiter call",
    "The role, compensation and process details as stated, questions and next steps.",
    "Summarise the role, the company and the hiring process as the recruiter described "
    "them, and what happens next.",
    _s(
        DP,
        "Role and company details",
        "Role, team, location, compensation and process details only as stated.",
    ),
    _s(OQ, "Questions to ask", "Things that were not answered or that someone wants to ask."),
    _s(RISK, "Concerns", "Concerns someone voiced about the role or the process."),
    _s(ACT, "Next steps", _ACTION_RULE),
    _s(FU, "Follow-ups"),
)

ONE_ON_ONE_TEMPLATE = _builtin(
    "one_on_one",
    "One-on-one",
    "Topics, feedback, agreements and actions from a one-on-one.",
    "Summarise the topics raised, any feedback given and what was agreed, in a neutral tone.",
    _s(DP, "Topics discussed"),
    _s(DEC, "Agreements", "Only what was explicitly agreed."),
    _s(ACT, "Action items", _ACTION_RULE),
    _s(RISK, "Concerns raised"),
    _s(FU, "Follow up next time", "Topics someone said to come back to."),
)

BRAINSTORMING_TEMPLATE = _builtin(
    "brainstorming",
    "Brainstorming",
    "Ideas raised, the ones chosen, open questions and next steps.",
    "Summarise the problem being explored, the main ideas raised and which ones the "
    "group chose to pursue, if any.",
    _s(DP, "Ideas", "One item per distinct idea, as it was described."),
    _s(DEC, "Ideas chosen", "Only ideas the group explicitly chose to pursue."),
    _s(OQ, "Open questions"),
    _s(RISK, "Concerns about ideas"),
    _s(ACT, "Next steps", _ACTION_RULE),
)

STANDUP_TEMPLATE = _builtin(
    "standup",
    "Stand-up",
    "What people did and plan to do, blockers and follow-ups.",
    "Summarise progress and plans in a few sentences, then any blockers. Keep it brief.",
    _s(
        DP,
        "Yesterday / today",
        "One item per person or workstream: what they did and plan to do, as said.",
    ),
    _s(RISK, "Blockers", "Anything someone said is blocking or slowing them."),
    _s(ACT, "Action items", _ACTION_RULE),
    _s(FU, "To discuss after stand-up"),
)

PRESENTATION_TEMPLATE = _builtin(
    "presentation",
    "Presentation or lecture",
    "Key points, questions from the audience and things to look into.",
    "Summarise the talk's subject and its main points in the order they were presented.",
    _s(DP, "Key points", "The main points the speaker made, in order."),
    _s(OQ, "Questions raised", "Questions asked by the audience or left open."),
    _s(FU, "To look into", "Resources, references or topics mentioned for later."),
    _s(ACT, "Action items", _ACTION_RULE),
)

PERSONAL_TEMPLATE = _builtin(
    "personal",
    "Personal",
    "Topics, plans, things to remember and to-dos.",
    "A short, plain summary of what was talked about and planned.",
    _s(DP, "Topics"),
    _s(DEC, "Plans made", "Only plans the people explicitly agreed."),
    _s(ACT, "To-dos", _ACTION_RULE),
    _s(FU, "To remember"),
)

BUILTIN_TEMPLATES: tuple[Template, ...] = (
    GENERAL_TEMPLATE,
    TECHNICAL_TEMPLATE,
    CLIENT_DISCOVERY_TEMPLATE,
    JOB_INTERVIEW_TEMPLATE,
    RECRUITER_CALL_TEMPLATE,
    ONE_ON_ONE_TEMPLATE,
    BRAINSTORMING_TEMPLATE,
    STANDUP_TEMPLATE,
    PRESENTATION_TEMPLATE,
    PERSONAL_TEMPLATE,
)

BUILTIN_IDS = frozenset(t.id for t in BUILTIN_TEMPLATES)

#: The built-in a meeting type gets; ``None`` means the user's default template.
TYPE_TEMPLATES: dict[MeetingType, str | None] = {
    MeetingType.GENERAL: None,
    MeetingType.CUSTOM: None,
    MeetingType.TECHNICAL: TECHNICAL_TEMPLATE.id,
    MeetingType.CLIENT_DISCOVERY: CLIENT_DISCOVERY_TEMPLATE.id,
    MeetingType.JOB_INTERVIEW: JOB_INTERVIEW_TEMPLATE.id,
    MeetingType.RECRUITER_CALL: RECRUITER_CALL_TEMPLATE.id,
    MeetingType.ONE_ON_ONE: ONE_ON_ONE_TEMPLATE.id,
    MeetingType.BRAINSTORMING: BRAINSTORMING_TEMPLATE.id,
    MeetingType.STANDUP: STANDUP_TEMPLATE.id,
    MeetingType.PRESENTATION: PRESENTATION_TEMPLATE.id,
    MeetingType.PERSONAL: PERSONAL_TEMPLATE.id,
}


def template_for_type(meeting_type: MeetingType, default_template_id: str) -> str:
    """The template a new meeting of this type gets (D27)."""
    return TYPE_TEMPLATES.get(meeting_type) or default_template_id
