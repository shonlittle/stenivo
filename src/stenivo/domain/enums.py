"""Enumerations shared by storage, API and engines.

Values are persisted as strings; never rename a value without a migration.
"""

from __future__ import annotations

from enum import StrEnum


class MeetingStatus(StrEnum):
    DRAFT = "draft"
    RECORDING = "recording"
    PAUSED = "paused"
    FINALIZING = "finalizing"
    COMPLETED = "completed"
    NEEDS_ATTENTION = "needs_attention"
    INTERRUPTED = "interrupted"
    IMPORTING = "importing"  # a recording made elsewhere is being transcribed (M24)


#: Statuses in which a meeting is still being heard or written.
ACTIVE_STATUSES = frozenset(
    {
        MeetingStatus.RECORDING,
        MeetingStatus.PAUSED,
        MeetingStatus.FINALIZING,
        MeetingStatus.IMPORTING,
    }
)


class RecordingMode(StrEnum):
    VIRTUAL = "virtual"  # microphone + system audio
    IN_PERSON = "in_person"  # microphone
    SYSTEM_ONLY = "system_only"  # system audio (webinars, lectures)
    IMPORTED = "imported"  # a file: one mixed track (M24); never recorded live


class MeetingType(StrEnum):
    GENERAL = "general"
    TECHNICAL = "technical"
    CLIENT_DISCOVERY = "client_discovery"
    JOB_INTERVIEW = "job_interview"
    RECRUITER_CALL = "recruiter_call"
    ONE_ON_ONE = "one_on_one"
    BRAINSTORMING = "brainstorming"
    STANDUP = "standup"
    PRESENTATION = "presentation"
    PERSONAL = "personal"
    CUSTOM = "custom"


class AudioSource(StrEnum):
    MIC = "mic"
    SYSTEM = "system"


class NoteKind(StrEnum):
    DISCUSSION_POINT = "discussion_point"
    DECISION = "decision"
    ACTION_ITEM = "action_item"
    OPEN_QUESTION = "open_question"
    RISK = "risk"
    FOLLOW_UP = "follow_up"


class NoteOrigin(StrEnum):
    AI = "ai"
    USER = "user"


class ActionStatus(StrEnum):
    OPEN = "open"
    DONE = "done"
    CANCELLED = "cancelled"


class SummaryKind(StrEnum):
    ROLLING = "rolling"
    FINAL = "final"
