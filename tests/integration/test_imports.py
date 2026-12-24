"""Importing a recording end to end, with synthetic files and fakes (M24)."""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest
from sqlalchemy import func, select

from stenivo.audio.sources import ArraySource
from stenivo.audio.types import Samples
from stenivo.config import Settings
from stenivo.domain.enums import MeetingStatus, RecordingMode
from stenivo.domain.imports import ImportRequest, UploadedFile
from stenivo.domain.meeting import MeetingCreate
from stenivo.domain.session import StartRequest
from stenivo.llm.fake import DemoLLMProvider
from stenivo.secrets import MemorySecretStore
from stenivo.services import Overrides, Services
from stenivo.session.controller import SessionError
from stenivo.session.importer import UploadError
from stenivo.storage import models as m
from stenivo.storage.errors import ConflictError, NotFoundError
from stenivo.transcription.base import TranscriptionResult
from stenivo.transcription.fake import FakeTranscriber
from tests.audio_fakes import FakeBackend, silence, standard_devices
from tests.integration.test_voice_separation import voice
from tests.unit.test_audio_files import wav

RECORDED = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)
Auth = dict[str, str]
Make = Callable[..., Awaitable[Services]]


def conversation(turns: int = 6) -> Samples:
    """Two "people" (pitches) taking turns, with pauses that end lines."""
    parts = [silence(0.3)]
    for i in range(turns):
        parts += [voice(200 if i % 2 == 0 else 600, 2.0), silence(1.5)]
    return np.concatenate(parts)


class GatedTranscriber(FakeTranscriber):
    """Stops before line ``hold_at`` until released, so a test can act mid-import."""

    def __init__(self, hold_at: int | None = None) -> None:
        super().__init__()
        self.hold_at = hold_at
        self.holding = threading.Event()
        self.release = threading.Event()

    def transcribe(self, samples: Samples, **options: Any) -> TranscriptionResult:
        if self.hold_at is not None and len(self.calls) == self.hold_at:
            self.holding.set()
            self.release.wait(10)
        return super().transcribe(samples, **options)


@pytest.fixture
async def make(settings: Settings) -> AsyncIterator[Make]:
    started: list[Services] = []

    async def build(transcriber: FakeTranscriber | None = None) -> Services:
        services = await Services.start(
            settings.model_copy(update={"speaker_embedder": "fake"}),
            MemorySecretStore(),
            overrides=Overrides(
                source_factory=lambda kind, device_name: ArraySource(
                    kind, silence(30), name=device_name
                ),
                transcriber_factory=lambda _user: transcriber or FakeTranscriber(),
                llm_factory=lambda _user: DemoLLMProvider(),
                audio_backend=FakeBackend(devices=standard_devices(), default_index=0),
            ),
        )
        started.append(services)
        return services

    yield build
    for services in started:
        await services.stop()


async def chunks(data: bytes) -> AsyncIterator[bytes]:
    for i in range(0, len(data), 60_000):
        yield data[i : i + 60_000]


async def send(svc: Services, path: Path, name: str = "Budget_call 1.wav") -> UploadedFile:
    data = await asyncio.to_thread(path.read_bytes)
    return await svc.imports.receive(name, chunks(data), len(data))


async def begin(svc: Services, path: Path, **fields: Any) -> str:
    upload = await send(svc, path)
    request = ImportRequest.model_validate(
        {
            "upload_id": upload.upload_id,
            "title": upload.title,
            "recorded_at": RECORDED,
            **fields,
        }
    )
    return (await svc.imports.create(request)).id


async def rows(svc: Services, meeting_id: str) -> list[tuple[int, int, str]]:
    async with svc.db.session() as session:
        found = await session.execute(
            select(
                m.TranscriptSegment.start_ms,
                m.TranscriptSegment.end_ms,
                m.TranscriptSegment.speaker_label,
            )
            .where(m.TranscriptSegment.meeting_id == meeting_id)
            .order_by(m.TranscriptSegment.start_ms)
        )
        return [(a, b, c) for a, b, c in found]


async def count(svc: Services, table: type[Any]) -> int:
    async with svc.db.session() as session:
        return await session.scalar(select(func.count()).select_from(table)) or 0


def files(settings: Settings) -> list[str]:
    return sorted(
        str(p.relative_to(settings.data_dir))
        for folder in ("imports", "audio")
        for p in (settings.data_dir / folder).rglob("*")
        if p.is_file()
    )


async def until_held(transcriber: GatedTranscriber) -> None:
    assert await asyncio.to_thread(transcriber.holding.wait, 10)


async def test_a_file_becomes_a_finished_meeting(
    make: Make, tmp_path: Path, settings: Settings
) -> None:
    svc = await make()
    path = wav(tmp_path / "a.wav", conversation())
    original = path.read_bytes()
    upload = await send(svc, path)
    assert upload.title == "Budget call 1"
    assert upload.duration_ms == pytest.approx(21_300, abs=50)
    assert upload.notice is None
    [stored] = files(settings)
    assert (settings.data_dir / stored).stat().st_mode & 0o777 == 0o600

    meeting_id = (
        await svc.imports.create(
            ImportRequest(upload_id=upload.upload_id, title="Budget", recorded_at=RECORDED)
        )
    ).id
    await svc.imports.wait()
    snapshot = await svc.sessions.wait_finalized(meeting_id)
    assert snapshot.status is MeetingStatus.COMPLETED
    assert snapshot.importing is None

    meeting = await svc.meetings.get(meeting_id)
    assert meeting.mode is RecordingMode.IMPORTED
    assert meeting.started_at == RECORDED
    assert meeting.ended_at == RECORDED + timedelta(milliseconds=meeting.duration_ms)
    assert meeting.counts.notes > 0
    lines = await rows(svc, meeting_id)
    assert [label for *_, label in lines] == ["Speaker 1", "Speaker 2"] * 3
    async with svc.db.session() as session:
        purposes = list(await session.scalars(select(m.LlmCall.purpose)))
    assert purposes == ["notes.final"]  # no running notes: the transcript is sent once
    # D72: Stenivo's copy goes, the user's file is untouched.
    assert files(settings) == []
    assert await count(svc, m.AudioFile) == 0
    assert await count(svc, m.Import) == 0
    assert path.read_bytes() == original


async def test_keep_audio_keeps_the_copy_until_the_meeting_is_deleted(
    make: Make, tmp_path: Path, settings: Settings
) -> None:
    svc = await make()
    await svc.settings.update({"keep_raw_audio": True, "audio_retention_days": 30})
    meeting_id = await begin(svc, wav(tmp_path / "a.wav", conversation(2)))
    await svc.imports.wait()
    await svc.sessions.wait_finalized(meeting_id)
    assert files(settings) == [f"audio/{meeting_id}/import.wav"]
    assert (await svc.retention.run()).audio_files_deleted == 0
    later = datetime.now(UTC) + timedelta(days=31)
    assert (await svc.retention.run(later)).audio_files_deleted == 1
    assert files(settings) == []


async def test_an_old_recording_is_kept_from_the_day_it_was_imported(
    make: Make, tmp_path: Path
) -> None:
    svc = await make()
    await svc.settings.update({"meeting_retention_days": 30})
    old = datetime.now(UTC) - timedelta(days=400)
    meeting_id = await begin(svc, wav(tmp_path / "a.wav", conversation(1)), recorded_at=old)
    await svc.imports.wait()
    await svc.sessions.wait_finalized(meeting_id)
    assert (await svc.retention.run()).meetings_deleted == 0
    later = datetime.now(UTC) + timedelta(days=31)
    assert (await svc.retention.run(later)).meetings_deleted == 1


@pytest.mark.parametrize("hold_at", [1, 3, 5])
async def test_quitting_and_reopening_loses_and_repeats_nothing(
    make: Make, tmp_path: Path, hold_at: int
) -> None:
    path = wav(tmp_path / "a.wav", conversation())
    whole = await make()
    reference = await begin(whole, path)
    await whole.imports.wait()
    expected = await rows(whole, reference)

    first = GatedTranscriber(hold_at)
    svc = await make(first)
    meeting_id = await begin(svc, path)
    await until_held(first)
    first.release.set()
    await svc.stop()
    again = await make()
    active = again.imports.active()
    assert active is not None
    assert active.meeting_id == meeting_id
    assert active.progress.position_ms > 0
    await again.imports.wait()
    snapshot = await again.sessions.wait_finalized(meeting_id)
    assert snapshot.status is MeetingStatus.COMPLETED
    assert await rows(again, meeting_id) == expected  # same lines, same speakers


async def test_a_half_saved_line_is_done_again(make: Make, tmp_path: Path) -> None:
    """A crash can come after a line's first part is saved but before its position."""
    gate = GatedTranscriber(2)
    svc = await make(gate)
    meeting_id = await begin(svc, wav(tmp_path / "a.wav", conversation(3)))
    await until_held(gate)
    done = await rows(svc, meeting_id)
    await svc.transcripts.add_segment(
        meeting_id,
        source="mic",
        speaker_label="Speaker 1",
        start_ms=done[-1][1] + 1500,
        end_ms=done[-1][1] + 1900,
        text="half",
        provider="fake",
    )
    gate.release.set()
    await svc.stop()
    again = await make()
    await again.imports.wait()
    assert len(await rows(again, meeting_id)) == 3


async def test_a_recording_comes_first(make: Make, tmp_path: Path) -> None:
    gate = GatedTranscriber(1)
    svc = await make(gate)
    imported = await begin(svc, wav(tmp_path / "a.wav", conversation()))
    await until_held(gate)
    live = await svc.meetings.create(
        MeetingCreate(mode=RecordingMode.IN_PERSON), default_template_id="general"
    )
    await svc.sessions.start(live.id, StartRequest())
    gate.release.set()
    for _ in range(200):
        active = svc.imports.active()
        assert active is not None
        if active.progress.state == "waiting":
            break
        await asyncio.sleep(0.02)
    else:
        raise AssertionError("the import didn't wait")
    before = len(await rows(svc, imported))
    await asyncio.sleep(0.3)
    assert len(await rows(svc, imported)) == before
    await svc.sessions.stop(live.id)
    await svc.imports.wait()
    snapshot = await svc.sessions.wait_finalized(imported)
    assert snapshot.status is MeetingStatus.COMPLETED
    assert len(await rows(svc, imported)) == 6


async def test_cancel_leaves_nothing(make: Make, tmp_path: Path, settings: Settings) -> None:
    gate = GatedTranscriber(2)
    svc = await make(gate)
    meeting_id = await begin(svc, wav(tmp_path / "a.wav", conversation()))
    await until_held(gate)
    with pytest.raises(ConflictError, match="Cancel it instead"):
        await svc.meetings.delete(meeting_id)
    gate.release.set()
    await svc.imports.cancel(meeting_id)
    assert svc.imports.active() is None
    assert files(settings) == []
    for table in (m.Meeting, m.TranscriptSegment, m.Import, m.AudioFile):
        assert await count(svc, table) == 0
    with pytest.raises(ConflictError):
        await svc.imports.cancel(meeting_id)


async def test_one_import_at_a_time(make: Make, tmp_path: Path) -> None:
    gate = GatedTranscriber(1)
    svc = await make(gate)
    path = wav(tmp_path / "a.wav", conversation(3))
    await begin(svc, path)
    await until_held(gate)
    with pytest.raises(ConflictError, match="Another recording is being imported"):
        await begin(svc, path)
    gate.release.set()


async def test_a_failure_can_be_retried(
    make: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = await make()
    path = wav(tmp_path / "a.wav", conversation(3))
    original = svc.transcripts.add_segment
    calls = 0

    async def flaky(*args: Any, **kwargs: Any) -> int:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("disk trouble")
        return await original(*args, **kwargs)

    monkeypatch.setattr(svc.transcripts, "add_segment", flaky)
    meeting_id = await begin(svc, path)
    await svc.imports.wait()
    active = svc.imports.active()
    assert active is not None
    assert active.progress.state == "failed"
    assert "disk trouble" not in (active.progress.message or "")
    assert (await svc.sessions.snapshot(meeting_id)).importing == active.progress
    await svc.imports.retry(meeting_id)
    await svc.imports.wait()
    assert len(await rows(svc, meeting_id)) == 3


async def test_a_missing_copy_says_so(make: Make, tmp_path: Path, settings: Settings) -> None:
    gate = GatedTranscriber(1)
    svc = await make(gate)
    meeting_id = await begin(svc, wav(tmp_path / "a.wav", conversation(3)))
    await until_held(gate)
    gate.release.set()
    await svc.stop()
    (settings.data_dir / "audio" / meeting_id / "import.wav").unlink()
    again = await make()
    await again.imports.wait()
    active = again.imports.active()
    assert active is not None
    assert "copy of the recording is gone" in (active.progress.message or "")
    await again.imports.cancel(meeting_id)


async def test_refused_files_leave_nothing(make: Make, tmp_path: Path, settings: Settings) -> None:
    svc = await make()
    good = wav(tmp_path / "a.wav", conversation(1))
    text = tmp_path / "t.wav"
    text.write_bytes(b"not audio" * 100)
    with pytest.raises(UploadError, match="no sound"):
        await send(svc, text)
    with pytest.raises(UploadError, match="this kind of file"):
        await send(svc, good, name="../../evil.sh")
    with pytest.raises(UploadError, match="No speech"):
        await send(svc, wav(tmp_path / "s.wav", silence(3)))
    svc.imports._max_bytes = 1000  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(UploadError, match="larger than"):
        await svc.imports.receive("a.wav", chunks(b"x" * 2000), 10)  # the stated size is a lie
    assert files(settings) == []

    async def broken() -> AsyncIterator[bytes]:
        yield b"x" * 100
        raise ConnectionError

    with pytest.raises(ConnectionError):
        await svc.imports.receive("a.wav", broken(), None)
    assert files(settings) == []
    assert await count(svc, m.Meeting) == 0


async def test_uploads_are_replaced_discarded_and_swept(
    make: Make, tmp_path: Path, settings: Settings
) -> None:
    svc = await make()
    path = wav(tmp_path / "a.wav", conversation(1))
    first = await send(svc, path)
    second = await send(svc, path, name="..wav.wav")
    assert len(files(settings)) == 1
    with pytest.raises(NotFoundError):
        await svc.imports.create(
            ImportRequest(upload_id=first.upload_id, title="x", recorded_at=RECORDED)
        )
    svc.imports.discard_upload(second.upload_id)
    assert files(settings) == []
    (settings.data_dir / "imports").mkdir(exist_ok=True)
    (settings.data_dir / "imports" / "left.wav").write_bytes(b"x")
    await make()
    assert files(settings) == []


async def test_a_future_date_is_refused(make: Make, tmp_path: Path) -> None:
    svc = await make()
    tomorrow = datetime.now(UTC) + timedelta(days=1)
    with pytest.raises(UploadError, match="in the future"):
        await begin(svc, wav(tmp_path / "a.wav", conversation(1)), recorded_at=tomorrow)


async def test_imported_meetings_are_never_recorded(make: Make, tmp_path: Path) -> None:
    svc = await make()
    meeting_id = await begin(svc, wav(tmp_path / "a.wav", conversation(1)))
    await svc.imports.wait()
    await svc.sessions.wait_finalized(meeting_id)
    async with svc.db.session() as session, session.begin():
        meeting = await session.get(m.Meeting, meeting_id)
        assert meeting is not None
        meeting.status = MeetingStatus.INTERRUPTED  # quit while the summary was written
    assert (await svc.sessions.snapshot(meeting_id)).allowed_actions == ["finish"]
    with pytest.raises(SessionError):
        await svc.sessions.start(meeting_id, StartRequest())


# ------------------------------------------------------------------- API


async def test_api(client: httpx.AsyncClient, auth: Auth, tmp_path: Path) -> None:
    data = wav(tmp_path / "a.wav", conversation(2)).read_bytes()
    assert (await client.post("/api/imports/file", content=data)).status_code == 401
    assert (await client.get("/api/imports", headers=auth)).json() is None
    await client.patch("/api/settings", json={"stt_provider": "fake"}, headers=auth)

    named = {**auth, "X-File-Name": "B%C3%BCro%20call.wav"}
    sent = await client.post("/api/imports/file", content=data, headers=named)
    assert sent.status_code == 201, sent.text
    assert sent.json()["title"] == "Büro call"
    wrong = await client.post(
        "/api/imports/file", content=b"x", headers={**auth, "X-File-Name": "a.txt"}
    )
    assert wrong.status_code == 422
    assert "this kind of file" in wrong.json()["detail"]

    body = {
        "upload_id": sent.json()["upload_id"],
        "title": "Büro",
        "recorded_at": RECORDED.isoformat(),
        "participants": [{"display_name": "Dana"}],
        "expected_speakers": 2,
    }
    naive = await client.post(
        "/api/imports", json={**body, "recorded_at": "2026-12-01T09:30:00"}, headers=auth
    )
    assert naive.status_code == 422
    made = await client.post("/api/imports", json=body, headers=auth)
    assert made.status_code == 201, made.text
    meeting_id = made.json()["id"]
    assert made.json()["mode"] == "imported"
    again = await client.delete(f"/api/imports/file/{body['upload_id']}", headers=auth)
    assert again.status_code == 204  # already used: nothing to do
    for _ in range(200):
        session = (await client.get(f"/api/meetings/{meeting_id}/session", headers=auth)).json()
        if session["status"] not in ("importing", "finalizing"):
            break
        await asyncio.sleep(0.02)
    page = await client.get(f"/api/meetings/{meeting_id}/transcript", headers=auth)
    assert len(page.json()["items"]) == 2
    gone = await client.delete(f"/api/meetings/{meeting_id}/import", headers=auth)
    assert gone.status_code == 409


async def test_notes_wait_for_the_whole_import(
    client: httpx.AsyncClient, auth: Auth, settings: Settings
) -> None:
    meeting = (await client.post("/api/meetings", json={}, headers=auth)).json()
    path = settings.data_dir / "stenivo.db"
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE meetings SET status = 'importing'")
    refused = await client.post(f"/api/meetings/{meeting['id']}/notes/refresh", headers=auth)
    assert refused.status_code == 409


async def test_only_files_make_imported_meetings(client: httpx.AsyncClient, auth: Auth) -> None:
    refused = await client.post("/api/meetings", json={"mode": "imported"}, headers=auth)
    assert refused.status_code == 422
    meeting = (await client.post("/api/meetings", json={}, headers=auth)).json()
    patched = await client.patch(
        f"/api/meetings/{meeting['id']}", json={"mode": "imported"}, headers=auth
    )
    assert patched.status_code == 422
