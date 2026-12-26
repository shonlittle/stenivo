"""Per-meeting transcription: utterances in, persisted transcript out.

- Final utterances are queued (system audio first, as in the Interview
  Assistant, so the user's own chatter never delays the other side) and
  transcribed one at a time on a worker thread.
- Interim text re-transcribes the latest in-progress speech per source, only
  when no final is waiting; stale interims are discarded. Interims may use at
  most ``interim_share`` of the worker's time: back to back they kept Whisper
  busy on every core and delayed finals (soak test, M8).
- Every final is **saved before it is published**, so a crash never loses a
  line the user already saw.
- Provider failures are retried with exponential backoff. Audio waiting
  meanwhile is bounded; beyond the bound the oldest is dropped and recorded
  as a visible gap in the transcript.
- ``drain()`` finishes outstanding transcription when a meeting stops.
- In-person meetings with voice separation (M9): final mic lines get word
  timings and go through the ``SpeakerSeparator``, which labels them
  "Speaker 1", "Speaker 2", … and splits a line where the voice changes.
  Each part is saved as its own segment. Live (interim) lines stay
  "Speaker".
"""

from __future__ import annotations

import asyncio
import contextlib
import heapq
import itertools
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from stenivo.audio.types import (
    SAMPLE_RATE,
    AudioEvent,
    PartialEvent,
    Utterance,
    UtteranceEvent,
)
from stenivo.domain.enums import AudioSource, RecordingMode
from stenivo.log import content
from stenivo.transcription.base import (
    Transcriber,
    TranscriptEvent,
    TranscriptFinal,
    TranscriptGap,
    TranscriptInterim,
    TranscriptionError,
    TranscriptionResult,
    TranscriptionStatus,
)
from stenivo.transcription.filters import clean_text
from stenivo.transcription.speakers import SpeakerSeparator, Turn

logger = logging.getLogger(__name__)

Publish = Callable[[TranscriptEvent], Awaitable[None]]
Sleep = Callable[[float], Awaitable[None]]

# One track with several people on it.
SEPARATED_MODES = frozenset({RecordingMode.IN_PERSON, RecordingMode.IMPORTED})

_PRIORITY = {AudioSource.SYSTEM: 0, AudioSource.MIC: 1}


def speaker_label(mode: RecordingMode, source: AudioSource) -> str:
    """Generic labels by audio source; never a guessed name."""
    if mode is RecordingMode.VIRTUAL:
        return "Me" if source is AudioSource.MIC else "Others"
    return "Speaker"


class SegmentStore(Protocol):
    async def add_segment(
        self,
        meeting_id: str,
        *,
        source: str,
        speaker_label: str,
        start_ms: int,
        end_ms: int,
        text: str,
        provider: str,
        confidence: float | None = None,
    ) -> int: ...

    async def add_gap(
        self, meeting_id: str, *, source: str, speaker_label: str, start_ms: int, end_ms: int
    ) -> int: ...


@dataclass(frozen=True)
class TranscriptionConfig:
    language: str = "en"
    max_backlog_seconds: float = 600.0  # audio kept while the provider is down
    retry_initial_seconds: float = 1.0
    retry_max_seconds: float = 30.0
    prompt_chars: int = 200  # previous text given to Whisper for continuity
    drain_timeout_seconds: float = 120.0
    # After an interim that took d seconds, the next waits about d * (1/share - 1).
    interim_share: float = 0.25
    terms: tuple[str, ...] = ()  # names and terms, as spelling hints (M25)


class TranscriptionService:
    def __init__(
        self,
        meeting_id: str,
        mode: RecordingMode,
        transcriber: Transcriber,
        store: SegmentStore,
        publish: Publish,
        config: TranscriptionConfig | None = None,
        *,
        sleep: Sleep = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        speakers: SpeakerSeparator | None = None,
    ) -> None:
        self.meeting_id = meeting_id
        self._mode = mode
        self._transcriber = transcriber
        self._store = store
        self._publish = publish
        self._cfg = config or TranscriptionConfig()
        self._sleep = sleep
        self._monotonic = monotonic
        self._interim_ready_at = 0.0
        self.speakers = speakers if mode in SEPARATED_MODES else None

        self._loop: asyncio.AbstractEventLoop | None = None
        self._finals: list[tuple[int, int, Utterance]] = []
        self._seq = itertools.count()
        self._partials: dict[AudioSource, Utterance] = {}
        self._wakeup = asyncio.Event()
        self._worker: asyncio.Task[None] | None = None
        self._stopping = False
        self._degraded = False
        self._last_final_end: dict[AudioSource, int] = {}
        self._context: dict[AudioSource, str] = {}
        self._pending_tasks: set[asyncio.Task[None]] = set()
        self._in_flight: Utterance | None = None

    # ----------------------------------------------------------- lifecycle

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._worker = asyncio.create_task(self._run(), name=f"transcribe-{self.meeting_id}")

    def submit(self, event: AudioEvent) -> None:
        """Thread-safe entry point for capture-engine events."""
        if not isinstance(event, UtteranceEvent | PartialEvent):
            return
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        loop.call_soon_threadsafe(self._accept, event)

    async def process(self, utterance: Utterance) -> None:
        """Transcribe and save one line now, without the live queue (imports, M24).

        A file can be read far faster than it is transcribed, so the caller
        waits for each line; the live queue would drop the oldest audio.
        """
        await self._final(utterance)

    async def drain(self) -> None:
        """Transcribe everything already queued, then stop the worker.

        If the provider is still failing after ``drain_timeout_seconds`` the
        remaining audio is recorded as gaps so the transcript stays honest.
        """
        # Stop *after* every event already submitted from capture threads:
        # call_soon_threadsafe is FIFO, so this lands behind them.
        loop = asyncio.get_running_loop()
        queued = loop.create_future()
        loop.call_soon_threadsafe(self._begin_stop, queued)
        await queued
        if self._worker is not None:
            try:
                await asyncio.wait_for(
                    asyncio.shield(self._worker), self._cfg.drain_timeout_seconds
                )
            except TimeoutError:
                self._worker.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await self._worker
                if self._in_flight is not None:
                    await self._record_gap(self._in_flight)
            self._worker = None
        while self._finals:
            _, _, utterance = heapq.heappop(self._finals)
            await self._record_gap(utterance)
        if self._pending_tasks:
            await asyncio.gather(*self._pending_tasks)

    def _begin_stop(self, done: asyncio.Future[None]) -> None:
        self._stopping = True
        self._partials.clear()
        self._wakeup.set()
        done.set_result(None)

    @property
    def backlog_seconds(self) -> float:
        return sum(len(u.samples) for _, _, u in self._finals) / SAMPLE_RATE

    # -------------------------------------------------------------- intake

    def _accept(self, event: UtteranceEvent | PartialEvent) -> None:
        utterance = event.utterance
        if isinstance(event, PartialEvent):
            if not self._stopping:
                self._partials[utterance.source] = utterance
        else:
            self._partials.pop(utterance.source, None)
            heapq.heappush(self._finals, (_PRIORITY[utterance.source], next(self._seq), utterance))
            self._enforce_backlog()
        self._wakeup.set()

    def _enforce_backlog(self) -> None:
        while len(self._finals) > 1 and self.backlog_seconds > self._cfg.max_backlog_seconds:
            # Drop the oldest audio (lowest start time), regardless of source.
            oldest = min(range(len(self._finals)), key=lambda i: self._finals[i][2].start_ms)
            _, _, dropped = self._finals.pop(oldest)
            heapq.heapify(self._finals)
            logger.warning(
                "Transcription backlog full; audio dropped",
                extra={"meeting_id": self.meeting_id, "dropped_ms": dropped.duration_ms},
            )
            task = asyncio.get_running_loop().create_task(self._record_gap(dropped))
            self._pending_tasks.add(task)
            task.add_done_callback(self._pending_tasks.discard)

    # -------------------------------------------------------------- worker

    async def _run(self) -> None:
        while True:
            if self._finals:
                _, _, utterance = heapq.heappop(self._finals)
                self._in_flight = utterance
                await self._final(utterance)
                self._in_flight = None
            elif self._partials and not self._degraded and not self._stopping:
                wait = self._interim_ready_at - self._monotonic()
                if wait > 0:  # interim budget used up: idle unless a final arrives
                    self._wakeup.clear()
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(self._wakeup.wait(), wait)
                    continue
                source = min(self._partials, key=lambda s: _PRIORITY[s])
                await self._interim(self._partials.pop(source))
            elif self._stopping:
                return
            else:
                self._wakeup.clear()
                await self._wakeup.wait()

    async def _call(
        self, utterance: Utterance, *, interim: bool = False, words: bool = False
    ) -> TranscriptionResult:
        prompt = self._context.get(utterance.source) or None
        return await asyncio.to_thread(
            self._transcriber.transcribe,
            utterance.samples,
            language=self._cfg.language,
            prompt=prompt,
            interim=interim,
            word_timestamps=words,
            terms=self._cfg.terms,
        )

    def _separates(self, source: AudioSource) -> bool:
        return self.speakers is not None and source is AudioSource.MIC

    async def _final(self, utterance: Utterance) -> None:
        delay = self._cfg.retry_initial_seconds
        while True:
            try:
                result = await self._call(utterance, words=self._separates(utterance.source))
                break
            except TranscriptionError as exc:
                if not self._degraded:
                    self._degraded = True
                    logger.warning("Transcription failing; retrying", extra={"error": str(exc)})
                await self._publish(
                    TranscriptionStatus(
                        state="degraded",
                        message=f"Transcription paused: {exc}. Retrying in {delay:.0f}s…",
                        backlog_seconds=self.backlog_seconds,
                    )
                )
                await self._sleep(delay)
                delay = min(delay * 2, self._cfg.retry_max_seconds)
        if self._degraded:
            self._degraded = False
            await self._publish(TranscriptionStatus(state="ok"))

        source = utterance.source
        self._last_final_end[source] = max(self._last_final_end.get(source, 0), utterance.end_ms)
        text = clean_text(result, utterance.duration_ms)
        label = speaker_label(self._mode, source)
        if not text:
            # Clear any interim line the UI is showing for this source.
            await self._publish(
                TranscriptInterim(
                    source=source.value,
                    speaker_label=label,
                    start_ms=utterance.start_ms,
                    end_ms=utterance.end_ms,
                    text="",
                )
            )
            return
        context = f"{self._context.get(source, '')} {text}".strip()
        self._context[source] = context[-self._cfg.prompt_chars :]
        turns = await self._turns(utterance, result) if self._separates(source) else []
        if not turns:
            await self._save(utterance, label, utterance.start_ms, utterance.end_ms, text)
            return
        for turn in turns:
            start = min(utterance.end_ms, utterance.start_ms + round(turn.start_s * 1000))
            end = min(utterance.end_ms, utterance.start_ms + round(turn.end_s * 1000))
            segment_id = await self._save(utterance, turn.label, start, max(start, end), turn.text)
            if self.speakers is not None:
                self.speakers.bind(turn.refs, segment_id)

    async def _turns(self, utterance: Utterance, result: TranscriptionResult) -> list[Turn]:
        """Speaker parts of a line; none (so one unlabelled line) if separation fails."""
        speakers = self.speakers
        if speakers is None:
            return []
        try:
            return await asyncio.to_thread(speakers.split, utterance.samples, result)
        except Exception as exc:
            logger.warning(
                "Voice separation failed for a line",
                extra={"meeting_id": self.meeting_id, "error": type(exc).__name__},
            )
            return []

    async def _save(
        self, utterance: Utterance, label: str, start_ms: int, end_ms: int, text: str
    ) -> int:
        """Persist, then publish (never the other way round)."""
        source = utterance.source
        segment_id = await self._store.add_segment(
            self.meeting_id,
            source=source.value,
            speaker_label=label,
            start_ms=start_ms,
            end_ms=end_ms,
            text=text,
            provider=self._transcriber.name,
        )
        logger.debug("Final transcript", extra={"segment_id": segment_id, "text": content(text)})
        await self._publish(
            TranscriptFinal(
                segment_id=segment_id,
                source=source.value,
                speaker_label=label,
                start_ms=start_ms,
                end_ms=end_ms,
                text=text,
            )
        )
        return segment_id

    async def _interim(self, utterance: Utterance) -> None:
        source = utterance.source
        if utterance.start_ms < self._last_final_end.get(source, -1):
            return  # that utterance has already been finalized
        started = self._monotonic()
        try:
            result = await self._call(utterance, interim=True)
        except TranscriptionError:
            return  # interims are best-effort; finals carry the retry logic
        finally:
            took = self._monotonic() - started
            share = min(1.0, max(0.01, self._cfg.interim_share))
            self._interim_ready_at = self._monotonic() + took * (1 / share - 1)
        if utterance.start_ms < self._last_final_end.get(source, -1) or self._finals:
            return  # superseded while we were transcribing
        text = clean_text(result, utterance.duration_ms)
        if text:
            await self._publish(
                TranscriptInterim(
                    source=source.value,
                    speaker_label=speaker_label(self._mode, source),
                    start_ms=utterance.start_ms,
                    end_ms=utterance.end_ms,
                    text=text,
                )
            )

    async def _record_gap(self, utterance: Utterance) -> None:
        source = utterance.source
        segment_id = await self._store.add_gap(
            self.meeting_id,
            source=source.value,
            speaker_label=speaker_label(self._mode, source),
            start_ms=utterance.start_ms,
            end_ms=utterance.end_ms,
        )
        await self._publish(
            TranscriptGap(
                segment_id=segment_id,
                source=source.value,
                start_ms=utterance.start_ms,
                end_ms=utterance.end_ms,
            )
        )
