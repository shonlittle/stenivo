"""The structured answer the model returns for a chat question.

Untrusted until ``chat.service`` has checked its citations against the
transcript that was sent.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class ChatAnswer(BaseModel):
    answer: str = Field(
        description="The answer, short and specific, in the language of the question."
    )
    evidence: list[int] = Field(
        description="Segment ids (the N in [seg:N]) the answer is based on."
    )
    not_in_meeting: bool = Field(
        description="True when the transcript does not answer the question."
    )
