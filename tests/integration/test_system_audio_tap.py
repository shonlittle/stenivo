"""Virtual meetings recording call audio through the tap helper (M10)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from stenivo.api.routes.devices import get_devices
from stenivo.audio import tap
from stenivo.audio.tap import THIS_MAC
from stenivo.config import Settings
from stenivo.domain.session import StartRequest
from stenivo.llm.fake import DemoLLMProvider
from stenivo.secrets import MemorySecretStore
from stenivo.services import Overrides, Services
from stenivo.session.controller import TAP_UNAVAILABLE
from stenivo.storage import models as m
from stenivo.transcription.fake import FakeTranscriber
from tests.audio_fakes import FakeBackend, standard_devices
from tests.integration.test_session_controller import new_meeting


@pytest.fixture
def make_services(
    settings: Settings, fake_tap_helper: Path, monkeypatch: pytest.MonkeyPatch
) -> Callable[..., Any]:
    monkeypatch.setenv("STENIVO_FAKE_TAP_SPEED", "4")
    monkeypatch.setattr(tap, "macos_supports_tap", lambda release=None: True)

    async def make(**env: Any) -> Services:
        return await Services.start(
            settings.model_copy(update={"tap_helper": fake_tap_helper, **env}),
            MemorySecretStore(),
            overrides=Overrides(
                transcriber_factory=lambda _user: FakeTranscriber(),
                llm_factory=lambda _user: DemoLLMProvider(),
                audio_backend=FakeBackend(devices=standard_devices(), default_index=0),
            ),
        )

    return make


@pytest.fixture
async def svc(make_services: Callable[..., Any]) -> AsyncIterator[Services]:
    services = await make_services()
    yield services
    await services.stop()


async def system_lines(svc: Services, meeting_id: str) -> int:
    async with svc.db.session() as session:
        rows = await session.scalars(
            select(m.TranscriptSegment.id).where(
                m.TranscriptSegment.meeting_id == meeting_id,
                m.TranscriptSegment.source == "system",
            )
        )
        return len(list(rows))


async def test_call_audio_comes_from_this_mac_by_default(svc: Services) -> None:
    meeting_id = await new_meeting(svc)
    snapshot = await svc.sessions.start(meeting_id, StartRequest())
    system = next(s for s in snapshot.sources if s.source == "system")
    assert system.device_name == THIS_MAC
    assert system.warnings == []

    for _ in range(100):
        if await system_lines(svc, meeting_id):
            break
        await asyncio.sleep(0.1)
    else:
        raise AssertionError("no transcript line from the tap")
    await svc.sessions.stop(meeting_id)
    await svc.sessions.wait_finalized(meeting_id)


async def test_this_mac_falls_back_to_blackhole_when_unavailable(
    svc: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tap, "macos_supports_tap", lambda release=None: False)
    meeting_id = await new_meeting(svc)
    snapshot = await svc.sessions.start(meeting_id, StartRequest(system_device=THIS_MAC))
    system = next(s for s in snapshot.sources if s.source == "system")
    assert system.device_name == "BlackHole 2ch"
    assert [(w.code, w.message) for w in system.warnings] == [("tap_unavailable", TAP_UNAVAILABLE)]
    await svc.sessions.stop(meeting_id)
    await svc.sessions.wait_finalized(meeting_id)


async def test_a_helper_that_fails_gives_a_clear_start_error(
    svc: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STENIVO_FAKE_TAP_MODE", "error")
    meeting_id = await new_meeting(svc)
    with pytest.raises(Exception, match="choose BlackHole under System audio"):
        await svc.sessions.start(meeting_id, StartRequest())
    assert svc.sessions.active_meeting_id is None


async def test_devices_route_offers_this_mac(svc: Services) -> None:
    listing = await get_devices(svc)
    assert listing.system_tap == THIS_MAC
    assert listing.suggested_system == THIS_MAC


async def test_tap_can_be_turned_off(make_services: Callable[..., Any]) -> None:
    svc = await make_services(system_audio_tap=False)
    try:
        meeting_id = await new_meeting(svc)
        snapshot = await svc.sessions.start(meeting_id, StartRequest())
        system = next(s for s in snapshot.sources if s.source == "system")
        assert system.device_name == "BlackHole 2ch"
        await svc.sessions.stop(meeting_id)
        await svc.sessions.wait_finalized(meeting_id)
    finally:
        await svc.stop()
