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


class SearchPlan(BaseModel):
    """How to search the meetings for a question asked across them (M12, D22)."""

    queries: list[str] = Field(
        description=(
            "Up to 5 short keyword searches (2 to 6 words each) that would find transcript "
            "lines answering the question: its key terms, likely synonyms and related words."
        )
    )
    date_from: str | None = Field(
        description="First day to search, YYYY-MM-DD, only when the question names a time."
    )
    date_to: str | None = Field(
        description="Last day to search, YYYY-MM-DD, only when the question names a time."
    )


class LibraryAnswer(BaseModel):
    """The structured answer to a question asked across meetings (M12)."""

    answer: str = Field(
        description="The answer, short and specific, in the language of the question."
    )
    evidence: list[int] = Field(
        description="Segment ids (the N in [seg:N]) the answer is based on."
    )
    not_found: bool = Field(description="True when none of the meetings shown answer the question.")
