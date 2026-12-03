from __future__ import annotations

from datetime import UTC, datetime, timedelta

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


async def test_purges_expired_audio_files(services: Services, settings: Settings) -> None:
    meeting_id = await meeting(services, MeetingStatus.COMPLETED, 1)
    files = {}
    async with services.db.session() as session, session.begin():
        for name, expires in [
            ("old", NOW - timedelta(hours=1)),
            ("new", NOW + timedelta(days=1)),
            ("keep", None),
        ]:
            path = settings.data_dir / "audio" / f"{name}.flac"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x")
            files[name] = path
            session.add(
                m.AudioFile(
                    meeting_id=meeting_id,
                    source="mic",
                    path=f"audio/{name}.flac",
                    codec="flac",
                    expires_at=expires,
                )
            )

    result = await services.retention.run(NOW)

    assert result.audio_files_deleted == 1
    assert not files["old"].exists()
    assert files["new"].exists()
    assert files["keep"].exists()
    async with services.db.session() as session:
        assert await session.scalar(select(func.count()).select_from(m.AudioFile)) == 2
