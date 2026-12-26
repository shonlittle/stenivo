"""Turning a recording made elsewhere into a meeting (M24, D69-D72).

A file is uploaded to a private folder and checked before a meeting exists.
The import then runs in the background, one line at a time: transcribe, save,
note the position. That makes it safe to stop anywhere: after a restart the
file is cut into the same lines again, finished ones are only listened to for
their voices (voiceprints are never stored), and the rest is transcribed.

A live recording always comes first: the import waits while one is running.
Meeting status changes go through ``SessionController``. Logs carry ids,
sizes and times, never file names or text.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import shutil
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import BinaryIO

from stenivo.audio.files import (
    EXTENSIONS,
    AudioFileError,
    AudioFileInfo,
    UtteranceReader,
    inspect,
)
from stenivo.audio.types import Utterance, ms_to_samples
from stenivo.domain.enums import MeetingStatus, RecordingMode
from stenivo.domain.imports import (
    MAX_BYTES,
    ActiveImport,
    ImportRequest,
    ImportView,
    UploadedFile,
)
from stenivo.domain.meeting import MeetingCreate, MeetingDetail
from stenivo.session.controller import SessionController, SessionError
from stenivo.session.hub import EventHub
from stenivo.session.power import KeepAwake
from stenivo.storage.errors import ConflictError, NotFoundError
from stenivo.storage.imports import ImportJob, ImportStore, SavedLine
from stenivo.storage.meetings import MeetingRepository
from stenivo.storage.settings_store import SettingsStore
from stenivo.storage.transcripts import TranscriptRepository
from stenivo.transcription.base import TranscriptEvent, TranscriptionStatus
from stenivo.transcription.service import TranscriptionConfig, TranscriptionService
from stenivo.transcription.speakers import SpeakerSeparator

logger = logging.getLogger(__name__)

WRITE_BYTES = 4 * 1024**2
SPARE_BYTES = 500 * 1024**2  # left free on the disk after an upload
FAILED = "Importing stopped because of an unexpected problem. What was transcribed is saved."
FILE_GONE = "Stenivo's copy of the recording is gone. Cancel this import and add the file again."
UPLOAD_GONE = "That file is no longer here. Choose it again."
BUSY = "Another recording is being imported. Wait for it to finish, or cancel it."


class UploadError(Exception):
    """The file was refused; shown to the user."""


@dataclass(frozen=True)
class _Upload:
    id: str
    path: Path
    info: AudioFileInfo


@dataclass
class _Current:
    job: ImportJob
    view: ImportView
    task: asyncio.Task[None] | None = None


class ImportService:
    def __init__(
        self,
        *,
        store: ImportStore,
        sessions: SessionController,
        meetings: MeetingRepository,
        transcripts: TranscriptRepository,
        settings: SettingsStore,
        hub: EventHub,
        data_dir: Path,
        keep_awake: KeepAwake,
        poll_seconds: float = 0.5,
        max_bytes: int = MAX_BYTES,
    ) -> None:
        self._store = store
        self._sessions = sessions
        self._meetings = meetings
        self._transcripts = transcripts
        self._settings = settings
        self._hub = hub
        self._data_dir = data_dir
        self._uploads_dir = data_dir / "imports"
        self._keep_awake = keep_awake
        self._poll = poll_seconds
        self._max_bytes = max_bytes
        self._upload: _Upload | None = None
        self._current: _Current | None = None
        # Held while an import starts, ends or is cancelled, so these can't overlap.
        self._lock = asyncio.Lock()

    # -------------------------------------------------------------- upload

    async def receive(
        self, filename: str, chunks: AsyncIterator[bytes], size: int | None
    ) -> UploadedFile:
        """Save and check a file. Nothing is kept when it is refused."""
        extension = Path(filename).suffix.lower()
        if extension not in EXTENSIONS:
            raise UploadError(
                "Stenivo can't import this kind of file. Use m4a, mp3, wav, aiff, flac, ogg, "
                "opus, mp4 or mov."
            )
        if size is not None:
            self._check_size(size)
        upload_id = uuid.uuid4().hex
        path = self._uploads_dir / f"{upload_id}{extension}"
        try:
            await asyncio.to_thread(self._check_space, size or 0)
            received = await self._write(path, chunks)
            started = time.monotonic()
            info = await asyncio.to_thread(inspect, path)
        except AudioFileError as exc:
            path.unlink(missing_ok=True)
            raise UploadError(str(exc)) from exc
        except BaseException:  # also a browser that went away
            path.unlink(missing_ok=True)
            raise
        self._drop_upload()
        self._upload = _Upload(upload_id, path, info)
        logger.info(
            "File ready to import",
            extra={
                "bytes": received,
                "seconds": round(info.seconds),
                "check_ms": round((time.monotonic() - started) * 1000),
            },
        )
        return UploadedFile(
            upload_id=upload_id,
            title=_title(filename),
            recorded_at=info.recorded_at,
            duration_ms=round(info.seconds * 1000),
            notice=_incomplete(info) if info.incomplete else None,
        )

    def discard_upload(self, upload_id: str) -> None:
        if self._upload is not None and self._upload.id == upload_id:
            self._drop_upload()

    def _drop_upload(self) -> None:
        if self._upload is not None:
            self._upload.path.unlink(missing_ok=True)
            self._upload = None

    def _check_size(self, size: int) -> None:
        if size > self._max_bytes:
            raise UploadError(f"This file is larger than {self._max_bytes / 1024**3:.0f} GB.")

    def _check_space(self, size: int) -> None:
        self._uploads_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self._uploads_dir, 0o700)
        if shutil.disk_usage(self._uploads_dir).free < size + SPARE_BYTES:
            raise UploadError("There isn't enough free space on this Mac to import this file.")

    async def _write(self, path: Path, chunks: AsyncIterator[bytes]) -> int:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        received = 0
        with os.fdopen(fd, "wb") as out:
            buffer = bytearray()
            async for chunk in chunks:
                received += len(chunk)
                self._check_size(received)  # the stated size may be wrong or missing
                buffer += chunk
                if len(buffer) >= WRITE_BYTES:
                    await _flush(out, buffer)
            await _flush(out, buffer)
        return received

    # ------------------------------------------------------------ commands

    def active(self) -> ActiveImport | None:
        current = self._current
        if current is None:
            return None
        return ActiveImport(meeting_id=current.job.meeting_id, progress=current.view)

    async def create(self, request: ImportRequest) -> MeetingDetail:
        """Make the meeting and start transcribing it in the background."""
        async with self._lock:
            if self._current is not None:
                raise ConflictError(BUSY)
            upload = self._upload
            if upload is None or upload.id != request.upload_id:
                raise NotFoundError(UPLOAD_GONE)
            if request.recorded_at > datetime.now(UTC) + timedelta(minutes=5):
                raise UploadError("The recording date is in the future.")
            user = (await self._settings.get()).values
            await self._sessions.make_transcriber(user)  # refuse now if the model is missing
            detail = await self._meetings.create(
                MeetingCreate(
                    title=request.title,
                    meeting_type=request.meeting_type,
                    template_id=request.template_id,
                    participants=request.participants,
                ),
                default_template_id=user.default_template_id,
                imported=True,
            )
            meeting_id = detail.id
            job = ImportJob(
                meeting_id=meeting_id,
                path=f"audio/{meeting_id}/import{upload.path.suffix}",
                duration_ms=round(upload.info.seconds * 1000),
                position_ms=0,
                gain=upload.info.gain,
                silence_rms=upload.info.silence_rms,
                expected_speakers=request.expected_speakers,
            )
            try:
                size = upload.path.stat().st_size
                target = self._store.file(job.path)
                target.parent.mkdir(parents=True, exist_ok=True)
                os.chmod(target.parent, 0o700)
                await self._store.add(job, size)
                upload.path.rename(target)
                self._upload = None
                await self._sessions.begin_import(
                    meeting_id, request.recorded_at.astimezone(UTC), job.duration_ms
                )
            except BaseException:
                await self._meetings.delete(meeting_id)
                raise
            logger.info("Import started", extra={"meeting_id": meeting_id})
            self._launch(job)
            return await self._meetings.get(meeting_id)

    async def cancel(self, meeting_id: str) -> None:
        """Stop, and delete the meeting and Stenivo's copy of the file."""
        async with self._lock:
            current = self._require(meeting_id)
            await self._halt(current)
            self._current = None
            self._sessions.set_import(meeting_id, None)
            await self._sessions.discard_import(meeting_id)
            await self._meetings.delete(meeting_id)
            self._remove_folder(current.job)
            logger.info("Import cancelled", extra={"meeting_id": meeting_id})

    async def retry(self, meeting_id: str) -> None:
        async with self._lock:
            current = self._require(meeting_id)
            if current.view.state != "failed":
                return
            job = await self._store.get(meeting_id)
            if job is not None:
                self._launch(job)

    async def resume_pending(self) -> None:
        """At startup: continue an import the app was quit during, tidy up the rest."""
        await asyncio.to_thread(shutil.rmtree, self._uploads_dir, True)
        async with self._lock:
            for meeting_id in await self._store.unstarted():
                await self._meetings.delete(meeting_id)
            for job, status in await self._store.jobs():
                if status is not MeetingStatus.IMPORTING:
                    await self._forget(job)  # quit between the last line and tidying up
                elif self._current is None:
                    logger.info(
                        "Import continues",
                        extra={"meeting_id": job.meeting_id, "position_ms": job.position_ms},
                    )
                    self._launch(job)

    async def shutdown(self) -> None:
        """App exit: the import continues at the next start."""
        async with self._lock:
            if self._current is not None:
                await self._halt(self._current)
                self._current = None
        self._drop_upload()

    async def wait(self) -> None:
        """Until the running import ends or fails (tests)."""
        if self._current is not None and self._current.task is not None:
            await asyncio.wait([self._current.task])

    # -------------------------------------------------------------- worker

    def _require(self, meeting_id: str) -> _Current:
        if self._current is None or self._current.job.meeting_id != meeting_id:
            raise ConflictError("This recording isn't being imported any more.")
        return self._current

    def _launch(self, job: ImportJob) -> None:
        view = ImportView(state="running", position_ms=job.position_ms, duration_ms=job.duration_ms)
        current = _Current(job, view)
        self._current = current
        self._sessions.set_import(job.meeting_id, view)
        current.task = asyncio.create_task(self._run(current), name=f"import-{job.meeting_id}")

    async def _halt(self, current: _Current) -> None:
        if current.task is not None:
            current.task.cancel()
            await asyncio.gather(current.task, return_exceptions=True)

    async def _run(self, current: _Current) -> None:
        job = current.job
        self._keep_awake.hold()
        try:
            await self._transcribe(current)
        except (SessionError, AudioFileError) as exc:
            self._fail(current, str(exc))
        except Exception:
            logger.exception("Import failed", extra={"meeting_id": job.meeting_id})
            self._fail(current, FAILED)
        finally:
            self._keep_awake.release()

    def _fail(self, current: _Current, message: str) -> None:
        logger.warning("Import stopped", extra={"meeting_id": current.job.meeting_id})
        self._show(current, state="failed", message=message, seconds_left=None)

    async def _transcribe(self, current: _Current) -> None:
        job = current.job
        path = self._store.file(job.path)
        if not path.exists():
            raise SessionError(FILE_GONE)
        user = (await self._settings.get()).values
        transcriber = await self._sessions.make_transcriber(user)
        separator, notice = await self._sessions.make_separator(
            user, expected=job.expected_speakers
        )
        terms, terms_notice = await self._sessions.choose_terms(job.meeting_id, user, transcriber)
        notice = " ".join(filter(None, [notice, terms_notice])) or None
        await self._transcripts.mark_provider(
            job.meeting_id, name=transcriber.name, is_local=transcriber.is_local
        )

        async def publish(event: TranscriptEvent) -> None:
            if isinstance(event, TranscriptionStatus):
                self._show(current, message=event.message if event.state != "ok" else notice)
            self._hub.publish(job.meeting_id, event.model_dump(mode="json"))

        service = TranscriptionService(
            job.meeting_id,
            RecordingMode.IMPORTED,
            transcriber,
            self._transcripts,
            publish,
            TranscriptionConfig(terms=terms),
            speakers=separator,
        )
        saved = await self._store.rewind(job)
        reader = UtteranceReader(path, gain=job.gain, silence_rms=job.silence_rms)
        self._show(current, message=notice)
        worked, done_ms = 0.0, 0
        started = time.monotonic()
        try:
            while True:
                await self._wait_for_recording(current)
                began = time.monotonic()
                line = await asyncio.to_thread(reader.next)
                if line is None:
                    break
                if line.start_ms < job.position_ms:
                    if separator is not None:
                        await asyncio.to_thread(_hear_again, separator, line, saved)
                    continue
                await service.process(line)
                await self._store.advance(job.meeting_id, line.end_ms)
                worked += time.monotonic() - began
                done_ms = line.end_ms - job.position_ms
                left = (job.duration_ms - line.end_ms) * worked / max(1, done_ms)
                self._show(current, position_ms=line.end_ms, seconds_left=round(left))
            if separator is not None:
                await self._sessions.settle_speakers(job.meeting_id, separator)
        finally:
            await asyncio.to_thread(reader.close)
            if separator is not None:
                separator.forget()
        async with self._lock:  # from here on it can't be cancelled
            await self._sessions.finish_import(job.meeting_id)
            self._current = None
            try:
                await self._forget(job)
            except Exception:  # the transcript is safe; the next start tidies up
                logger.exception(
                    "Tidying up an import failed", extra={"meeting_id": job.meeting_id}
                )
        logger.info(
            "Import transcribed",
            extra={
                "meeting_id": job.meeting_id,
                "audio_seconds": round(job.duration_ms / 1000),
                "work_seconds": round(worked, 1),
                "elapsed_seconds": round(time.monotonic() - started, 1),
            },
        )

    async def _wait_for_recording(self, current: _Current) -> None:
        if not self._recording():
            return
        self._show(current, state="waiting", seconds_left=None)
        while self._recording():  # noqa: ASYNC110 - checked between lines; no event to miss
            await asyncio.sleep(self._poll)
        self._show(current, state="running")

    def _recording(self) -> bool:
        return self._sessions.active_meeting_id is not None

    def _show(self, current: _Current, **changes: object) -> None:
        current.view = current.view.model_copy(update=changes)
        self._sessions.set_import(current.job.meeting_id, current.view)

    async def _forget(self, job: ImportJob) -> None:
        user = (await self._settings.get()).values
        await self._store.finish(
            job, keep_audio=user.keep_raw_audio, retention_days=user.audio_retention_days
        )
        if not user.keep_raw_audio:
            self._remove_folder(job)

    def _remove_folder(self, job: ImportJob) -> None:
        with contextlib.suppress(OSError):  # not empty, or already gone
            self._store.file(job.path).parent.rmdir()


async def _flush(out: BinaryIO, buffer: bytearray) -> None:
    if buffer:
        await asyncio.to_thread(out.write, bytes(buffer))
        buffer.clear()


def _hear_again(separator: SpeakerSeparator, line: Utterance, saved: list[SavedLine]) -> None:
    """Give the separator back the voices of this line's saved parts."""
    for part in saved:
        if line.start_ms <= part.start_ms < line.end_ms:
            first = ms_to_samples(part.start_ms - line.start_ms)
            last = ms_to_samples(part.end_ms - line.start_ms)
            if last > first:
                separator.restore(line.samples[first:last], part.id)


def _title(filename: str) -> str:
    return " ".join(Path(filename).stem.replace("_", " ").split())[:200] or "Imported recording"


def _incomplete(info: AudioFileInfo) -> str:
    read, stated = info.seconds / 60, (info.stated_seconds or 0) / 60
    return (
        f"Only {read:.0f} of {stated:.0f} minutes could be read. "
        "The file may be damaged or cut off."
    )
