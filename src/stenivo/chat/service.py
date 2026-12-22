"""Answers questions about one meeting, live or finished (M11, D17 to D20).

Each question sends the whole meeting (D19) — notes, summary and transcript
as a cached context block — plus the last few questions and answers. The
answer's citations are checked against the transcript that was sent: unknown
segment ids are dropped, and an answer left without evidence is replaced by
"not in this meeting", so the chat can't present a guess as a finding.

A question and its answer are saved together only after a good answer
(D20); a failed call saves nothing and returns a message the UI can show.
Only one question per meeting is answered at a time. Question and answer
text is never logged unless content logging is on.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

from stenivo.chat.prompts import (
    MAX_TRANSCRIPT_WORDS,
    SYSTEM_PROMPT,
    context_block,
    trim_transcript,
    user_message,
)
from stenivo.chat.schemas import ChatAnswer
from stenivo.domain.chat import ChatMessageView, ChatView
from stenivo.domain.user_settings import UserSettings
from stenivo.llm.base import LLMProvider, ProviderError, Usage
from stenivo.log import content
from stenivo.storage.chat import ChatRepository, NewAnswer
from stenivo.storage.errors import ConflictError
from stenivo.storage.notes import LlmCallRepository, NotesRepository, count_words
from stenivo.storage.settings_store import SettingsStore

logger = logging.getLogger(__name__)

PURPOSE = "chat"
MAX_OUTPUT_TOKENS = 8_000
HISTORY_MESSAGES = 6  # the last three questions and answers
MAX_EVIDENCE = 12
MAX_ANSWER_CHARS = 4_000
NOT_IN_MEETING = "That isn't in this meeting's transcript."

#: What the UI shows when the model can't answer, by provider error code.
PROVIDER_MESSAGES: dict[str, tuple[int, str]] = {
    "not_configured": (409, "Add an Anthropic API key in Settings to ask about meetings."),
    "auth": (409, "The Anthropic API key was rejected. Check it in Settings."),
    "rate_limited": (503, "Anthropic's rate limit was reached. Try again in a minute."),
    "unavailable": (503, "Can't reach Anthropic right now. Try again shortly."),
    "bad_request": (502, "Anthropic rejected the question. Check the AI model in Settings."),
    "bad_output": (502, "The answer couldn't be read. Try asking again."),
}


class ChatError(Exception):
    """A question that couldn't be answered; ``status_code`` is the HTTP status."""

    def __init__(self, message: str, *, status_code: int, code: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code


@dataclass(frozen=True)
class CheckedAnswer:
    text: str
    evidence: tuple[int, ...]
    not_in_meeting: bool


def check_answer(answer: ChatAnswer, known: set[int]) -> CheckedAnswer:
    """Keep only citations of lines that were sent; no evidence means no answer."""
    evidence: list[int] = []
    for segment_id in answer.evidence:
        if segment_id in known and segment_id not in evidence:
            evidence.append(segment_id)
    text = answer.answer.strip()[:MAX_ANSWER_CHARS].strip()
    if answer.not_in_meeting or not evidence or not text:
        return CheckedAnswer(NOT_IN_MEETING, (), True)
    return CheckedAnswer(text, tuple(evidence[:MAX_EVIDENCE]), False)


class ChatService:
    def __init__(
        self,
        *,
        repo: ChatRepository,
        notes: NotesRepository,
        ledger: LlmCallRepository,
        settings: SettingsStore,
        provider_factory: Callable[[UserSettings], LLMProvider],
        max_transcript_words: int = MAX_TRANSCRIPT_WORDS,
    ) -> None:
        self._repo = repo
        self._notes = notes
        self._ledger = ledger
        self._settings = settings
        self._provider_factory = provider_factory
        self._max_words = max_transcript_words
        self._locks: dict[str, asyncio.Lock] = {}

    async def view(self, meeting_id: str) -> ChatView:
        lock = self._locks.get(meeting_id)
        return ChatView(
            meeting_id=meeting_id,
            messages=await self._repo.messages(meeting_id),
            busy=lock is not None and lock.locked(),
        )

    async def clear(self, meeting_id: str) -> None:
        if self._is_busy(meeting_id):
            raise ConflictError("Wait for the current answer before clearing the chat.")
        await self._repo.clear(meeting_id)
        logger.info("Chat cleared", extra={"meeting_id": meeting_id})

    async def ask(self, meeting_id: str, question: str) -> list[ChatMessageView]:
        """Answer ``question``; returns the saved question and answer."""
        if self._is_busy(meeting_id):
            raise ConflictError("Stenivo is still answering your last question.")
        async with self._locks.setdefault(meeting_id, asyncio.Lock()):
            return await self._ask(meeting_id, question)

    def _is_busy(self, meeting_id: str) -> bool:
        lock = self._locks.get(meeting_id)
        return lock is not None and lock.locked()

    async def _ask(self, meeting_id: str, question: str) -> list[ChatMessageView]:
        segments = await self._notes.transcript(meeting_id)
        if not segments:
            raise ChatError(
                "There's no transcript yet. Ask again once people have spoken.",
                status_code=409,
                code="no_transcript",
            )
        sent, trimmed = trim_transcript(segments, self._max_words)
        meeting = await self._notes.context(meeting_id)
        items = [i for i in await self._notes.items(meeting_id) if not i.deleted]
        final = await self._notes.final_summary(meeting_id)
        summary = final.text if final else (await self._notes.progress(meeting_id)).rolling_summary
        history = await self._repo.messages(meeting_id, limit=HISTORY_MESSAGES)

        user = (await self._settings.get()).values
        provider = self._provider_factory(user)
        model = user.summary_model()
        started = time.monotonic()
        try:
            result = await provider.parse(
                model=model,
                system=SYSTEM_PROMPT,
                context=context_block(
                    participants=meeting.participants,
                    items=items,
                    summary=summary,
                    segments=sent,
                    trimmed=trimmed,
                ),
                user=user_message(history=history, question=question),
                output_type=ChatAnswer,
                max_tokens=MAX_OUTPUT_TOKENS,
            )
        except ProviderError as exc:
            if exc.code != "not_configured":
                await self._record(meeting_id, provider, model, exc.usage, started, exc.code)
            logger.warning("Chat answer failed", extra={"meeting_id": meeting_id, "code": exc.code})
            status_code, message = PROVIDER_MESSAGES.get(
                exc.code, (502, "The question couldn't be answered. Try again.")
            )
            raise ChatError(message, status_code=status_code, code=exc.code) from exc
        await self._record(meeting_id, provider, result.model, result.usage, started, "ok")

        checked = check_answer(result.output, {seg.id for seg, _ in sent})
        saved = await self._repo.add_exchange(
            meeting_id,
            question,
            NewAnswer(
                text=checked.text,
                evidence=checked.evidence,
                not_in_meeting=checked.not_in_meeting,
                partial=trimmed,
                model=result.model,
            ),
        )
        logger.info(
            "Chat answered",
            extra={
                "meeting_id": meeting_id,
                "question_chars": len(question),
                "answer_chars": len(checked.text),
                "evidence": len(checked.evidence),
                "cited": len(result.output.evidence),
                "not_in_meeting": checked.not_in_meeting,
                "segments": len(sent),
                "words": sum(count_words(seg.text) for seg, _ in sent),
                "trimmed": trimmed,
                "input_tokens": result.usage.input_tokens,
                "output_tokens": result.usage.output_tokens,
                "cache_read_tokens": result.usage.cache_read_tokens,
                "latency_ms": result.latency_ms,
            },
        )
        logger.debug("Chat question: %s", content(question))
        logger.debug("Chat answer: %s", content(checked.text))
        return saved

    async def _record(
        self,
        meeting_id: str,
        provider: LLMProvider,
        model: str,
        usage: Usage,
        started: float,
        status: str,
    ) -> None:
        await self._ledger.record(
            meeting_id=meeting_id,
            purpose=PURPOSE,
            provider=provider.name,
            is_local=provider.is_local,
            model=model,
            usage=usage,
            latency_ms=round((time.monotonic() - started) * 1000),
            status=status,
        )
