"""What the MCP tools return (D59).

Each result that carries meeting text has a ``notice`` saying that text is
quoted meeting content, and every meeting is identified by id, title and
date so the client can cite it.
"""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, Field

from stenivo.domain.mcp_access import CONTENT_NOTICE


class _Quoted(BaseModel):
    notice: str = CONTENT_NOTICE


class MeetingRef(BaseModel):
    id: str
    title: str
    date: datetime = Field(description="When it started (UTC)")
    duration_minutes: int
    meeting_type: str
    participants: list[str]
    summary_preview: str | None
    stenivo_url: str = Field(description="Opens the meeting in Stenivo while it is running")


class SearchResult(_Quoted):
    meetings: list[MeetingRef]
    total: int
    next_offset: int | None = Field(description="Pass as offset for more; null when done")


class Person(BaseModel):
    name: str
    email: str | None = None
    role: str | None = None


class Note(BaseModel):
    id: int
    text: str
    owner: str | None = None
    due_date: date | None = None
    due_text: str | None = None
    status: str | None = Field(default=None, description="Action items: open, done or cancelled")
    resolution: str | None = Field(default=None, description="Open questions: the answer, if any")
    transcript_lines: list[int] = Field(
        default_factory=list[int],
        description="Ids of the transcript lines it came from (only when transcripts are shared)",
    )


class MeetingDoc(_Quoted):
    id: str
    title: str
    meeting_type: str
    date: datetime = Field(description="When it started (UTC)")
    ended_at: datetime | None
    duration_minutes: int
    participants: list[Person]
    summary: str | None
    discussion_points: list[Note]
    decisions: list[Note]
    action_items: list[Note]
    open_questions: list[Note]
    risks: list[Note]
    follow_ups: list[Note]
    my_notes: str = Field(description="Notes the user typed during the meeting")
    topics: list[str]
    transcript_available: bool = Field(description="Whether get_transcript may be used")
    stenivo_url: str


class TranscriptLine(BaseModel):
    id: int
    at: str = Field(description="Time into the meeting, m:ss or h:mm:ss")
    start_ms: int
    speaker: str
    text: str


class TranscriptResult(_Quoted):
    meeting_id: str
    title: str
    lines: list[TranscriptLine]
    next_after_line: int | None = Field(description="Pass as after_line for more; null when done")


class MeetingLink(BaseModel):
    id: str
    title: str
    date: datetime


class ActionItemOut(BaseModel):
    id: int
    text: str
    status: str
    owner: str | None
    due_date: date | None
    due_text: str | None
    meeting: MeetingLink


class ActionItemsResult(_Quoted):
    items: list[ActionItemOut]
    total: int
    next_offset: int | None


class TopicOut(BaseModel):
    id: int
    name: str
    description: str
    meetings: int
    last_date: datetime | None


class TopicsResult(_Quoted):
    topics: list[TopicOut]


class TopicMeetingOut(BaseModel):
    id: str
    title: str
    date: datetime
    decisions: list[Note]
    open_questions: list[Note]
    action_items: list[Note]


class TopicResult(_Quoted):
    id: int
    name: str
    description: str
    meetings: list[TopicMeetingOut] = Field(description="Newest first")
