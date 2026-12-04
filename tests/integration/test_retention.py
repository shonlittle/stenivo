from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select

from stenivo.config import Settings
from stenivo.domain.enums import MeetingStatus
from stenivo.domain.meeting import MeetingCreate
from stenivo.services import Services
from stenivo.storage import models as m
from tests.helpers import set_status

NOW = datetime(2026, 12, 1, tzinfo=UTC)


async def meeting(services: Services, status: MeetingStatus, ended_days_ago: int) -> str:
    detail = await services.meetings.create(MeetingCreate(), default_template_id="general")
    await set_status(services.db, detail.id, status, ended_at=NOW - timedelta(days=ended_days_ago))
    return detail.id


async def remaining(services: Services) -> set[str]:
    async with services.db.session() as session:
        return set(await session.scalars(select(m.Meeting.id)))


async def test_keeps_meetings_forever_by_default(services: Services) -> None:
    old = await meeting(services, MeetingStatus.COMPLETED, 3000)
    result = await services.retention.run(NOW)
    assert result.meetings_deleted == 0
    assert old in await remaining(services)


async def test_purges_only_old_completed_meetings(services: Services) -> None:
    await services.settings.update({"meeting_retention_days": 30})
    old = await meeting(services, MeetingStatus.COMPLETED, 31)
    recent = await meeting(services, MeetingStatus.COMPLETED, 5)
    interrupted = await meeting(services, MeetingStatus.INTERRUPTED, 400)
    attention = await meeting(services, MeetingStatus.NEEDS_ATTENTION, 400)

    result = await services.retention.run(NOW)

    assert result.meetings_deleted == 1
    assert await remaining(services) == {recent, interrupted, attention}
    assert old not in await remaining(services)


async def add_audio(
    services: Services, settings: Settings, meeting_id: str, name: str, age_days: float
) -> Path:
    path = settings.data_dir / "audio" / f"{name}.flac"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    async with services.db.session() as session, session.begin():
        session.add(
            m.AudioFile(
                meeting_id=meeting_id,
                source="mic",
                path=f"audio/{name}.flac",
                codec="flac",
                created_at=NOW - timedelta(days=age_days),
            )
        )
    return path


async def audio_rows(services: Services) -> int:
    async with services.db.session() as session:
        return await session.scalar(select(func.count()).select_from(m.AudioFile)) or 0


async def test_purges_audio_older_than_the_current_setting(
    services: Services, settings: Settings
) -> None:
    done = await meeting(services, MeetingStatus.COMPLETED, 1)
    old = await add_audio(services, settings, done, "old", 8)
    new = await add_audio(services, settings, done, "new", 6)

    result = await services.retention.run(NOW)  # default: 7 days

    assert result.audio_files_deleted == 1
    assert not old.exists()
    assert new.exists()
    assert await audio_rows(services) == 1

    # Shortening retention applies to audio recorded before the change.
    await services.settings.update({"audio_retention_days": 2})
    assert (await services.retention.run(NOW)).audio_files_deleted == 1
    assert not new.exists()


async def test_keeps_audio_of_meetings_still_in_progress(
    services: Services, settings: Settings
) -> None:
    finalizing = await meeting(services, MeetingStatus.FINALIZING, 30)
    busy = await add_audio(services, settings, finalizing, "busy", 30)
    done = await meeting(services, MeetingStatus.COMPLETED, 30)
    kept = await add_audio(services, settings, done, "kept", 30)

    assert (await services.retention.run(NOW)).audio_files_deleted == 1
    assert busy.exists()
    assert not kept.exists()


async def test_preview_counts_without_deleting(services: Services, settings: Settings) -> None:
    done = await meeting(services, MeetingStatus.COMPLETED, 40)
    await meeting(services, MeetingStatus.COMPLETED, 5)
    path = await add_audio(services, settings, done, "a", 3)

    preview = await services.retention.preview(
        audio_retention_days=1, meeting_retention_days=30, now=NOW
    )
    assert (preview.audio_files, preview.meetings) == (1, 1)
    none = await services.retention.preview(
        audio_retention_days=None, meeting_retention_days=None, now=NOW
    )
    assert (none.audio_files, none.meetings) == (0, 0)
    assert path.exists()
    assert len(await remaining(services)) == 2


async def test_status_and_kick_wake_the_loop(services: Services) -> None:
    assert services.retention.status().last_run_at is None
    task = asyncio.create_task(services.retention.run_forever(timedelta(hours=1)))
    try:
        for _ in range(100):
            if services.retention.status().next_run_at is not None:
                break
            await asyncio.sleep(0.01)
        first = services.retention.status()
        assert first.last_run_at is not None
        services.retention.kick()
        for _ in range(100):
            if services.retention.status().last_run_at != first.last_run_at:
                break
            await asyncio.sleep(0.01)
        assert services.retention.status().last_run_at != first.last_run_at
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
