"""Virtual meetings recording call audio through the tap helper (M10)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from stenivo.api.routes.devices import get_audio_apps, get_devices
from stenivo.audio import tap
from stenivo.audio.tap import THIS_MAC
from stenivo.config import Settings
from stenivo.domain.session import SessionSnapshot, SourceView, SourceWarning, StartRequest
from stenivo.llm.fake import DemoLLMProvider
from stenivo.secrets import MemorySecretStore
from stenivo.services import Overrides, Services
from stenivo.session.controller import TAP_UNAVAILABLE, SessionError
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


# ------------------------------------------------------------ one app (M23)


def system_source(snapshot: SessionSnapshot) -> SourceView:
    return next(s for s in snapshot.sources if s.source == "system")


async def end(svc: Services, meeting_id: str) -> None:
    await svc.sessions.stop(meeting_id)
    await svc.sessions.wait_finalized(meeting_id)


async def test_records_one_app_warns_and_widens_without_stopping(
    svc: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STENIVO_FAKE_TAP_MODE", "app_silent")
    meeting_id = await new_meeting(svc)
    snapshot = await svc.sessions.start(meeting_id, StartRequest(system_app="us.zoom.xos"))
    assert system_source(snapshot).app == "Zoom"

    warnings: list[SourceWarning] = []
    for _ in range(50):
        warnings = system_source(await svc.sessions.snapshot(meeting_id)).warnings
        if warnings:
            break
        await asyncio.sleep(0.1)
    assert [w.code for w in warnings] == ["app_not_heard"]
    assert await system_lines(svc, meeting_id) == 0

    snapshot = await svc.sessions.record_everything(meeting_id)
    assert snapshot.status.value == "recording"
    assert system_source(snapshot).app is None
    assert system_source(snapshot).warnings == []
    for _ in range(100):
        if await system_lines(svc, meeting_id):
            break
        await asyncio.sleep(0.1)
    else:
        raise AssertionError("no transcript line after recording everything")
    await svc.sessions.record_everything(meeting_id)  # again: nothing to do
    # Widening one recording doesn't change what next time starts with.
    app = (await svc.settings.get()).values.audio_app
    assert app is not None
    assert app.name == "Zoom"
    await end(svc, meeting_id)


async def test_last_choice_is_used_only_while_that_app_uses_audio(
    svc: Services, monkeypatch: pytest.MonkeyPatch
) -> None:
    await svc.settings.update({"audio_app": {"bundle_id": "us.zoom.xos", "name": "Zoom"}})
    first = await new_meeting(svc)
    assert system_source(await svc.sessions.start(first, StartRequest())).app == "Zoom"
    await end(svc, first)

    monkeypatch.setenv("STENIVO_FAKE_TAP_APPS", "[]")
    second = await new_meeting(svc)
    source = system_source(await svc.sessions.start(second, StartRequest()))
    assert source.app is None
    assert [w.code for w in source.warnings] == ["app_not_running"]
    assert "Zoom isn't using audio" in source.warnings[0].message
    await end(svc, second)
    assert (await svc.settings.get()).values.audio_app is not None  # still remembered

    third = await new_meeting(svc)
    source = system_source(await svc.sessions.start(third, StartRequest(system_app="")))
    assert (source.app, source.warnings) == (None, [])
    await end(svc, third)
    assert (await svc.settings.get()).values.audio_app is None  # everything, by choice


async def test_choosing_an_app_that_is_not_there_does_not_start(svc: Services) -> None:
    meeting_id = await new_meeting(svc)
    with pytest.raises(SessionError, match="isn't using audio right now"):
        await svc.sessions.start(meeting_id, StartRequest(system_app="com.example.gone"))
    with pytest.raises(SessionError, match='Only "This Mac"'):
        await svc.sessions.start(
            meeting_id, StartRequest(system_device="BlackHole 2ch", system_app="us.zoom.xos")
        )
    assert svc.sessions.active_meeting_id is None
    with pytest.raises(ValidationError):
        StartRequest(system_app="--check")


async def test_audio_apps_route(svc: Services, monkeypatch: pytest.MonkeyPatch) -> None:
    view = await get_audio_apps(svc)
    assert [a.name for a in view.apps] == ["Zoom", "Music"]
    monkeypatch.setenv("STENIVO_FAKE_TAP_APPS", "{}")
    assert (await get_audio_apps(svc)).error
    monkeypatch.setattr(tap, "macos_supports_tap", lambda release=None: False)
    assert (await get_audio_apps(svc)).apps == []
