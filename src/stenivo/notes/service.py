"""Runs incremental notes passes for live meetings.

One runner per recording meeting polls a ``NotesTrigger``; passes for a
meeting are serialised by a lock (single-flight), and manual refreshes
coalesce into the next pass. Each pass sends only the new transcript window
plus the current notes and rolling summary, so its cost does not grow with
the length of the meeting. Failures never block recording: they publish a
status the UI shows as a banner, and the trigger backs off and retries.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from stenivo.domain.notes import NotesStatus, NotesView
from stenivo.domain.template import GENERAL_TEMPLATE, Template
from stenivo.domain.user_settings import UserSettings
from stenivo.llm.base import LLMProvider, NotConfiguredError, ProviderError, Usage
from stenivo.log import content
from stenivo.notes.budget import discussion_room
from stenivo.notes.merge import plan_merge
from stenivo.notes.prompts import PROMPT_VERSION, system_prompt, user_message
from stenivo.notes.scheduler import NotesTrigger
from stenivo.notes.schemas import NotesDelta
from stenivo.notes.validate import validate_delta
from stenivo.session.hub import EventHub
from stenivo.storage.errors import NotFoundError
from stenivo.storage.notes import LlmCallRepository, NotesRepository, count_words
from stenivo.storage.settings_store import SettingsStore
from stenivo.storage.templates import TemplateRepository

logger = logging.getLogger(__name__)

WINDOW_WORDS = 2500  # bounds input tokens per call (~3.5k) whatever the backlog
MAX_OUTPUT_TOKENS = 16_000  # includes the model's thinking
FLUSH_TIMEOUT_SECONDS = 90.0
PURPOSE = "notes.incremental"


@dataclass(frozen=True)
class PassResult:
    ran: bool  # a model call was made
    has_more: bool  # transcript remains beyond this window


@dataclass
class _Runner:
    trigger: NotesTrigger
    task: asyncio.Task[None] | None = None


class NotesService:
    def __init__(
        self,
        *,
        repo: NotesRepository,
        ledger: LlmCallRepository,
        settings: SettingsStore,
        templates: TemplateRepository,
        hub: EventHub,
        provider_factory: Callable[[UserSettings], LLMProvider],
        clock: Callable[[], float] = time.monotonic,
        poll_seconds: float = 1.0,
    ) -> None:
        self._repo = repo
        self._ledger = ledger
        self._settings = settings
        self._templates = templates
        self._hub = hub
        self._provider_factory = provider_factory
        self._clock = clock
        self._poll = poll_seconds
        self._runners: dict[str, _Runner] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._status: dict[str, NotesStatus] = {}
        self._background: set[asyncio.Task[PassResult]] = set()

    # --------------------------------------------------------------- queries

    async def view(self, meeting_id: str) -> NotesView:
        items = [i for i in await self._repo.items(meeting_id) if not i.deleted]
        progress = await self._repo.progress(meeting_id)
        return NotesView(
            meeting_id=meeting_id,
            items=items,
            rolling_summary=progress.rolling_summary,
            revision=await self._repo.revision(meeting_id),
            status=self._status.get(meeting_id, NotesStatus()),
            usage=await self._ledger.totals(meeting_id),
            final_summary=await self._repo.final_summary(meeting_id),
        )

    def is_running(self, meeting_id: str) -> bool:
        return meeting_id in self._runners

    # -------------------------------------------------------------- lifecycle

    async def start(self, meeting_id: str) -> None:
        """Begin automatic passes for a recording meeting (also after resume)."""
        if meeting_id in self._runners:
            return
        user = (await self._settings.get()).values
        progress = await self._repo.progress(meeting_id)
        trigger = NotesTrigger(
            interval=user.notes_interval_seconds,
            min_words=user.notes_min_new_words,
            last_run_at=self._clock(),
        )
        # Transcript left unprocessed by an interruption counts straight away.
        trigger.add_words(
            await self._repo.pending_words(meeting_id, after_id=progress.last_segment_id)
        )
        runner = _Runner(trigger)
        self._runners[meeting_id] = runner
        runner.task = asyncio.create_task(self._loop(meeting_id, runner))

    def on_final(self, meeting_id: str, text: str) -> None:
        """A final transcript segment was saved (called on the event loop)."""
        runner = self._runners.get(meeting_id)
        if runner is not None:
            runner.trigger.add_words(count_words(text))

    async def refresh(self, meeting_id: str) -> NotesStatus:
        """User asked for notes now. Coalesces with a pass already running."""
        runner = self._runners.get(meeting_id)
        if runner is not None:
            runner.trigger.request_refresh()
        else:
            task = asyncio.create_task(self._run_safely(meeting_id))
            self._background.add(task)
            task.add_done_callback(self._background.discard)
        return self._status.get(meeting_id, NotesStatus())

    async def stop(self, meeting_id: str, *, flush: bool) -> None:
        """Stop automatic passes; optionally process what's left first."""
        runner = self._runners.pop(meeting_id, None)
        if runner is not None and runner.task is not None:
            if flush:
                # Let a pass already waiting on the model finish and save:
                # cancelling it would throw the answer away and pay for the
                # same window again in the flush.
                async with self._locks.setdefault(meeting_id, asyncio.Lock()):
                    runner.task.cancel()
            else:
                runner.task.cancel()  # shutdown: don't wait for the model
            with contextlib.suppress(asyncio.CancelledError):
                await runner.task
        if not flush:
            return
        try:
            async with asyncio.timeout(FLUSH_TIMEOUT_SECONDS):
                while (await self._run_safely(meeting_id)).has_more:
                    pass
        except TimeoutError:
            logger.warning("Final notes pass timed out", extra={"meeting_id": meeting_id})

    async def shutdown(self) -> None:
        for meeting_id in list(self._runners):
            await self.stop(meeting_id, flush=False)
        for task in list(self._background):
            task.cancel()
        await asyncio.gather(*self._background, return_exceptions=True)

    # ------------------------------------------------------------------ passes

    async def _loop(self, meeting_id: str, runner: _Runner) -> None:
        trigger = runner.trigger
        while True:
            await asyncio.sleep(self._poll)
            if not trigger.due(self._clock()):
                continue
            words = trigger.begin()
            try:
                result = await self.run_pass(meeting_id)
            except ProviderError as exc:
                delay = trigger.failed(self._clock(), words, retryable=exc.retryable)
                logger.warning(
                    "Notes pass failed",
                    extra={"meeting_id": meeting_id, "code": exc.code, "retry_in_s": delay},
                )
                continue
            except Exception:
                logger.exception("Notes pass crashed", extra={"meeting_id": meeting_id})
                trigger.failed(self._clock(), words, retryable=True)
                self._set_status(meeting_id, "error", "AI notes hit an unexpected error.")
                continue
            trigger.succeeded(self._clock(), has_more=result.has_more)

    async def _run_safely(self, meeting_id: str) -> PassResult:
        try:
            return await self.run_pass(meeting_id)
        except ProviderError:
            return PassResult(ran=False, has_more=False)  # status already published
        except NotFoundError:
            return PassResult(ran=False, has_more=False)
        except Exception:
            logger.exception("Notes pass crashed", extra={"meeting_id": meeting_id})
            self._set_status(meeting_id, "error", "AI notes hit an unexpected error.")
            return PassResult(ran=False, has_more=False)

    async def run_pass(self, meeting_id: str) -> PassResult:
        """Process the next transcript window. Raises ``ProviderError`` on failure."""
        lock = self._locks.setdefault(meeting_id, asyncio.Lock())
        async with lock:
            progress = await self._repo.progress(meeting_id)
            window = await self._repo.window(
                meeting_id, after_id=progress.last_segment_id, max_words=WINDOW_WORDS
            )
            if not window.segments:
                if window.last_id > progress.last_segment_id:  # only gaps
                    await self._repo.advance(
                        meeting_id,
                        last_segment_id=window.last_id,
                        rolling_summary=progress.rolling_summary,
                    )
                return PassResult(ran=False, has_more=window.has_more)

            user_settings = (await self._settings.get()).values
            provider = self._provider_factory(user_settings)
            model = user_settings.incremental_model
            items = await self._repo.items(meeting_id)
            context = await self._repo.context(meeting_id)
            template = await self._template(context.template_id)

            self._set_status(meeting_id, "running", None)
            started = time.monotonic()
            try:
                result = await provider.parse(
                    model=model,
                    system=system_prompt(template),
                    user=user_message(
                        items=items,
                        rolling_summary=progress.rolling_summary,
                        window=window.segments,
                        participants=context.participants,
                    ),
                    output_type=NotesDelta,
                    max_tokens=MAX_OUTPUT_TOKENS,
                )
            except NotConfiguredError as exc:
                self._set_status(meeting_id, "disabled", str(exc))
                raise
            except ProviderError as exc:
                await self._record(meeting_id, provider, model, exc.usage, started, status=exc.code)
                self._set_status(meeting_id, "error", str(exc))
                raise
            await self._record(
                meeting_id, provider, result.model, result.usage, started, status="ok"
            )

            window_refs = {seg.id: seg for seg, _ in window.segments}
            known = {e for item in items for e in item.evidence}
            delta = result.output
            cited = {
                *(i for a in delta.add for i in a.evidence),
                *(i for u in delta.update for i in u.evidence),
                *(i for r in delta.resolve for i in r.evidence),
            }
            refs = dict(window_refs)
            refs.update(
                await self._repo.segment_refs(meeting_id, (cited & known) - set(window_refs))
            )
            clean = validate_delta(result.output, items, refs)
            plan = plan_merge(
                clean, items, discussion_room=discussion_room(items, window.segments[-1][1])
            )
            revision = await self._repo.apply(
                meeting_id,
                plan,
                rolling_summary=clean.rolling_summary or progress.rolling_summary,
                last_segment_id=window.last_id,
                model=result.model,
                prompt_version=PROMPT_VERSION,
            )
            logger.info(
                "Notes pass done",
                extra={
                    "meeting_id": meeting_id,
                    "revision": revision,
                    "segments": len(window.segments),
                    "words": window.words,
                    "items_created": len(plan.creates),
                    "items_changed": len(plan.changes),
                    "merged": plan.merged,
                    "dropped": clean.dropped,
                    "blocked": plan.blocked,
                    "capped": plan.capped,
                    "input_tokens": result.usage.input_tokens,
                    "output_tokens": result.usage.output_tokens,
                    "cache_read_tokens": result.usage.cache_read_tokens,
                    "latency_ms": result.latency_ms,
                },
            )
            logger.debug("Notes summary: %s", content(clean.rolling_summary))
            self._status[meeting_id] = NotesStatus(state="idle", last_run_at=datetime.now(UTC))
            await self.publish_view(meeting_id)
            return PassResult(ran=True, has_more=window.has_more)

    async def publish_view(self, meeting_id: str) -> None:
        view = await self.view(meeting_id)
        self._hub.publish(
            meeting_id, {"type": "notes.updated", "notes": view.model_dump(mode="json")}
        )

    # ---------------------------------------------------------------- helpers

    async def _template(self, template_id: str | None) -> Template:
        if template_id is None:
            return GENERAL_TEMPLATE
        try:
            return await self._templates.get(template_id)
        except NotFoundError:
            return GENERAL_TEMPLATE

    async def _record(
        self,
        meeting_id: str,
        provider: LLMProvider,
        model: str,
        usage: Usage,
        started: float,
        *,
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

    def _set_status(self, meeting_id: str, state: str, message: str | None) -> None:
        previous = self._status.get(meeting_id, NotesStatus())
        status = NotesStatus.model_validate(
            {"state": state, "message": message, "last_run_at": previous.last_run_at}
        )
        self._status[meeting_id] = status
        self._hub.publish(
            meeting_id, {"type": "notes.status", "status": status.model_dump(mode="json")}
        )
