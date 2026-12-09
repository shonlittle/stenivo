"""Meeting chat as the API sees it (pure, no I/O)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

ChatRole = Literal["user", "assistant"]

MAX_QUESTION_CHARS = 2000
QuestionText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_QUESTION_CHARS)
]


class ChatQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: QuestionText


class ChatMessageView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    role: ChatRole
    text: str
    evidence: list[int] = []  # transcript segment ids the answer is based on
    not_in_meeting: bool = False  # the meeting doesn't answer the question
    partial: bool = False  # the start of a very long transcript was left out
    created_at: datetime


class ChatView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    meeting_id: str
    messages: list[ChatMessageView]
    busy: bool = False  # a question is being answered right now
