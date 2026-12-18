"""The structured output the model returns for notes passes.

Kept deliberately simple (strings, ints, enums, optionals) so it maps cleanly
onto structured-output JSON schema. Everything here is *untrusted* until
``notes.validate`` has checked it against the transcript window.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from stenivo.domain.enums import NoteKind

ItemStatus = Literal["open", "done", "cancelled"]


class NewItem(BaseModel):
    kind: NoteKind
    text: str = Field(description="One concise sentence, in the meeting's language.")
    owner: str | None = Field(
        default=None, description="Only if a person is explicitly named as owner. Else null."
    )
    due_text: str | None = Field(
        default=None, description="Due date exactly as said, only if stated. Else null."
    )
    evidence: list[int] = Field(description="Segment ids (the N in [seg:N]) that support this.")


class ItemUpdate(BaseModel):
    id: str = Field(description="Existing item id, e.g. n12.")
    text: str | None = None
    owner: str | None = None
    due_text: str | None = None
    status: ItemStatus | None = None
    evidence: list[int]


class ItemResolution(BaseModel):
    id: str = Field(description="Existing open question or risk id, e.g. n7.")
    resolution: str
    evidence: list[int]


class NotesDelta(BaseModel):
    rolling_summary: str = Field(
        description="Updated summary of the whole meeting so far, at most 300 words."
    )
    add: list[NewItem] = Field(default_factory=list[NewItem])
    update: list[ItemUpdate] = Field(default_factory=list[ItemUpdate])
    resolve: list[ItemResolution] = Field(default_factory=list[ItemResolution])


# ------------------------------------------------------- post-meeting pass


class ItemMerge(BaseModel):
    keep: str = Field(description="Id of the item to keep, e.g. n3.")
    duplicates: list[str] = Field(description="Ids of items that say the same thing as keep.")


class FinalNotes(BaseModel):
    """The consolidation pass after the meeting ends."""

    executive_summary: str = Field(
        description="Executive summary of the whole meeting, at most 250 words."
    )
    add: list[NewItem] = Field(default_factory=list[NewItem])
    update: list[ItemUpdate] = Field(default_factory=list[ItemUpdate])
    resolve: list[ItemResolution] = Field(default_factory=list[ItemResolution])
    merge: list[ItemMerge] = Field(default_factory=list[ItemMerge])


class ChunkDigest(BaseModel):
    """Map step for long meetings: one part of the transcript, condensed."""

    summary: str = Field(description="What this part of the meeting covered, at most 200 words.")
    highlights: list[NewItem] = Field(
        default_factory=list[NewItem],
        description="Candidate notes from this part, each citing its segments.",
    )


class FollowupDraft(BaseModel):
    """A follow-up email written from a finished meeting's notes (M15).

    Untrusted until ``notes.followup`` has checked the names it mentions.
    """

    subject: str = Field(description="Email subject line, at most 12 words.")
    body: str = Field(
        description=(
            "The email body in plain text: a greeting, a short recap, then simple lists "
            "with '- ' bullets. No sign-off name."
        )
    )
    people: list[str] = Field(
        description="Every person's name the body mentions, exactly as written in the body."
    )


class PrepPoint(BaseModel):
    """One thing to pick up from earlier meetings (M16)."""

    text: str = Field(description="One short sentence: what to pick up, as the notes have it.")
    meetings: list[str] = Field(
        description='The refs of the earlier meetings this comes from, e.g. ["m1"].'
    )
    notes: list[str] = Field(
        description='The ids of the notes this comes from, e.g. ["n12"]; empty if only a summary.'
    )


class PrepBriefDraft(BaseModel):
    """A prep brief from earlier meetings' summaries and notes (M16).

    Untrusted until ``notes.prep`` has checked every cited meeting and note.
    """

    points: list[PrepPoint] = Field(description="3 to 6 points, most important first.")
    agenda: list[str] = Field(
        description="An optional short agenda for the next meeting, one item per entry."
    )


class TopicTag(BaseModel):
    """One topic for a finished meeting (M18)."""

    ref: str | None = Field(
        description='The ref of a listed topic that is the same subject, e.g. "t3"; else null.'
    )
    name: str = Field(description="A short name for the subject, 1 to 4 words.")
    description: str = Field(
        description="One line saying what the subject covers; empty when reusing a listed topic."
    )
    notes: list[str] = Field(description='The ids of the notes about it, e.g. ["n12"].')


class TopicTags(BaseModel):
    """A meeting's main topics (M18).

    Untrusted until ``notes.topics`` has checked every ref and note id.
    """

    topics: list[TopicTag] = Field(description="1 to 5 topics, most discussed first.")
