"""Post-meeting processing: consolidate the notes and write the executive summary.

Runs once the recording has stopped and the last incremental pass is done.
One call sees the whole transcript, the running notes and the user's own
notes (read-only context). Transcripts too long for one call are condensed
part by part first (map), and the final call works from those digests
(reduce). The answer goes through the same validation as live passes
(evidence, stated owners and dates, user locks), then the model's merges and
the deterministic dedupe are applied in one transaction.

Raises ``ProviderError`` when the model can't be reached or answers unusably;
the session controller then leaves the meeting in ``needs_attention`` with
every transcript line and note intact, ready for a retry.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from pydantic import BaseModel

from stenivo.domain.template import GENERAL_TEMPLATE, Template
from stenivo.domain.user_settings import UserSettings
from stenivo.llm.base import LLMProvider, LLMResult, NotConfiguredError, ProviderError, Usage
from stenivo.log import content
from stenivo.notes.final_prompts import (
    FINAL_PROMPT_VERSION,
    digests_block,
    final_system_prompt,
    final_user_message,
    map_system_prompt,
    map_user_message,
    transcript_block,
)
from stenivo.notes.merge import plan_merge, validate_merges
from stenivo.notes.schemas import ChunkDigest, FinalNotes, NotesDelta
from stenivo.notes.validate import SegmentRef, validate_delta
from stenivo.storage.errors import NotFoundError
from stenivo.storage.notes import LlmCallRepository, NotesRepository, count_words
from stenivo.storage.settings_store import SettingsStore
from stenivo.storage.templates import TemplateRepository

logger = logging.getLogger(__name__)

#: Up to this many transcript words go to the final call as they are (about
#: 65k tokens, roughly five hours of talk); longer meetings are condensed first.
SINGLE_CALL_WORDS = 50_000
PART_WORDS = 20_000
MAX_OUTPUT_TOKENS = 16_000  # includes thinking; stays under the SDK's non-streaming limit
MAX_SUMMARY_CHARS = 4000
PURPOSE_FINAL = "notes.final"
PURPOSE_PART = "notes.final.part"

Segments = Sequence[tuple[SegmentRef, int]]
_BLANK_LINES = re.compile(r"\n\s*\n")


@dataclass(frozen=True)
class FinalizeOutcome:
    ran: bool  # False when there was nothing to summarise
    parts: int = 0  # 1 = single call; more = condensed in parts first
    revision: int | None = None


def split_parts(segments: Segments, max_words: int) -> list[list[tuple[SegmentRef, int]]]:
    """Consecutive parts of at most ``max_words`` words, split between segments."""
    parts: list[list[tuple[SegmentRef, int]]] = [[]]
    words = 0
    for segment in segments:
        size = count_words(segment[0].text)
        if parts[-1] and words + size > max_words:
            parts.append([])
            words = 0
        parts[-1].append(segment)
        words += size
    return [p for p in parts if p]


def clean_summary(text: str) -> str:
    """Tidy whitespace but keep paragraphs; cap the length."""
    paragraphs = (" ".join(p.split()) for p in _BLANK_LINES.split(text))
    return "\n\n".join(p for p in paragraphs if p)[:MAX_SUMMARY_CHARS].strip()


class Finalizer:
    def __init__(
        self,
        *,
        repo: NotesRepository,
        ledger: LlmCallRepository,
        settings: SettingsStore,
        templates: TemplateRepository,
        provider_factory: Callable[[UserSettings], LLMProvider],
        single_call_words: int = SINGLE_CALL_WORDS,
        part_words: int = PART_WORDS,
    ) -> None:
        self._repo = repo
        self._ledger = ledger
        self._settings = settings
        self._templates = templates
        self._provider_factory = provider_factory
        self._single_call_words = single_call_words
        self._part_words = part_words

    async def run(self, meeting_id: str) -> FinalizeOutcome:
        segments = await self._repo.transcript(meeting_id)
        if not segments:
            logger.info("Nothing to finalize", extra={"meeting_id": meeting_id})
            return FinalizeOutcome(ran=False)

        user = (await self._settings.get()).values
        provider = self._provider_factory(user)
        model = user.final_model
        context = await self._repo.context(meeting_id)
        template = await self._template(context.template_id)
        manual = await self._repo.manual_notes(meeting_id)
        total_words = sum(count_words(seg.text) for seg, _ in segments)

        transcript: str | None = None
        digests: str | None = None
        if total_words <= self._single_call_words:
            parts = 1
            transcript = transcript_block(segments)
        else:
            chunks = split_parts(segments, self._part_words)
            parts = len(chunks)
            condensed: list[ChunkDigest] = []
            for number, chunk in enumerate(chunks, 1):
                result = await self._call(
                    meeting_id,
                    provider,
                    model,
                    PURPOSE_PART,
                    system=map_system_prompt(template),
                    user=map_user_message(
                        window=chunk,
                        part=number,
                        parts=parts,
                        participants=context.participants,
                    ),
                    output_type=ChunkDigest,
                )
                condensed.append(result.output)
            digests = digests_block(condensed)

        # Read the notes only now: they may have changed while parts were condensed.
        items = await self._repo.items(meeting_id)
        result = await self._call(
            meeting_id,
            provider,
            model,
            PURPOSE_FINAL,
            system=final_system_prompt(template),
            user=final_user_message(
                items=items,
                participants=context.participants,
                manual_notes=manual,
                transcript=transcript,
                digests=digests,
                duration_ms=segments[-1][1],
            ),
            output_type=FinalNotes,
        )
        final = result.output
        cited = {
            *(i for a in final.add for i in a.evidence),
            *(i for u in final.update for i in u.evidence),
            *(i for r in final.resolve for i in r.evidence),
        }
        refs = await self._repo.segment_refs(meeting_id, cited)
        clean = validate_delta(
            NotesDelta(
                rolling_summary="", add=final.add, update=final.update, resolve=final.resolve
            ),
            items,
            refs,
        )
        plan = plan_merge(clean, items)
        merges = validate_merges(final.merge, items)
        summary = clean_summary(final.executive_summary)
        written = await self._repo.apply_final(
            meeting_id,
            plan,
            merges,
            summary=summary,
            model=result.model,
            prompt_version=FINAL_PROMPT_VERSION,
            parts=parts,
        )
        logger.info(
            "Meeting finalized",
            extra={
                "meeting_id": meeting_id,
                "revision": written.revision,
                "parts": parts,
                "words": total_words,
                "items_created": len(plan.creates),
                "items_changed": len(plan.changes),
                "folded": written.folded,
                "dropped": clean.dropped,
                "blocked": plan.blocked,
                "summary_chars": len(summary),
            },
        )
        logger.debug("Final summary: %s", content(summary))
        return FinalizeOutcome(ran=True, parts=parts, revision=written.revision)

    async def _call[T: BaseModel](
        self,
        meeting_id: str,
        provider: LLMProvider,
        model: str,
        purpose: str,
        *,
        system: str,
        user: str,
        output_type: type[T],
    ) -> LLMResult[T]:
        started = time.monotonic()
        try:
            result = await provider.parse(
                model=model,
                system=system,
                user=user,
                output_type=output_type,
                max_tokens=MAX_OUTPUT_TOKENS,
            )
        except NotConfiguredError:
            raise  # no request was made: nothing to record, nothing left the Mac
        except ProviderError as exc:
            await self._record(meeting_id, provider, model, purpose, exc.usage, started, exc.code)
            raise
        await self._record(meeting_id, provider, result.model, purpose, result.usage, started, "ok")
        return result

    async def _record(
        self,
        meeting_id: str,
        provider: LLMProvider,
        model: str,
        purpose: str,
        usage: Usage,
        started: float,
        status: str,
    ) -> None:
        await self._ledger.record(
            meeting_id=meeting_id,
            purpose=purpose,
            provider=provider.name,
            is_local=provider.is_local,
            model=model,
            usage=usage,
            latency_ms=round((time.monotonic() - started) * 1000),
            status=status,
        )

    async def _template(self, template_id: str | None) -> Template:
        if template_id is None:
            return GENERAL_TEMPLATE
        try:
            return await self._templates.get(template_id)
        except NotFoundError:
            return GENERAL_TEMPLATE
