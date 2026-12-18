"""Recurring topics (M18, D42 to D44): keys, the check of a model's tags, and views.

Pure: no I/O. A topic's *key* is its name with case, accents, punctuation and
a trailing plural "s" ignored, so "Pricing changes" and "pricing change" are
the same topic. Every tag the model proposes is checked against the topics we
showed it and the notes of the meeting: a tag that cites no note of the
meeting is dropped and counted.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from stenivo.domain.enums import ActionStatus, NoteKind

MAX_TAGS = 5
MAX_NAME_CHARS = 60
MAX_DESCRIPTION_CHARS = 200

_NOT_WORD = re.compile(r"[^\w]+")

TopicSource = Literal["ai", "user"]
TopicName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_NAME_CHARS)
]
TopicDescription = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=MAX_DESCRIPTION_CHARS)
]


def topic_key(name: str) -> str:
    """The name as it is compared: no case, accents, punctuation or trailing plural "s"."""
    plain = unicodedata.normalize("NFKD", name)
    plain = "".join(c for c in plain if not unicodedata.combining(c)).casefold()
    words = [w for w in _NOT_WORD.sub(" ", plain).replace("_", " ").split() if w]
    if words and len(words[-1]) > 3 and words[-1].endswith("s") and not words[-1].endswith("ss"):
        words[-1] = words[-1][:-1]
    return " ".join(words)


def one_line(text: str) -> str:
    return " ".join(text.split())


# ------------------------------------------------------------------ the check


@dataclass(frozen=True)
class KnownTopic:
    """A topic shown to the model, by the ref it saw ("t3")."""

    id: int
    name: str
    description: str = ""


@dataclass(frozen=True)
class TagDraft:
    """One tag as the model proposed it (``notes.schemas.TopicTag``, unchecked)."""

    ref: str | None
    name: str
    description: str
    notes: Sequence[str]


@dataclass(frozen=True)
class CheckedTag:
    topic_id: int | None  # None: a new topic called ``name``
    name: str
    description: str
    note_ids: list[int]


@dataclass(frozen=True)
class CheckResult:
    tags: list[CheckedTag] = field(default_factory=list[CheckedTag])
    dropped: int = 0  # tags that cited no note of the meeting, or had no name


def check_tags(
    drafts: Sequence[TagDraft],
    known: Mapping[str, KnownTopic],
    keys: Mapping[str, int],
    note_ids: set[int],
) -> CheckResult:
    """Keep the tags that name a topic and cite the meeting's notes.

    ``known`` maps the refs the model saw to topics; ``keys`` maps every
    existing topic's key to its id. A ref the model invents is ignored and the
    tag is matched by name instead; a new name whose key matches an existing
    topic becomes that topic. Repeats are folded together.
    """
    tags: list[CheckedTag] = []
    by_topic: dict[int | str, int] = {}  # topic id, or the new name's key → index in tags
    dropped = 0
    for draft in drafts:
        cited = [n for n in (_note_id(x) for x in draft.notes) if n is not None and n in note_ids]
        cited = list(dict.fromkeys(cited))
        topic = known.get((draft.ref or "").strip())
        name = one_line(topic.name if topic else draft.name)[:MAX_NAME_CHARS].strip()
        key = topic_key(name)
        if not cited or not key:
            dropped += 1
            continue
        topic_id = topic.id if topic else keys.get(key)
        description = (
            topic.description
            if topic
            else one_line(draft.description)[:MAX_DESCRIPTION_CHARS].strip()
        )
        slot: int | str = topic_id if topic_id is not None else key
        if slot in by_topic:
            earlier = tags[by_topic[slot]]
            merged = list(dict.fromkeys([*earlier.note_ids, *cited]))
            tags[by_topic[slot]] = CheckedTag(
                earlier.topic_id, earlier.name, earlier.description, merged
            )
            continue
        if len(tags) >= MAX_TAGS:
            dropped += 1
            continue
        by_topic[slot] = len(tags)
        tags.append(CheckedTag(topic_id, name, description, cited))
    return CheckResult(tags=tags, dropped=dropped)


def _note_id(text: str) -> int | None:
    text = text.strip()
    digits = text[1:] if text[:1] in ("n", "N") else text
    return int(digits) if digits.isdigit() else None


# ------------------------------------------------------------------ API views


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TopicSummary(_Model):
    id: int
    name: str
    description: str
    meetings: int
    last_date: datetime | None  # when the newest of its meetings took place


class ScanView(_Model):
    status: Literal["done", "failed"]
    error: str | None = None  # a short, content-free reason for a failure
    scanned_at: datetime


class FailedScan(_Model):
    meeting_id: str
    meeting_title: str
    error: str | None
    scanned_at: datetime


class BackfillStatus(_Model):
    running: bool = False
    done: int = 0  # meetings looked at in this run
    total: int = 0  # meetings without topics when the run started
    failed: int = 0
    stopped: bool = False  # the user pressed Stop
    message: str | None = None  # why it ended early (no key, …)


class TopicList(_Model):
    topics: list[TopicSummary]
    hidden: int  # topics left out by ``min_meetings``
    untagged: int  # finished meetings that were never scanned
    failed: list[FailedScan]
    backfill: BackfillStatus


class TopicNote(_Model):
    note_id: int
    kind: NoteKind
    text: str
    owner: str | None = None
    due_date: date | None = None
    due_text: str | None = None
    status: ActionStatus | None = None  # action items
    resolution: str | None = None  # answered open questions


class TopicMeeting(_Model):
    id: str
    title: str
    when: datetime
    source: TopicSource
    decisions: list[TopicNote]
    open_questions: list[TopicNote]
    action_items: list[TopicNote]


class TopicDetail(_Model):
    id: int
    name: str
    description: str
    meetings: list[TopicMeeting]  # newest first


class TopicUpdate(_Model):
    name: TopicName | None = None
    description: TopicDescription | None = None


class TopicMerge(_Model):
    into_id: int


class MeetingTopicView(_Model):
    id: int
    name: str
    source: TopicSource


class MeetingTopics(_Model):
    meeting_id: str
    topics: list[MeetingTopicView]
    scan: ScanView | None
    busy: bool = False  # a scan of this meeting is running


class MeetingTopicsUpdate(_Model):
    """The meeting's topics as the user wants them: existing ones kept, new ones added.

    A topic left out is removed, and a re-run never brings it back.
    """

    topic_ids: list[int] = Field(default_factory=list[int], max_length=50)
    new_names: list[TopicName] = Field(default_factory=list[TopicName], max_length=10)
