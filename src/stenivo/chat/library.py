"""Answers questions across finished meetings (M12, D21 to D24).

Each question takes two model calls:

1. planning (the incremental model): the question becomes up to five
   keyword searches and an optional date range;
2. answering (the final model): the best meetings' summaries and matching
   lines (``chat.retrieval``) go in, and the answer cites segment ids that
   are checked against the lines that were sent.

The search itself is SQLite FTS5 (D22): nothing new is downloaded or
indexed. When nothing matches, the answer call is skipped. A question and
its answer are saved together only after success; one question per thread
is answered at a time. Question and answer text is never logged unless
content logging is on.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from datetime import date

from pydantic import BaseModel

from stenivo.chat.library_prompts import (
    ANSWER_SYSTEM_PROMPT,
    PLAN_SYSTEM_PROMPT,
    answer_user_message,
    plan_user_message,
)
from stenivo.chat.retrieval import (
    MAX_MEETINGS,
    WORD_BUDGET,
    Candidate,
    pack,
    parse_day,
    rank,
    scope_for,
    windows,
)
from stenivo.chat.schemas import LibraryAnswer, SearchPlan
from stenivo.chat.service import MAX_ANSWER_CHARS, MAX_EVIDENCE, PROVIDER_MESSAGES, ChatError
from stenivo.domain.library_chat import (
    LibraryMessageView,
    ThreadCreate,
    ThreadPatch,
    ThreadSummary,
    ThreadView,
)
from stenivo.domain.user_settings import UserSettings
from stenivo.llm.base import LLMProvider, LLMResult, ProviderError, Usage
from stenivo.log import content
from stenivo.storage.errors import ConflictError
from stenivo.storage.fts import to_fts_any
from stenivo.storage.library_chat import (
    LibrarySearch,
    MeetingHit,
    NewLibraryAnswer,
    SegmentHit,
    ThreadRepository,
)
from stenivo.storage.notes import LlmCallRepository
from stenivo.storage.settings_store import SettingsStore

logger = logging.getLogger(__name__)

PLAN_PURPOSE = "library_plan"
ANSWER_PURPOSE = "library_chat"
PLAN_MAX_TOKENS = 1_000
ANSWER_MAX_TOKENS = 8_000
HISTORY_MESSAGES = 6  # the last three questions and answers
MAX_QUERIES = 5
SEGMENT_HITS_PER_QUERY = 60
MEETING_HITS_PER_QUERY = 20
NOT_FOUND = "I couldn't find that in your meetings."


def check_library_answer(
    answer: LibraryAnswer, known: set[int]
) -> tuple[str, tuple[int, ...], bool]:
    """Keep only citations of lines that were sent; no evidence means no answer."""
    evidence: list[int] = []
    for segment_id in answer.evidence:
        if segment_id in known and segment_id not in evidence:
            evidence.append(segment_id)
    text = answer.answer.strip()[:MAX_ANSWER_CHARS].strip()
    if answer.not_found or not evidence or not text:
        return NOT_FOUND, (), True
    return text, tuple(evidence[:MAX_EVIDENCE]), False


def search_queries(plan: SearchPlan, question: str) -> list[str]:
    """Safe FTS queries: the plan's searches, then the question's own words."""
    queries: list[str] = []
    for text in [*plan.queries[:MAX_QUERIES], question]:
        query = to_fts_any(text)
        if query is not None and query not in queries:
            queries.append(query)
    return queries


class LibraryChatService:
    def __init__(
        self,
        *,
        threads: ThreadRepository,
        search: LibrarySearch,
        ledger: LlmCallRepository,
        settings: SettingsStore,
        provider_factory: Callable[[UserSettings], LLMProvider],
        today: Callable[[], date] = date.today,
        word_budget: int = WORD_BUDGET,
        max_meetings: int = MAX_MEETINGS,
    ) -> None:
        self._threads = threads
        self._search = search
        self._ledger = ledger
        self._settings = settings
        self._provider_factory = provider_factory
        self._today = today
        self._word_budget = word_budget
        self._max_meetings = max_meetings
        self._locks: dict[str, asyncio.Lock] = {}

    # --------------------------------------------------------------- threads

    async def threads(self) -> list[ThreadSummary]:
        return await self._threads.list()

    async def create(self, data: ThreadCreate) -> ThreadView:
        thread = await self._threads.create(data)
        logger.info("Conversation created", extra={"thread_id": thread.id})
        return ThreadView(thread=thread, messages=[])

    async def view(self, thread_id: str) -> ThreadView:
        return ThreadView(
            thread=await self._threads.get(thread_id),
            messages=await self._threads.messages(thread_id),
            busy=self._is_busy(thread_id),
        )

    async def patch(self, thread_id: str, data: ThreadPatch) -> ThreadSummary:
        return await self._threads.patch(thread_id, data)

    async def delete(self, thread_id: str) -> None:
        if self._is_busy(thread_id):
            raise ConflictError("Wait for the current answer before deleting the conversation.")
        await self._threads.delete(thread_id)
        self._locks.pop(thread_id, None)
        logger.info("Conversation deleted", extra={"thread_id": thread_id})

    # ------------------------------------------------------------------ ask

    async def ask(self, thread_id: str, question: str) -> list[LibraryMessageView]:
        """Answer ``question``; returns the saved question and answer."""
        await self._threads.get(thread_id)  # 404 before anything else
        if self._is_busy(thread_id):
            raise ConflictError("Stenivo is still answering your last question.")
        async with self._locks.setdefault(thread_id, asyncio.Lock()):
            return await self._ask(thread_id, question)

    def _is_busy(self, thread_id: str) -> bool:
        lock = self._locks.get(thread_id)
        return lock is not None and lock.locked()

    async def _ask(self, thread_id: str, question: str) -> list[LibraryMessageView]:
        started = time.monotonic()
        thread = await self._threads.get(thread_id)
        history = await self._threads.messages(thread_id, limit=HISTORY_MESSAGES)
        user = (await self._settings.get()).values
        provider = self._provider_factory(user)

        plan_result = await self._call(
            provider,
            purpose=PLAN_PURPOSE,
            model=user.incremental_model,
            system=PLAN_SYSTEM_PROMPT,
            user=plan_user_message(
                today=self._today(), filters=thread.filters, history=history, question=question
            ),
            output_type=SearchPlan,
            max_tokens=PLAN_MAX_TOKENS,
            thread_id=thread_id,
        )
        plan = plan_result.output
        queries = search_queries(plan, question)
        scope = scope_for(thread.filters, parse_day(plan.date_from), parse_day(plan.date_to))

        segment_hits: list[SegmentHit] = []
        meeting_hits: list[MeetingHit] = []
        if scope is not None:
            for query in queries:
                segment_hits += await self._search.segment_hits(
                    query, scope, limit=SEGMENT_HITS_PER_QUERY
                )
                meeting_hits += await self._search.meeting_hits(
                    query, scope, limit=MEETING_HITS_PER_QUERY
                )
        ranked = rank(segment_hits, meeting_hits, max_meetings=self._max_meetings)
        infos = await self._search.meetings(ranked.meeting_ids)
        candidates = [
            Candidate(
                info=infos[mid],
                windows=windows(await self._search.transcript(mid), ranked.line_scores),
            )
            for mid in ranked.meeting_ids
            if mid in infos
        ]
        packed = pack(candidates, budget=self._word_budget)
        partial = ranked.left_out > 0 or packed.dropped_windows > 0
        sent = packed.segment_ids

        if not sent:
            # Nothing to cite: don't pay for an answer that can only say "not found".
            text, evidence, not_found, model = NOT_FOUND, (), True, plan_result.model
            answer_usage: Usage | None = None
        else:
            result = await self._call(
                provider,
                purpose=ANSWER_PURPOSE,
                model=user.final_model,
                system=ANSWER_SYSTEM_PROMPT,
                user=answer_user_message(
                    meetings=packed.meetings, history=history, question=question
                ),
                output_type=LibraryAnswer,
                max_tokens=ANSWER_MAX_TOKENS,
                thread_id=thread_id,
            )
            text, evidence, not_found = check_library_answer(result.output, sent)
            model, answer_usage = result.model, result.usage

        saved = await self._threads.add_exchange(
            thread_id,
            question,
            NewLibraryAnswer(
                text=text,
                evidence=evidence,
                not_found=not_found,
                partial=partial and not not_found,
                model=model,
            ),
        )
        logger.info(
            "Library question answered",
            extra={
                "thread_id": thread_id,
                "question_chars": len(question),
                "answer_chars": len(text),
                "queries": len(queries),
                "dated": scope is not None and (scope.start or scope.end) is not None,
                "segment_hits": len(segment_hits),
                "meetings_matched": len(ranked.meeting_ids) + ranked.left_out,
                "meetings_sent": len(packed.meetings),
                "lines_sent": len(sent),
                "evidence": len(evidence),
                "not_found": not_found,
                "partial": partial,
                "input_tokens": answer_usage.input_tokens if answer_usage else 0,
                "output_tokens": answer_usage.output_tokens if answer_usage else 0,
                "latency_ms": round((time.monotonic() - started) * 1000),
            },
        )
        logger.debug("Library question: %s", content(question))
        logger.debug("Library searches: %s", content(" | ".join(plan.queries)))
        logger.debug("Library answer: %s", content(text))
        return saved

    async def _call[T: BaseModel](
        self,
        provider: LLMProvider,
        *,
        purpose: str,
        model: str,
        system: str,
        user: str,
        output_type: type[T],
        max_tokens: int,
        thread_id: str,
    ) -> LLMResult[T]:
        started = time.monotonic()
        try:
            result = await provider.parse(
                model=model,
                system=system,
                user=user,
                output_type=output_type,
                max_tokens=max_tokens,
            )
        except ProviderError as exc:
            if exc.code != "not_configured":
                await self._record(purpose, provider, model, exc.usage, started, exc.code)
            logger.warning(
                "Library question failed",
                extra={"thread_id": thread_id, "purpose": purpose, "code": exc.code},
            )
            status_code, message = PROVIDER_MESSAGES.get(
                exc.code, (502, "The question couldn't be answered. Try again.")
            )
            raise ChatError(message, status_code=status_code, code=exc.code) from exc
        await self._record(purpose, provider, result.model, result.usage, started, "ok")
        return result

    async def _record(
        self,
        purpose: str,
        provider: LLMProvider,
        model: str,
        usage: Usage,
        started: float,
        status: str,
    ) -> None:
        await self._ledger.record(
            meeting_id=None,
            purpose=purpose,
            provider=provider.name,
            is_local=provider.is_local,
            model=model,
            usage=usage,
            latency_ms=round((time.monotonic() - started) * 1000),
            status=status,
        )
