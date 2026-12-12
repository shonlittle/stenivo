"""Follow-up drafts end to end (M15): write, edit, replace, discard, errors, API."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import update

from stenivo.app import create_app
from stenivo.chat.service import ChatError
from stenivo.config import Settings
from stenivo.domain.enums import MeetingStatus, NoteKind
from stenivo.domain.followup import FollowupRequest, FollowupUpdate
from stenivo.domain.meeting import MeetingCreate, ParticipantIn
from stenivo.domain.notes import NoteCreate
from stenivo.llm.base import UnavailableError
from stenivo.llm.fake import DemoLLMProvider, ScriptedLLMProvider
from stenivo.notes.schemas import FollowupDraft
from stenivo.secrets import MemorySecretStore
from stenivo.services import Overrides, Services
from stenivo.storage import models as m
from stenivo.storage.errors import ConflictError

Auth = dict[str, str]


@pytest.fixture
def llm() -> ScriptedLLMProvider:
    return ScriptedLLMProvider()


@pytest.fixture
async def svc(settings: Settings, llm: ScriptedLLMProvider) -> AsyncIterator[Services]:
    services = await Services.start(
        settings, MemorySecretStore(), overrides=Overrides(llm_factory=lambda _u: llm)
    )
    yield services
    await services.stop()


async def finished_meeting(svc: Services, *, notes: bool = True) -> str:
    detail = await svc.meetings.create(
        MeetingCreate(
            title="Client call",
            participants=[
                ParticipantIn(display_name="Dana Reyes", email="dana@example.com"),
                ParticipantIn(display_name="Sam"),
            ],
        ),
        default_template_id="general",
    )
    await svc.session_store.transition(detail.id, "start")
    await svc.session_store.mark_started(detail.id, datetime(2026, 12, 9, 12, tzinfo=UTC))
    if notes:
        await svc.notes_repo.create_user_item(
            detail.id,
            NoteCreate(kind=NoteKind.ACTION_ITEM, text="Send the proposal", owner="Dana"),
        )
    await set_status(svc, detail.id, MeetingStatus.COMPLETED)
    return detail.id


async def set_status(svc: Services, meeting_id: str, status: MeetingStatus) -> None:
    """Test seeding only: the app changes status through SessionController."""
    async with svc.db.session() as session, session.begin():
        await session.execute(
            update(m.Meeting).where(m.Meeting.id == meeting_id).values(status=status.value)
        )


def answer(body: str = "Hi all,\n- Dana sends the proposal", people: list[str] | None = None):
    return FollowupDraft(subject="Follow-up: Client call", body=body, people=people or ["Dana"])


async def test_writes_a_draft_from_the_notes(svc: Services, llm: ScriptedLLMProvider) -> None:
    mid = await finished_meeting(svc)
    llm.push(answer())
    view = await svc.followup.generate(mid, FollowupRequest(instruction="more formal"))
    assert view.subject == "Follow-up: Client call"
    assert view.instruction == "more formal"
    assert not view.edited
    assert view.unknown_names == []

    request = llm.requests[0]
    assert "Send the proposal" in request.user
    assert "<instruction>\nmore formal\n</instruction>" in request.user
    assert "[seg:" not in request.user  # no transcript (D34)

    state = await svc.followup.state(mid)
    assert state.ready
    assert state.draft == view
    assert state.recipients == ["dana@example.com"]
    calls = await svc.notes_repo.items(mid)  # notes untouched
    assert len(calls) == 1


async def test_flags_names_nobody_said(svc: Services, llm: ScriptedLLMProvider) -> None:
    mid = await finished_meeting(svc)
    llm.push(answer("Hi all,\n- Eve will send the proposal", ["Eve"]))
    view = await svc.followup.generate(mid, FollowupRequest())
    assert view.unknown_names == ["Eve"]


async def test_edit_then_regenerate_needs_replace(svc: Services, llm: ScriptedLLMProvider) -> None:
    mid = await finished_meeting(svc)
    llm.push(answer(), answer("Hi all, second version"))
    await svc.followup.generate(mid, FollowupRequest())
    edited = await svc.followup.edit(mid, FollowupUpdate(subject="Thanks", body="My own words"))
    assert edited.edited
    assert (await svc.followup.state(mid)).draft == edited

    with pytest.raises(ChatError) as refused:
        await svc.followup.generate(mid, FollowupRequest())
    assert refused.value.code == "edited"
    assert len(llm.requests) == 1  # no call was made

    replaced = await svc.followup.generate(mid, FollowupRequest(replace=True))
    assert replaced.body == "Hi all, second version"
    assert not replaced.edited


async def test_discard(svc: Services, llm: ScriptedLLMProvider) -> None:
    mid = await finished_meeting(svc)
    llm.push(answer())
    await svc.followup.generate(mid, FollowupRequest())
    await svc.followup.discard(mid)
    assert (await svc.followup.state(mid)).draft is None
    await svc.followup.discard(mid)  # nothing to discard is fine


async def test_not_ready_before_the_meeting_finishes(svc: Services) -> None:
    mid = await finished_meeting(svc)
    await set_status(svc, mid, MeetingStatus.RECORDING)
    state = await svc.followup.state(mid)
    assert not state.ready
    assert state.reason
    assert "finished" in state.reason
    with pytest.raises(ChatError) as refused:
        await svc.followup.generate(mid, FollowupRequest())
    assert (refused.value.status_code, refused.value.code) == (409, "not_ready")


async def test_not_ready_without_notes(svc: Services) -> None:
    mid = await finished_meeting(svc, notes=False)
    state = await svc.followup.state(mid)
    assert not state.ready
    assert state.reason
    assert "no notes" in state.reason


async def test_provider_error_saves_nothing(svc: Services, llm: ScriptedLLMProvider) -> None:
    mid = await finished_meeting(svc)
    llm.push(UnavailableError("down"))
    with pytest.raises(ChatError) as failed:
        await svc.followup.generate(mid, FollowupRequest())
    assert failed.value.status_code == 503
    assert (await svc.followup.state(mid)).draft is None


async def test_one_draft_at_a_time(svc: Services, llm: ScriptedLLMProvider) -> None:
    mid = await finished_meeting(svc)
    llm.latency_s = 0.2
    llm.push(answer())
    first = asyncio.create_task(svc.followup.generate(mid, FollowupRequest()))
    await asyncio.sleep(0.05)
    assert (await svc.followup.state(mid)).busy
    with pytest.raises(ConflictError):
        await svc.followup.generate(mid, FollowupRequest())
    with pytest.raises(ConflictError):
        await svc.followup.discard(mid)
    await first


async def test_deleted_with_the_meeting(svc: Services, llm: ScriptedLLMProvider) -> None:
    mid = await finished_meeting(svc)
    llm.push(answer())
    await svc.followup.generate(mid, FollowupRequest())
    await svc.meetings.delete(mid)
    async with svc.db.session() as session:
        assert await session.get(m.FollowupDraft, mid) is None


async def test_demo_provider_writes_from_the_notes(settings: Settings) -> None:
    services = await Services.start(
        settings, MemorySecretStore(), overrides=Overrides(llm_factory=lambda _u: DemoLLMProvider())
    )
    try:
        mid = await finished_meeting(services)
        view = await services.followup.generate(mid, FollowupRequest())
        assert view.subject == "Follow-up: Client call"
        assert "- Send the proposal (Dana)" in view.body
        assert view.unknown_names == []
    finally:
        await services.stop()


# -------------------------------------------------------------------- API


@pytest.fixture
async def demo_client(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    """The app with the demo provider (no key needed); same database as ``services``."""
    app = create_app(
        settings,
        overrides=Overrides(
            secret_store=MemorySecretStore(), llm_factory=lambda _u: DemoLLMProvider()
        ),
    )
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as http,
    ):
        yield http


async def test_api(demo_client: httpx.AsyncClient, auth: Auth, services: Services) -> None:
    client = demo_client
    mid = await finished_meeting(services)
    url = f"/api/meetings/{mid}/followup"
    state = (await client.get(url, headers=auth)).json()
    assert state["ready"] is True
    assert state["draft"] is None

    written = await client.post(url, json={"instruction": "short"}, headers=auth)
    assert written.status_code == 200
    assert written.json()["subject"] == "Follow-up: Client call"

    saved = await client.put(url, json={"subject": "Thanks", "body": "Edited"}, headers=auth)
    assert saved.json()["edited"] is True
    refused = await client.post(url, json={}, headers=auth)
    assert refused.status_code == 409
    assert refused.json()["code"] == "edited"
    assert (await client.post(url, json={"replace": True}, headers=auth)).status_code == 200

    assert (await client.delete(url, headers=auth)).status_code == 204
    assert (await client.get(url, headers=auth)).json()["draft"] is None


async def test_api_validation(client: httpx.AsyncClient, auth: Auth, services: Services) -> None:
    mid = await finished_meeting(services)
    url = f"/api/meetings/{mid}/followup"
    assert (
        await client.post(url, json={"instruction": "x" * 301}, headers=auth)
    ).status_code == 422
    assert (
        await client.put(url, json={"subject": "", "body": "b"}, headers=auth)
    ).status_code == 422
    missing = await client.put(url, json={"subject": "s", "body": "b"}, headers=auth)
    assert missing.status_code == 404  # nothing to save yet
    assert (await client.get("/api/meetings/nope/followup", headers=auth)).status_code == 404
    assert (await client.get(url)).status_code == 401
