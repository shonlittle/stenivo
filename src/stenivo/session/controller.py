"""The session controller: the only code that starts, pauses and stops recording.

It owns at most one live session. Every status change is written to the
database *before* the side effect (opening devices, stopping capture), so a
crash at any point leaves the meeting in a state startup recovery can fix.
Audio events arrive on capture threads and are bridged onto the event loop.

Stopping returns as soon as capture has stopped and the last audio is
transcribed. Post-meeting processing (the last notes pass, consolidation and
the summary) then runs in the background while the meeting is
``finalizing``; it ends in ``completed``, or in ``needs_attention`` with all
data kept and a retry (``finish``) offered. Another meeting can be recorded
meanwhile.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from stenivo.audio.backend import AudioBackend
from stenivo.audio.clock import MeetingClock
from stenivo.audio.devices import list_devices
from stenivo.audio.engine import (
    MODE_SOURCES,
    CaptureEngine,
    CaptureError,
    DeviceSelection,
    pipeline_config,
    validate_selection,
)
from stenivo.audio.recorder import FlacRecorder
from stenivo.audio.sources import DeviceSource, Source, SourceUnavailableError, SyntheticSource
from stenivo.audio.tap import THIS_MAC, TapHelperSource, list_audio_apps, tap_enabled
from stenivo.audio.types import (
    AudioEvent,
    LevelEvent,
    SourceState,
    StatusEvent,
    WarningEvent,
)
from stenivo.config import Settings
from stenivo.domain.enums import AudioSource, MeetingStatus, RecordingMode
from stenivo.domain.imports import ImportView
from stenivo.domain.meeting_end import (
    FAREWELL_SILENCE_SECONDS,
    FAREWELL_WINDOW_SECONDS,
    EndReason,
    EndWatch,
)
from stenivo.domain.session import (
    EndCheckView,
    SessionSnapshot,
    SourceView,
    SourceWarning,
    StartRequest,
    TranscriptionView,
    allowed_actions,
)
from stenivo.domain.terms import meeting_terms
from stenivo.domain.user_settings import AudioApp, UserSettings
from stenivo.llm.base import ProviderError
from stenivo.notes.finalize import Finalizer
from stenivo.notes.service import NotesService
from stenivo.notes.topics import TopicService
from stenivo.session.hub import EventHub
from stenivo.session.notify import NoNotifier, Notifier
from stenivo.session.power import KeepAwake, NoKeepAwake, SleepDetector
from stenivo.storage.errors import ConflictError
from stenivo.storage.sessions import SessionStore
from stenivo.storage.settings_store import SettingsStore
from stenivo.storage.transcripts import TranscriptRepository
from stenivo.transcription.base import (
    Transcriber,
    TranscriptEvent,
    TranscriptFinal,
    TranscriptionStatus,
)
from stenivo.transcription.fake import FakeTranscriber
from stenivo.transcription.service import TranscriptionConfig, TranscriptionService
from stenivo.transcription.speakers import SpeakerModelManager, SpeakerSeparator, ToneEmbedder
from stenivo.transcription.whisper import WhisperModelManager, WhisperTranscriber

logger = logging.getLogger(__name__)

HEARTBEAT_SECONDS = 5.0
END_CHECK_SECONDS = 1.0  # how often to ask "has the meeting ended?" (M17)
SLEEP_NOTICE_SECONDS = 120.0
_CANNOT_START = {
    MeetingStatus.RECORDING: "This meeting is already recording.",
    MeetingStatus.PAUSED: "This meeting is paused. Resume it instead.",
    MeetingStatus.FINALIZING: "This meeting has ended and its summary is being written.",
    MeetingStatus.COMPLETED: "This meeting has ended. Start a new meeting to record again.",
    MeetingStatus.NEEDS_ATTENTION: "This meeting has ended. Use Retry summary to finish it.",
    MeetingStatus.IMPORTING: "This recording is being imported.",
}
NO_VOICE_MODEL = (
    "Voices aren't being told apart: the voice model isn't downloaded. "
    "Get it in Settings > Transcription."
)
TAP_UNAVAILABLE = (
    "Recording system audio without BlackHole isn't available here (it needs macOS "
    "14.4 or later and the stenivo-tap helper from scripts/setup.sh). Using BlackHole "
    "instead if it is installed; see README > System audio."
)
ONE_APP_NEEDS_TAP = 'Only "This Mac" can record one app\'s sound. Choose it under System audio.'
APP_NOT_FOUND = (
    "That app isn't using audio right now. Open it, or choose Everything on this Mac, "
    "and start again."
)
FINALIZE_FAILED = "The summary couldn't be written. Your transcript and notes are saved."


class SessionError(ConflictError):
    """A session request that can't be carried out now (shown to the user)."""


class SourceFactory(Protocol):
    def __call__(self, kind: AudioSource, device_name: str) -> Source: ...


@dataclass
class _SourceLive:
    state: str = SourceState.STARTING.value
    device_name: str | None = None
    app: str | None = None  # the only app recorded (M23)
    warnings: dict[str, str] = field(default_factory=dict[str, str])


@dataclass
class _Active:
    meeting_id: str
    mode: RecordingMode
    engine: CaptureEngine
    transcription: TranscriptionService
    transcriber: Transcriber
    recorder: FlacRecorder | None
    span_id: int
    sources: dict[AudioSource, _SourceLive]
    transcription_state: str = "ok"
    transcription_message: str | None = None
    paused_since: float | None = None
    paused_ms: int = 0
    heartbeat: asyncio.Task[None] | None = None
    sleep: SleepDetector = field(default_factory=SleepDetector)
    slept_notice_at: float | None = None  # monotonic time the sleep notice went up
    # Meeting end (M17): None when this recording doesn't ask.
    end_watch: EndWatch | None = None
    end_countdown_s: float = 120.0
    end_check: _EndCheck | None = None
    end_task: asyncio.Task[None] | None = None
    last_speech_at: datetime | None = None  # wall clock, saved when it stops


@dataclass
class _EndCheck:
    """An open "has the meeting ended?" question; times in meeting seconds."""

    reason: EndReason
    deadline: float


class SessionController:
    def __init__(
        self,
        *,
        env: Settings,
        store: SessionStore,
        settings: SettingsStore,
        transcripts: TranscriptRepository,
        whisper: WhisperModelManager,
        audio_backend: AudioBackend,
        hub: EventHub,
        data_dir: Path,
        source_factory: SourceFactory | None = None,
        transcriber_factory: Callable[[UserSettings], Transcriber] | None = None,
        transcription_config: TranscriptionConfig | None = None,
        notes: NotesService | None = None,
        finalizer: Finalizer | None = None,
        keep_awake: KeepAwake | None = None,
        voices: SpeakerModelManager | None = None,
        notifier: Notifier | None = None,
        topics: TopicService | None = None,
    ) -> None:
        self._env = env
        self._store = store
        self._settings = settings
        self._transcripts = transcripts
        self._whisper = whisper
        self._voices = voices
        self._backend = audio_backend
        self._hub = hub
        self._data_dir = data_dir
        self._source_factory = source_factory or self._default_source
        self._transcriber_factory = transcriber_factory
        self._transcription_config = transcription_config
        self._notes = notes
        self._finalizer = finalizer
        self._topics = topics
        self._keep_awake: KeepAwake = keep_awake or NoKeepAwake()
        self._notifier: Notifier = notifier or NoNotifier()
        self._auto_stops: set[asyncio.Task[None]] = set()
        self._active: _Active | None = None
        self._lock = asyncio.Lock()
        self._finalizing: dict[str, asyncio.Task[None]] = {}
        self._attention: dict[str, str] = {}  # why a meeting needs attention (this run)
        self._imports: dict[str, ImportView] = {}  # progress, from ImportService (M24)

    # ------------------------------------------------------------- queries

    @property
    def active_meeting_id(self) -> str | None:
        return self._active.meeting_id if self._active else None

    async def snapshot(self, meeting_id: str) -> SessionSnapshot:
        status, mode, duration_ms = await self._store.status(meeting_id)
        active = self._active if self._active and self._active.meeting_id == meeting_id else None
        if active is None:
            return SessionSnapshot(
                meeting_id=meeting_id,
                status=status,
                mode=mode,
                live=False,
                elapsed_ms=duration_ms,
                allowed_actions=allowed_actions(status, mode),
                attention=self._attention_for(meeting_id, status),
                importing=self._imports.get(meeting_id),
                seq=self._hub.seq,
            )
        return SessionSnapshot(
            meeting_id=meeting_id,
            status=status,
            mode=mode,
            live=True,
            elapsed_ms=active.engine.clock.ms(),
            allowed_actions=allowed_actions(status),
            sources=[
                SourceView(
                    source=kind.value,
                    state=live.state,
                    device_name=live.device_name,
                    app=live.app,
                    warnings=[
                        SourceWarning(code=c, message=msg) for c, msg in live.warnings.items()
                    ],
                )
                for kind, live in active.sources.items()
            ],
            transcription=TranscriptionView(
                provider=active.transcriber.name,
                is_local=active.transcriber.is_local,
                state="degraded" if active.transcription_state == "degraded" else "ok",
                message=active.transcription_message,
            ),
            end_check=self._end_view(active),
            end_detection=active.end_watch is not None,
            seq=self._hub.seq,
        )

    # ------------------------------------------------------------ commands

    async def start(self, meeting_id: str, request: StartRequest) -> SessionSnapshot:
        async with self._lock:
            if self._active is not None:
                if self._active.meeting_id == meeting_id:
                    return await self.snapshot(meeting_id)
                raise SessionError("Another meeting is already recording. Stop it first.")
            status, mode_value, duration_ms = await self._store.status(meeting_id)
            if (
                status not in (MeetingStatus.DRAFT, MeetingStatus.INTERRUPTED)
                or mode_value == RecordingMode.IMPORTED
            ):
                raise SessionError(_CANNOT_START.get(status, "This meeting can't be recorded now."))
            mode = RecordingMode(mode_value)
            user = (await self._settings.get()).values

            selection, device_notice = await asyncio.to_thread(
                self._resolve_devices, mode, request, user
            )
            app, app_notice = await self._choose_app(mode, selection, request, user)
            transcriber = await self.make_transcriber(user)
            sources = {
                kind: self._source_factory(kind, selection.for_source(kind) or "")
                for kind in MODE_SOURCES[mode]
            }
            if app is not None:
                sources[AudioSource.SYSTEM] = TapHelperSource(self._env.tap_helper, app=app)
            clock = MeetingClock(offset_ms=duration_ms)
            recorder = FlacRecorder(self._data_dir, meeting_id) if user.keep_raw_audio else None
            loop = asyncio.get_running_loop()
            live_sources = {
                kind: _SourceLive(device_name=sources[kind].device_name) for kind in sources
            }

            if device_notice and AudioSource.SYSTEM in live_sources:
                live_sources[AudioSource.SYSTEM].warnings["tap_unavailable"] = device_notice

            if AudioSource.SYSTEM in live_sources:
                live_sources[AudioSource.SYSTEM].app = app.name if app else None
                if app_notice:
                    live_sources[AudioSource.SYSTEM].warnings["app_not_running"] = app_notice

            separator, voice_warning = await self._make_separator(meeting_id, mode, user, request)
            if voice_warning and AudioSource.MIC in live_sources:
                live_sources[AudioSource.MIC].warnings["voices"] = voice_warning

            terms, terms_warning = await self.choose_terms(meeting_id, user, transcriber)
            if terms_warning:
                next(iter(live_sources.values())).warnings["terms"] = terms_warning

            async def publish(event: TranscriptEvent) -> None:
                self._on_transcript_event(meeting_id, event)

            service = TranscriptionService(
                meeting_id,
                mode,
                transcriber,
                self._transcripts,
                publish,
                replace(self._transcription_config or TranscriptionConfig(), terms=terms),
                speakers=separator,
            )

            def emit(event: AudioEvent) -> None:  # capture threads
                service.submit(event)
                if isinstance(event, LevelEvent | StatusEvent | WarningEvent):
                    with contextlib.suppress(RuntimeError):  # loop closed at shutdown
                        loop.call_soon_threadsafe(self._on_audio_event, meeting_id, event)

            echo_gate = request.echo_gate_seconds
            if echo_gate is None:
                echo_gate = user.echo_gate_seconds
            engine = CaptureEngine(
                sources,
                emit,
                pipeline_config(self._env, echo_gate_seconds=echo_gate),
                clock=clock,
                on_audio=recorder.write if recorder else None,
            )

            # Persist first, then open devices; roll back if they fail.
            now = datetime.now(UTC)
            await self._store.transition(meeting_id, "start")
            await self._store.mark_started(meeting_id, now)
            span_id = await self._store.open_span(meeting_id, now)
            await self._transcripts.mark_provider(
                meeting_id, name=transcriber.name, is_local=transcriber.is_local
            )
            await service.start()
            active = _Active(
                meeting_id=meeting_id,
                mode=mode,
                engine=engine,
                transcription=service,
                transcriber=transcriber,
                recorder=recorder,
                span_id=span_id,
                sources=live_sources,
            )
            # Registered before devices open, so their first status events land.
            self._active = active
            try:
                await asyncio.to_thread(engine.start)
            except CaptureError as exc:
                self._active = None
                await service.drain()
                await self._store.close_span(span_id, datetime.now(UTC), 0)
                await self._store.revert_start(meeting_id, status)
                raise SessionError(str(exc)) from exc
            self._keep_awake.hold()
            if request.system_app is not None and selection.system == THIS_MAC:
                await self._settings.update({"audio_app": app.model_dump() if app else None})
            active.heartbeat = asyncio.create_task(self._heartbeat(active))
            if user.end_detection:
                scale = self._env.end_timing_scale
                active.end_watch = EndWatch(
                    start=engine.clock.seconds(),
                    silence_s=user.end_silence_minutes * 60 * scale,
                    farewell_silence_s=FAREWELL_SILENCE_SECONDS * scale,
                    farewell_window_s=FAREWELL_WINDOW_SECONDS * scale,
                )
                active.end_countdown_s = user.end_countdown_minutes * 60 * scale
                active.end_task = asyncio.create_task(self._watch_end(active))
            if self._notes is not None:
                await self._notes.start(meeting_id)
            logger.info("Recording started", extra={"meeting_id": meeting_id, "mode": mode.value})
            return await self._publish_state(meeting_id)

    async def pause(self, meeting_id: str) -> SessionSnapshot:
        async with self._lock:
            active = self._require_active(meeting_id)
            await self._store.transition(meeting_id, "pause")
            active.engine.pause()
            if active.end_check is not None:  # a paused meeting is never asked
                active.end_check = None
                self._publish_end_check(active)
            active.paused_since = time.monotonic()
            self._keep_awake.release()  # paused: the Mac may sleep
            await self._store.save_duration(meeting_id, active.engine.clock.ms())
            return await self._publish_state(meeting_id)

    async def resume(self, meeting_id: str) -> SessionSnapshot:
        async with self._lock:
            active = self._require_active(meeting_id)
            await self._store.transition(meeting_id, "resume")
            active.engine.resume()
            self._keep_awake.hold()
            if active.paused_since is not None:
                active.paused_ms += round((time.monotonic() - active.paused_since) * 1000)
                active.paused_since = None
            return await self._publish_state(meeting_id)

    async def stop(self, meeting_id: str, *, auto: bool = False) -> SessionSnapshot:
        """Stop recording; ``auto`` when nobody answered "has the meeting ended?"."""
        async with self._lock:
            active = self._require_active(meeting_id)
            if auto and active.end_check is None:  # answered (or spoken over) meanwhile
                return await self.snapshot(meeting_id)
            active.end_check = None
            await self._store.transition(
                meeting_id,
                "stop",
                stop_reason="auto" if auto else "user",
                last_speech_at=active.last_speech_at,
            )
            await self._publish_state(meeting_id)
            try:
                await self._wind_down(active)
            except Exception:
                logger.exception("Stopping capture failed", extra={"meeting_id": meeting_id})
                self._attention[meeting_id] = (
                    "Saving the end of the recording failed. What was captured is saved."
                )
                await self._store.transition(meeting_id, "fail")
                return await self._publish_state(meeting_id)
            logger.info("Recording stopped", extra={"meeting_id": meeting_id, "auto": auto})
            self._launch_finalize(meeting_id)
            return await self.snapshot(meeting_id)

    async def keep(self, meeting_id: str, *, stop_asking: bool = False) -> SessionSnapshot:
        """The meeting hasn't ended: keep recording (and maybe stop asking)."""
        async with self._lock:
            active = self._require_active(meeting_id)
            if active.end_watch is not None:
                active.end_watch.disarm()  # ask again only after new speech
            if stop_asking:
                self._stop_watching(active)
            had_question = active.end_check is not None
            active.end_check = None
            logger.info(
                "Recording kept going",
                extra={"meeting_id": meeting_id, "asked": had_question, "stop_asking": stop_asking},
            )
            if had_question:
                self._publish_end_check(active)
            return await self._publish_state(meeting_id)

    async def record_everything(self, meeting_id: str) -> SessionSnapshot:
        """Stop recording only one app's sound; the recording goes on (M23, D68)."""
        async with self._lock:
            active = self._require_active(meeting_id)
            pipeline = active.engine.pipelines.get(AudioSource.SYSTEM)
            if pipeline is not None and isinstance(pipeline.source, TapHelperSource):
                await asyncio.to_thread(pipeline.source.record_everything)
                live = active.sources[AudioSource.SYSTEM]
                live.app = None
                live.warnings.pop("app_not_heard", None)
            return await self._publish_state(meeting_id)

    async def check_end(self, meeting_id: str, now: float | None = None) -> None:
        """Ask, or stop when the question went unanswered (``now``: meeting seconds)."""
        active = self._active
        if active is None or active.meeting_id != meeting_id or active.end_watch is None:
            return
        if active.engine.clock.paused:
            return
        if now is None:
            now = active.engine.clock.seconds()
        check = active.end_check
        if check is not None:
            if now >= check.deadline:
                self._launch_auto_stop(meeting_id)
            return
        reason = active.end_watch.check(now)
        if reason is None:
            return
        active.end_watch.disarm()
        active.end_check = _EndCheck(reason=reason, deadline=now + active.end_countdown_s)
        logger.info(
            "Asking whether the meeting has ended",
            extra={
                "meeting_id": meeting_id,
                "reason": reason,
                "silent_seconds": round(now - active.end_watch.last_speech),
            },
        )
        self._publish_end_check(active, now)
        self._notifier.meeting_may_have_ended()

    async def finish(self, meeting_id: str) -> SessionSnapshot:
        """Finish an interrupted meeting, or retry one that needs attention."""
        async with self._lock:
            if self._active is not None and self._active.meeting_id == meeting_id:
                raise SessionError("Stop the recording first")
            await self._store.transition(meeting_id, "finish")
            self._attention.pop(meeting_id, None)
            self._launch_finalize(meeting_id)
            return await self._publish_state(meeting_id)

    # ------------------------------------------------------------- imports

    async def begin_import(self, meeting_id: str, recorded_at: datetime, duration_ms: int) -> None:
        async with self._lock:
            await self._store.transition(meeting_id, "import", duration_ms=duration_ms)
            await self._store.mark_started(meeting_id, recorded_at)

    async def finish_import(self, meeting_id: str) -> None:
        """The file is transcribed: write the notes and summary as after a recording."""
        async with self._lock:
            await self._store.transition(meeting_id, "imported")
            self._imports.pop(meeting_id, None)
            self._launch_finalize(meeting_id)
            await self._publish_state(meeting_id)

    async def discard_import(self, meeting_id: str) -> None:
        async with self._lock:
            await self._store.transition(meeting_id, "discard")

    def set_import(self, meeting_id: str, view: ImportView | None) -> None:
        if view is None:
            self._imports.pop(meeting_id, None)
            return
        self._imports[meeting_id] = view
        self._hub.publish(
            meeting_id, {"type": "import.progress", "progress": view.model_dump(mode="json")}
        )

    async def wait_finalized(self, meeting_id: str) -> SessionSnapshot:
        """Wait for background post-meeting processing (tests, tools)."""
        task = self._finalizing.get(meeting_id)
        if task is not None:
            await asyncio.shield(task)
        return await self.snapshot(meeting_id)

    async def shutdown(self) -> None:
        """App exit: keep everything captured, leave meetings resumable or finishable."""
        async with self._lock:
            pending = list(self._finalizing.items())
            for _, task in pending:
                task.cancel()
            await asyncio.gather(*(task for _, task in pending), return_exceptions=True)
            for meeting_id, _ in pending:
                await self._store.mark_interrupted(meeting_id)
            active = self._active
            if active is None:
                return
            meeting_id = active.meeting_id
            await self._stop_notes(meeting_id, flush=False)
            await self._wind_down(active)
            await self._store.mark_interrupted(meeting_id)
            logger.info("Recording interrupted by shutdown", extra={"meeting_id": meeting_id})

    # ------------------------------------------------- post-meeting processing

    def _launch_finalize(self, meeting_id: str) -> None:
        task = asyncio.create_task(self._finalize(meeting_id))
        self._finalizing[meeting_id] = task

        def forget(done: asyncio.Task[None]) -> None:
            if self._finalizing.get(meeting_id) is done:
                del self._finalizing[meeting_id]

        task.add_done_callback(forget)

    async def _finalize(self, meeting_id: str) -> None:
        """Last notes pass, then consolidation and the summary. Never raises."""
        started = time.monotonic()
        try:
            # A live meeting has a stretch its running notes haven't seen. An import has
            # no running notes: the finalizer reads the whole transcript once (M24).
            _, mode, _ = await self._store.status(meeting_id)
            await self._stop_notes(meeting_id, flush=mode != RecordingMode.IMPORTED)
            if self._finalizer is not None:
                await self._finalizer.run(meeting_id)
        except asyncio.CancelledError:
            raise  # shutdown: the meeting is marked interrupted
        except ProviderError as exc:
            logger.warning(
                "Post-meeting processing failed",
                extra={"meeting_id": meeting_id, "code": exc.code},
            )
            await self._end_finalize(meeting_id, failed=f"{FINALIZE_FAILED} {exc}")
            return
        except Exception:
            logger.exception("Post-meeting processing crashed", extra={"meeting_id": meeting_id})
            await self._end_finalize(meeting_id, failed=FINALIZE_FAILED)
            return
        await self._end_finalize(meeting_id, failed=None)
        logger.info(
            "Meeting completed",
            extra={
                "meeting_id": meeting_id,
                "finalize_ms": round((time.monotonic() - started) * 1000),
            },
        )
        if self._topics is not None:
            # After the status change: finding topics never holds up or fails the meeting.
            await self._topics.after_meeting(meeting_id)

    async def _end_finalize(self, meeting_id: str, *, failed: str | None) -> None:
        try:
            if failed is None:
                await self._store.complete(meeting_id)
            else:
                self._attention[meeting_id] = failed
                await self._store.transition(meeting_id, "fail")
            if self._notes is not None:
                await self._notes.publish_view(meeting_id)
            await self._publish_state(meeting_id)
        except Exception:  # e.g. the meeting was deleted meanwhile
            logger.exception(
                "Ending post-meeting processing failed", extra={"meeting_id": meeting_id}
            )

    def _attention_for(self, meeting_id: str, status: MeetingStatus) -> str | None:
        if status is not MeetingStatus.NEEDS_ATTENTION:
            return None
        return self._attention.get(meeting_id, FINALIZE_FAILED)

    # ------------------------------------------------------------- helpers

    async def _wind_down(self, active: _Active) -> None:
        """Stop capture, transcribe what's left, save files and timing."""
        if active.heartbeat is not None:
            active.heartbeat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await active.heartbeat
        self._stop_watching(active)
        try:
            await asyncio.to_thread(active.engine.stop)
            await active.transcription.drain()
            if active.transcription.speakers is not None:
                await self.settle_speakers(active.meeting_id, active.transcription.speakers)
            if active.paused_since is not None:
                active.paused_ms += round((time.monotonic() - active.paused_since) * 1000)
            now = datetime.now(UTC)
            await self._store.close_span(active.span_id, now, active.paused_ms)
            await self._store.save_duration(active.meeting_id, active.engine.clock.ms())
            if active.recorder is not None:
                files = active.recorder.close()
                user = (await self._settings.get()).values
                await self._store.add_audio_files(
                    active.meeting_id, files, user.audio_retention_days
                )
        finally:
            self._active = None
            self._keep_awake.release()

    async def _make_separator(
        self, meeting_id: str, mode: RecordingMode, user: UserSettings, request: StartRequest
    ) -> tuple[SpeakerSeparator | None, str | None]:
        """Voice separation for in-person meetings; a warning when it can't run."""
        if mode is not RecordingMode.IN_PERSON or not user.voice_separation:
            return None, None
        # A resumed meeting keeps its earlier labels; new voices number on from them.
        heard = await self._transcripts.speaker_labels(meeting_id, AudioSource.MIC.value)
        numbers = [int(n) for label in heard if (n := label.removeprefix("Speaker ")).isdigit()]
        return await self.make_separator(
            user, expected=request.expected_speakers, first_index=max(numbers, default=0)
        )

    async def make_separator(
        self, user: UserSettings, *, expected: int | None, first_index: int = 0
    ) -> tuple[SpeakerSeparator | None, str | None]:
        if not user.voice_separation:
            return None, None
        if self._env.speaker_embedder == "fake":
            embedder = ToneEmbedder()
        elif self._voices is not None and await asyncio.to_thread(self._voices.load_if_downloaded):
            embedder = self._voices.embedder()
        else:
            return None, NO_VOICE_MODEL
        return (
            SpeakerSeparator(
                embedder,
                threshold=self._env.speaker_threshold,
                max_speakers=expected,
                first_index=first_index,
            ),
            None,
        )

    async def settle_speakers(self, meeting_id: str, separator: SpeakerSeparator) -> None:
        """Re-cluster with the whole meeting heard, then drop the voiceprints (D11)."""
        try:
            labels = await asyncio.to_thread(separator.final_labels)
            changed = await self._transcripts.relabel(meeting_id, AudioSource.MIC.value, labels)
            logger.info(
                "Speakers settled",
                extra={
                    "meeting_id": meeting_id,
                    "speakers": len(set(labels.values())),
                    "relabelled": changed,
                },
            )
            if changed:
                self._hub.publish(meeting_id, {"type": "transcript.relabelled"})
        except Exception as exc:  # the live labels stay; nothing is lost
            logger.warning(
                "Settling speakers failed",
                extra={"meeting_id": meeting_id, "error": type(exc).__name__},
            )
        finally:
            separator.forget()

    async def _stop_notes(self, meeting_id: str, *, flush: bool) -> None:
        """Notes are best effort: their failure never blocks saving the meeting."""
        if self._notes is None:
            return
        try:
            await self._notes.stop(meeting_id, flush=flush)
        except Exception:
            logger.exception("Stopping notes failed", extra={"meeting_id": meeting_id})

    def _require_active(self, meeting_id: str) -> _Active:
        active = self._active
        if active is None or active.meeting_id != meeting_id:
            raise SessionError("This meeting is not recording")
        return active

    def _resolve_devices(
        self, mode: RecordingMode, request: StartRequest, user: UserSettings
    ) -> tuple[DeviceSelection, str | None]:
        """The devices to record from, and a notice when "This Mac" fell back."""
        if self._env.audio_backend == "synthetic":
            return DeviceSelection(mic="Synthetic mic", system="Synthetic system"), None
        tap = THIS_MAC if tap_enabled(self._env) else None
        mic = request.mic_device or user.mic_device_name
        system = request.system_device or user.system_device_name
        notice = None
        if system == THIS_MAC and tap is None:
            system = None  # the helper or macOS version is missing: try BlackHole
            notice = TAP_UNAVAILABLE
        if (mic is None and AudioSource.MIC in MODE_SOURCES[mode]) or (
            system is None and AudioSource.SYSTEM in MODE_SOURCES[mode]
        ):
            listing = list_devices(self._backend, user.system_device_hint, tap=tap)
            mic = mic or listing.default_mic
            system = system or listing.suggested_system
        selection = DeviceSelection(mic=mic, system=system)
        try:
            validate_selection(mode, selection)
        except CaptureError as exc:
            message = TAP_UNAVAILABLE if notice and not system else str(exc)
            raise SessionError(message) from exc
        return selection, notice

    async def _choose_app(
        self,
        mode: RecordingMode,
        selection: DeviceSelection,
        request: StartRequest,
        user: UserSettings,
    ) -> tuple[AudioApp | None, str | None]:
        """The only app to record (None = everything), and why last time's isn't used."""
        if AudioSource.SYSTEM not in MODE_SOURCES[mode] or selection.system != THIS_MAC:
            if request.system_app:
                raise SessionError(ONE_APP_NEEDS_TAP)
            return None, None
        if request.system_app == "":
            return None, None
        remembered = user.audio_app if request.system_app is None else None
        wanted = request.system_app or (remembered.bundle_id if remembered else None)
        if wanted is None:
            return None, None
        try:
            running = await asyncio.to_thread(list_audio_apps, self._env.tap_helper)
        except SourceUnavailableError as exc:
            if remembered is None:
                raise SessionError(str(exc)) from exc
            running = []
        for app in running:
            if app.bundle_id == wanted:
                return AudioApp(bundle_id=app.bundle_id, name=app.name), None
        if remembered is None:
            raise SessionError(APP_NOT_FOUND)
        return None, f"{remembered.name} isn't using audio, so everything on this Mac is recorded."

    def _default_source(self, kind: AudioSource, device_name: str) -> Source:
        if self._env.audio_backend == "synthetic":
            clips = self._env.synthetic_audio_dir
            if clips is not None and (clips / f"{kind.value}.wav").exists():
                return SyntheticSource.looping(kind, clips / f"{kind.value}.wav")
            offset = 0.0 if kind is AudioSource.SYSTEM else 1.6
            return SyntheticSource(
                kind, offset_seconds=offset, talk_limit_seconds=self._env.synthetic_talk_seconds
            )
        if kind is AudioSource.SYSTEM and device_name == THIS_MAC:
            return TapHelperSource(self._env.tap_helper)
        return DeviceSource(self._backend, kind, device_name)

    async def choose_terms(
        self, meeting_id: str, user: UserSettings, transcriber: Transcriber
    ) -> tuple[tuple[str, ...], str | None]:
        """Names and terms for a meeting (M25); a warning when some don't fit."""
        wanted = meeting_terms(await self._store.participant_names(meeting_id), user.terms)
        terms = await asyncio.to_thread(transcriber.fit_terms, wanted) if wanted else []
        left_out = len(wanted) - len(terms)
        logger.info(  # counts only: these are people's names
            "Names and terms chosen",
            extra={"meeting_id": meeting_id, "used": len(terms), "left_out": left_out},
        )
        if not left_out:
            return tuple(terms), None
        return tuple(terms), (
            f"{left_out} of {len(wanted)} names and terms didn't fit, so they may be "
            "misspelled. Participants come first, then the list in Settings > Transcription."
        )

    async def make_transcriber(self, user: UserSettings) -> Transcriber:
        if self._transcriber_factory is not None:
            return self._transcriber_factory(user)
        if user.stt_provider == "fake":
            return FakeTranscriber()
        if user.stt_provider == "cloud":
            raise SessionError("Cloud transcription is not available yet")
        self._whisper.use(user.whisper_model)
        if not await asyncio.to_thread(self._whisper.load_if_downloaded):
            raise SessionError(
                "The speech model is not downloaded yet. Download it before recording."
            )
        return WhisperTranscriber(self._whisper, beam_size=self._env.whisper_beam_size)

    async def _heartbeat(self, active: _Active) -> None:
        """Keep the saved duration fresh (a crash loses seconds at most); notice sleep."""
        while True:
            await asyncio.sleep(HEARTBEAT_SECONDS)
            try:
                self._check_sleep(active)
                await self._store.save_duration(active.meeting_id, active.engine.clock.ms())
            except Exception:
                logger.exception("Heartbeat failed")

    async def _watch_end(self, active: _Active) -> None:
        while True:
            await asyncio.sleep(END_CHECK_SECONDS)
            try:
                await self.check_end(active.meeting_id)
            except Exception:
                logger.exception("Checking for the meeting's end failed")

    def _stop_watching(self, active: _Active) -> None:
        """No more questions in this recording (stopped, or "don't ask")."""
        active.end_watch = None
        task, active.end_task = active.end_task, None
        if task is not None and task is not asyncio.current_task():
            task.cancel()

    def _launch_auto_stop(self, meeting_id: str) -> None:
        if self._auto_stops:
            return  # already stopping

        async def run() -> None:
            try:
                await self.stop(meeting_id, auto=True)
            except Exception as exc:  # e.g. the user stopped it at the same moment
                logger.info(
                    "Automatic stop skipped",
                    extra={"meeting_id": meeting_id, "error": type(exc).__name__},
                )

        task = asyncio.create_task(run())
        self._auto_stops.add(task)
        task.add_done_callback(self._auto_stops.discard)

    def _end_view(self, active: _Active, now: float | None = None) -> EndCheckView | None:
        check, watch = active.end_check, active.end_watch
        if check is None or watch is None:
            return None
        if now is None:
            now = active.engine.clock.seconds()
        return EndCheckView(
            reason=check.reason,
            seconds_left=round(max(0.0, check.deadline - now), 1),
            silent_seconds=round(max(0.0, now - watch.last_speech), 1),
        )

    def _publish_end_check(self, active: _Active, now: float | None = None) -> None:
        view = self._end_view(active, now)
        self._hub.publish(
            active.meeting_id,
            {
                "type": "session.end_check",
                "active": view is not None,
                "check": view.model_dump(mode="json") if view is not None else None,
            },
        )

    def _check_sleep(self, active: _Active) -> None:
        """Tell the user the Mac slept; the notice clears itself after a while."""
        source = next(iter(active.sources), None)
        if source is None:
            return
        now = time.monotonic()
        slept = active.sleep.check()
        if slept is not None:
            logger.info(
                "Mac slept during recording",
                extra={"meeting_id": active.meeting_id, "seconds": round(slept)},
            )
            if active.paused_since is None:
                minutes = max(1, round(slept / 60))
                active.slept_notice_at = now
                self._on_audio_event(
                    active.meeting_id,
                    WarningEvent(
                        source,
                        "slept",
                        f"Your Mac was asleep for about {minutes} min, so nothing was "
                        "recorded then. Recording has continued since it woke up.",
                    ),
                )
        elif (
            active.slept_notice_at is not None
            and now - active.slept_notice_at >= SLEEP_NOTICE_SECONDS
        ):
            active.slept_notice_at = None
            self._on_audio_event(active.meeting_id, WarningEvent(source, "slept", "", active=False))

    async def _publish_state(self, meeting_id: str) -> SessionSnapshot:
        snapshot = await self.snapshot(meeting_id)
        self._hub.publish(
            meeting_id, {"type": "session.state", "snapshot": snapshot.model_dump(mode="json")}
        )
        return snapshot

    # ------------------------------------------------- event-loop callbacks

    def _on_audio_event(
        self, meeting_id: str, event: LevelEvent | StatusEvent | WarningEvent
    ) -> None:
        active = self._active
        if active is None or active.meeting_id != meeting_id:
            return
        source = event.source
        live = active.sources.setdefault(source, _SourceLive())
        payload: dict[str, Any]
        if isinstance(event, LevelEvent):
            payload = {
                "type": "audio.level",
                "source": source.value,
                "level": round(event.level, 3),
                "peak": round(event.peak, 3),
            }
        elif isinstance(event, StatusEvent):
            live.state = event.state.value
            live.device_name = event.device_name or live.device_name
            payload = {
                "type": "source.status",
                "source": source.value,
                "state": event.state.value,
                "device_name": live.device_name,
                "message": event.message,
            }
        else:
            if event.active:
                live.warnings[event.code] = event.message
            else:
                live.warnings.pop(event.code, None)
            payload = {
                "type": "audio.warning",
                "source": source.value,
                "code": event.code,
                "message": event.message,
                "active": event.active,
            }
        self._hub.publish(meeting_id, payload)

    def _heard(self, active: _Active, event: TranscriptFinal) -> None:
        """Someone spoke: the meeting goes on (cancels an open question)."""
        if not event.text.strip():
            return
        active.last_speech_at = datetime.now(UTC)
        if active.end_watch is None:
            return
        active.end_watch.heard(event.text, event.end_ms / 1000)
        if active.end_check is not None:
            active.end_check = None
            logger.info("Speech answered the end question", extra={"meeting_id": active.meeting_id})
            self._publish_end_check(active)

    def _on_transcript_event(self, meeting_id: str, event: TranscriptEvent) -> None:
        active = self._active
        if isinstance(event, TranscriptionStatus) and active and active.meeting_id == meeting_id:
            active.transcription_state = event.state
            active.transcription_message = event.message
        # Persist-before-publish already happened in TranscriptionService.
        self._hub.publish(meeting_id, event.model_dump(mode="json"))
        if isinstance(event, TranscriptFinal) and active and active.meeting_id == meeting_id:
            self._heard(active, event)
        if isinstance(event, TranscriptFinal) and self._notes is not None:
            self._notes.on_final(meeting_id, event.text)
