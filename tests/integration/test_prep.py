"""Prep briefs end to end (M16): related meetings, lists, write, exclude, errors, API."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import update

from stenivo.app import create_app
from stenivo.chat.service import ChatError
from stenivo.config import Settings
from stenivo.domain.enums import ActionStatus, MeetingStatus, NoteKind
from stenivo.domain.meeting import MeetingCreate, MeetingUpdate, ParticipantIn
from stenivo.domain.notes import NoteCreate, NotePatch
from stenivo.domain.prep import RelatedExclusion
from stenivo.llm.base import UnavailableError
from stenivo.llm.fake import DemoLLMProvider, ScriptedLLMProvider
from stenivo.notes.schemas import PrepBriefDraft, PrepPoint
from stenivo.secrets import MemorySecretStore
from stenivo.services import Overrides, Services
from stenivo.storage import models as m
from stenivo.storage.errors import ConflictError

Auth = dict[str, str]
DANA = ParticipantIn(display_name="Dana Reyes", email="dana@example.com")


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


async def set_status(svc: Services, meeting_id: str, status: MeetingStatus) -> None:
    """Test seeding only: the app changes status through SessionController."""
    async with svc.db.session() as session, session.begin():
        await session.execute(
            update(m.Meeting).where(m.Meeting.id == meeting_id).values(status=status.value)
        )


async def past_meeting(
    svc: Services,
    title: str,
    days_ago: int,
    people: list[ParticipantIn],
    notes: list[NoteCreate] = [],  # noqa: B006 - never mutated
    summary: str | None = None,
) -> str:
    detail = await svc.meetings.create(
        MeetingCreate(title=title, participants=people), default_template_id="general"
    )
    await svc.session_store.transition(detail.id, "start")
    when = datetime.now(UTC) - timedelta(days=days_ago)
    await svc.session_store.mark_started(detail.id, when)
    for item in notes:
        await svc.notes_repo.create_user_item(detail.id, item)
    if summary:
        async with svc.db.session() as session, session.begin():
            session.add(m.MeetingSummary(meeting_id=detail.id, kind="final", body_md=summary))
    await set_status(svc, detail.id, MeetingStatus.COMPLETED)
    return detail.id


async def seeded(svc: Services) -> tuple[str, str, str, str]:
    """Two meetings with Dana, one unrelated, and a new draft with Dana."""
    budget = await past_meeting(
        svc,
        "Budget review",
        3,
        [DANA],
        [NoteCreate(kind=NoteKind.ACTION_ITEM, text="Send the proposal", owner="Dana")],
        "Dana will send the proposal.",
    )
    kickoff = await past_meeting(
        svc,
        "Pilot kickoff",
        10,
        [ParticipantIn(display_name="dana reyes")],
        [
            NoteCreate(kind=NoteKind.DECISION, text="Run a four-week pilot"),
            NoteCreate(kind=NoteKind.OPEN_QUESTION, text="Who signs off the budget?"),
        ],
    )
    other = await past_meeting(
        svc,
        "Hiring",
        2,
        [ParticipantIn(display_name="Sam")],
        [NoteCreate(kind=NoteKind.ACTION_ITEM, text="Post the job ad")],
    )
    draft = await svc.meetings.create(
        MeetingCreate(title="Dana catch-up", participants=[DANA]), default_template_id="general"
    )
    return draft.id, budget, kickoff, other


def brief(*points: PrepPoint) -> PrepBriefDraft:
    return PrepBriefDraft(points=list(points), agenda=["Proposal status"])


async def test_lists_come_from_related_meetings_only(svc: Services) -> None:
    draft, budget, kickoff, _ = await seeded(svc)
    state = await svc.prep.state(draft)
    assert [(r.id, r.reasons) for r in state.related] == [
        (budget, ["with Dana Reyes"]),
        (kickoff, ["with Dana Reyes"]),
    ]
    assert [a.text for a in state.action_items] == ["Send the proposal"]  # not "Post the job ad"
    assert [d.text for d in state.decisions] == ["Run a four-week pilot"]
    assert [q.text for q in state.open_questions] == ["Who signs off the budget?"]
    assert state.ready
    assert state.brief is None


async def test_done_elsewhere_disappears_here(svc: Services) -> None:
    draft, budget, *_ = await seeded(svc)
    item = (await svc.notes_repo.items(budget))[0]
    await svc.notes_repo.patch_item(budget, item.id, NotePatch(status=ActionStatus.DONE))
    assert (await svc.prep.state(draft)).action_items == []


async def test_participants_change_the_related_meetings(svc: Services) -> None:
    draft, *_ = await seeded(svc)
    await svc.meetings.update(draft, MeetingUpdate(participants=[]))
    assert not (await svc.prep.state(draft)).ready
    await svc.meetings.update(draft, MeetingUpdate(title="Pilot kickoff #2"))
    assert [r.reasons for r in (await svc.prep.state(draft)).related] == [["same series"]]


async def test_write_then_exclude_marks_it_stale(svc: Services, llm: ScriptedLLMProvider) -> None:
    draft, budget, kickoff, _ = await seeded(svc)
    llm.push(
        brief(
            PrepPoint(text="Dana owes the proposal", meetings=["m1"], notes=[]),
            PrepPoint(text="Made up", meetings=["m3"], notes=[]),
        )
    )
    state = await svc.prep.generate(draft)
    assert state.brief is not None
    assert [p.text for p in state.brief.points] == ["Dana owes the proposal"]
    assert state.brief.points[0].meeting_ids == [budget]
    assert state.brief.removed == 1
    assert state.brief.related_ids == [budget, kickoff]
    assert not state.stale

    request = llm.requests[0].user
    assert "Dana will send the proposal." in request
    assert "Post the job ad" not in request  # the unrelated meeting
    assert "[seg:" not in request

    state = await svc.prep.exclude(draft, RelatedExclusion(meeting_id=kickoff))
    assert [r.excluded for r in state.related] == [False, True]
    assert state.decisions == []  # its notes left the lists
    assert state.stale

    llm.push(brief(PrepPoint(text="Only budget", meetings=["m1"], notes=[])))
    await svc.prep.generate(draft)
    assert "Run a four-week pilot" not in llm.requests[1].user

    await svc.prep.discard(draft)
    state = await svc.prep.state(draft)
    assert state.brief is None
    assert [r.excluded for r in state.related] == [False, True]  # exclusions kept

    state = await svc.prep.exclude(draft, RelatedExclusion(meeting_id=kickoff, excluded=False))
    assert [r.excluded for r in state.related] == [False, False]


async def test_not_ready_without_related_or_all_excluded(svc: Services) -> None:
    alone = await svc.meetings.create(MeetingCreate(title="Solo"), default_template_id="general")
    state = await svc.prep.state(alone.id)
    assert not state.ready
    assert state.reason
    assert "No earlier meetings" in state.reason
    with pytest.raises(ChatError) as refused:
        await svc.prep.generate(alone.id)
    assert (refused.value.status_code, refused.value.code) == (409, "not_ready")

    draft, budget, kickoff, _ = await seeded(svc)
    await svc.prep.exclude(draft, RelatedExclusion(meeting_id=budget))
    state = await svc.prep.exclude(draft, RelatedExclusion(meeting_id=kickoff))
    assert not state.ready
    assert state.reason
    assert "left out" in state.reason


async def test_started_meeting_only_looks_before_it(svc: Services) -> None:
    draft, budget, kickoff, _ = await seeded(svc)
    await svc.session_store.transition(draft, "start")
    await svc.session_store.mark_started(draft, datetime.now(UTC) - timedelta(days=5))
    state = await svc.prep.state(draft)
    assert [r.id for r in state.related] == [kickoff]  # the budget review came after
    assert budget not in [r.id for r in state.related]


async def test_provider_error_saves_nothing(svc: Services, llm: ScriptedLLMProvider) -> None:
    draft, *_ = await seeded(svc)
    llm.push(UnavailableError("down"))
    with pytest.raises(ChatError) as failed:
        await svc.prep.generate(draft)
    assert failed.value.status_code == 503
    assert (await svc.prep.state(draft)).brief is None


async def test_one_brief_at_a_time(svc: Services, llm: ScriptedLLMProvider) -> None:
    draft, *_ = await seeded(svc)
    llm.latency_s = 0.2
    llm.push(brief())
    first = asyncio.create_task(svc.prep.generate(draft))
    await asyncio.sleep(0.05)
    assert (await svc.prep.state(draft)).busy
    with pytest.raises(ConflictError):
        await svc.prep.generate(draft)
    with pytest.raises(ConflictError):
        await svc.prep.discard(draft)
    await first


async def test_deleted_with_the_meeting(svc: Services, llm: ScriptedLLMProvider) -> None:
    draft, *_ = await seeded(svc)
    llm.push(brief())
    await svc.prep.generate(draft)
    await svc.meetings.delete(draft)
    async with svc.db.session() as session:
        assert await session.get(m.PrepBrief, draft) is None


async def test_demo_provider_writes_from_the_notes(settings: Settings) -> None:
    services = await Services.start(
        settings, MemorySecretStore(), overrides=Overrides(llm_factory=lambda _u: DemoLLMProvider())
    )
    try:
        draft, budget, kickoff, _ = await seeded(services)
        state = await services.prep.generate(draft)
        assert state.brief is not None
        texts = [p.text for p in state.brief.points]
        assert "Check on: Send the proposal (Dana)" in texts
        assert "Decided last time: Run a four-week pilot" in texts
        assert state.brief.removed == 0
        assert {i for p in state.brief.points for i in p.meeting_ids} == {budget, kickoff}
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
    draft, _, kickoff, _ = await seeded(services)
    url = f"/api/meetings/{draft}/prep"
    state = (await client.get(url, headers=auth)).json()
    assert state["ready"] is True
    assert len(state["related"]) == 2

    written = await client.post(url, headers=auth)
    assert written.status_code == 200
    assert written.json()["brief"]["points"]

    excluded = await client.patch(
        f"{url}/related", json={"meeting_id": kickoff, "excluded": True}, headers=auth
    )
    assert excluded.json()["stale"] is True

    assert (await client.delete(url, headers=auth)).status_code == 204
    assert (await client.get(url, headers=auth)).json()["brief"] is None


async def test_api_validation(client: httpx.AsyncClient, auth: Auth, services: Services) -> None:
    draft, *_ = await seeded(services)
    url = f"/api/meetings/{draft}/prep"
    assert (await client.patch(f"{url}/related", json={}, headers=auth)).status_code == 422
    assert (
        await client.patch(f"{url}/related", json={"meeting_id": "x", "extra": 1}, headers=auth)
    ).status_code == 422
    assert (await client.get("/api/meetings/nope/prep", headers=auth)).status_code == 404
    assert (await client.get(url)).status_code == 401
