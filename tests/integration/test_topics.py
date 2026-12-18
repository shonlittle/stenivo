"""Recurring topics end to end (M18): scan, reuse, user edits, failures, backfill, API."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select, update

from stenivo.app import create_app
from stenivo.chat.service import ChatError
from stenivo.config import Settings
from stenivo.domain.enums import ActionStatus, MeetingStatus, NoteKind
from stenivo.domain.meeting import MeetingCreate, MeetingQuery, ParticipantIn
from stenivo.domain.notes import NoteCreate, NotePatch
from stenivo.domain.topics import MeetingTopicsUpdate, TopicMerge, TopicUpdate
from stenivo.llm.base import NotConfiguredError, UnavailableError
from stenivo.llm.fake import ScriptedLLMProvider
from stenivo.notes.schemas import FinalNotes, NewItem, NotesDelta, TopicTag, TopicTags
from stenivo.notes.topics import PURPOSE
from stenivo.secrets import MemorySecretStore
from stenivo.services import Overrides, Services
from stenivo.storage import models as m
from stenivo.storage.errors import ConflictError, NotFoundError

Auth = dict[str, str]


@pytest.fixture
def llm() -> ScriptedLLMProvider:
    return ScriptedLLMProvider()


@pytest.fixture
def topics_on(settings: Settings) -> Settings:
    return settings.model_copy(update={"find_topics": True})


@pytest.fixture
async def svc(topics_on: Settings, llm: ScriptedLLMProvider) -> AsyncIterator[Services]:
    services = await Services.start(
        topics_on, MemorySecretStore(), overrides=Overrides(llm_factory=lambda _u: llm)
    )
    yield services
    await services.stop()


async def set_status(svc: Services, meeting_id: str, status: MeetingStatus) -> None:
    """Test seeding only: the app changes status through SessionController."""
    async with svc.db.session() as session, session.begin():
        await session.execute(
            update(m.Meeting).where(m.Meeting.id == meeting_id).values(status=status.value)
        )


async def finished(
    svc: Services,
    title: str,
    days_ago: int,
    notes: list[NoteCreate],
    summary: str = "",
) -> tuple[str, list[int]]:
    """A completed meeting with notes and a final summary; returns its note ids."""
    detail = await svc.meetings.create(
        MeetingCreate(title=title, participants=[ParticipantIn(display_name="Dana")]),
        default_template_id="general",
    )
    await svc.session_store.transition(detail.id, "start")
    await svc.session_store.mark_started(detail.id, datetime.now(UTC) - timedelta(days=days_ago))
    ids = [(await svc.notes_repo.create_user_item(detail.id, n)).id for n in notes]
    if summary:
        async with svc.db.session() as session, session.begin():
            session.add(m.MeetingSummary(meeting_id=detail.id, kind="final", body_md=summary))
    await set_status(svc, detail.id, MeetingStatus.COMPLETED)
    return detail.id, ids


def tags(*items: tuple[str | None, str, list[int]]) -> TopicTags:
    return TopicTags(
        topics=[
            TopicTag(ref=ref, name=name, description=f"About {name}", notes=[f"n{i}" for i in ids])
            for ref, name, ids in items
        ]
    )


def decision(text: str) -> NoteCreate:
    return NoteCreate(kind=NoteKind.DECISION, text=text)


def action(text: str) -> NoteCreate:
    return NoteCreate(kind=NoteKind.ACTION_ITEM, text=text, owner="Dana")


async def three_meetings(svc: Services, llm: ScriptedLLMProvider) -> tuple[str, str, str, int]:
    """Two meetings about a pricing change and one about a hire (the acceptance case)."""
    first, (d1, a1) = await finished(
        svc, "Pricing kickoff", 9, [decision("Move to per-seat pricing"), action("Draft the plan")]
    )
    llm.push(tags((None, "Pricing change", [d1, a1])))
    await svc.topics.scan(first)

    hire, (h1,) = await finished(svc, "Hiring sync", 5, [decision("Open a senior role")])
    llm.push(tags((None, "Senior hire", [h1])))
    await svc.topics.scan(hire)

    second, (d2,) = await finished(svc, "Pricing check-in", 1, [decision("Launch in March")])
    llm.push(tags((None, "Pricing changes", [d2])))  # a near-duplicate name
    await svc.topics.scan(second)

    pricing = (await svc.topics.for_meeting(first)).topics[0].id
    return first, hire, second, pricing


async def test_topics_reused_across_meetings_and_listed(
    svc: Services, llm: ScriptedLLMProvider
) -> None:
    first, hire, second, pricing = await three_meetings(svc, llm)
    assert (await svc.topics.for_meeting(second)).topics[0].id == pricing  # not a new topic

    listed = await svc.topics.list(min_meetings=2)
    assert [(t.name, t.meetings) for t in listed.topics] == [("Pricing change", 2)]
    assert listed.hidden == 1  # the hire, in one meeting
    assert [t.name for t in (await svc.topics.list(min_meetings=1)).topics] == [
        "Pricing change",
        "Senior hire",
    ]

    detail = await svc.topics.detail(pricing)
    assert [x.id for x in detail.meetings] == [second, first]  # newest first
    assert [d.text for d in detail.meetings[1].decisions] == ["Move to per-seat pricing"]
    assert [(a.text, a.status) for a in detail.meetings[1].action_items] == [
        ("Draft the plan", ActionStatus.OPEN)
    ]
    item = detail.meetings[1].action_items[0]
    await svc.notes_repo.patch_item(first, item.note_id, NotePatch(status=ActionStatus.DONE))
    again = await svc.topics.detail(pricing)
    assert again.meetings[1].action_items[0].status is ActionStatus.DONE

    # The second scan was shown the first topic to reuse, as "t<id>".
    assert f'"ref": "t{pricing}"' in llm.requests[-1].user
    async with svc.db.session() as session:
        purposes = list(await session.scalars(select(m.LlmCall.purpose)))
    assert purposes.count(PURPOSE) == 3
    assert hire not in [x.id for x in detail.meetings]


async def test_history_filters_by_topic(svc: Services, llm: ScriptedLLMProvider) -> None:
    first, _, second, pricing = await three_meetings(svc, llm)
    page = await svc.meetings.list(MeetingQuery(topic_id=pricing))
    assert {i.id for i in page.items} == {first, second}
    await svc.topics.set_for_meeting(first, MeetingTopicsUpdate(topic_ids=[]))
    page = await svc.meetings.list(MeetingQuery(topic_id=pricing))
    assert [i.id for i in page.items] == [second]


async def test_user_choices_survive_a_rerun(svc: Services, llm: ScriptedLLMProvider) -> None:
    mid, (n1, n2) = await finished(svc, "Roadmap", 2, [decision("Ship v2"), decision("Hire QA")])
    llm.push(tags((None, "Release plan", [n1]), (None, "QA hiring", [n2])))
    found = await svc.topics.scan(mid)
    release, qa = (t.id for t in found.topics)

    # Remove "QA hiring", add an existing topic and a new one.
    other, (o1,) = await finished(svc, "Ops", 3, [decision("Rotate on-call")])
    llm.push(tags((None, "On-call", [o1])))
    oncall = (await svc.topics.scan(other)).topics[0].id
    mine = await svc.topics.set_for_meeting(
        mid, MeetingTopicsUpdate(topic_ids=[release, oncall], new_names=["  Budget  "])
    )
    assert [(t.name, t.source) for t in mine.topics] == [
        ("Release plan", "ai"),
        ("On-call", "user"),
        ("Budget", "user"),
    ]

    # The re-run proposes the removed topic again and drops the release plan.
    llm.push(tags((f"t{qa}", "QA hiring", [n2]), (None, "Budgets", [n1])))
    rerun = await svc.topics.scan(mid)
    assert [(t.name, t.source) for t in rerun.topics] == [("On-call", "user"), ("Budget", "user")]
    assert qa not in [t.id for t in rerun.topics]  # removed stays removed

    # Adding it back by hand works.
    back = await svc.topics.set_for_meeting(
        mid, MeetingTopicsUpdate(topic_ids=[t.id for t in rerun.topics] + [qa])
    )
    assert "QA hiring" in [t.name for t in back.topics]


async def test_scan_runs_after_the_final_summary(svc: Services, llm: ScriptedLLMProvider) -> None:
    detail = await svc.meetings.create(MeetingCreate(title="Beta"), default_template_id="general")
    seg = await svc.transcripts.add_segment(
        detail.id,
        source="mic",
        speaker_label="Me",
        start_ms=0,
        end_ms=1000,
        text="We ship the beta on Friday.",
        provider="fake",
    )
    await svc.session_store.transition(detail.id, "start")
    await svc.session_store.transition(detail.id, "stop")
    llm.push(
        NotesDelta(rolling_summary="Beta."),
        FinalNotes(
            executive_summary="Beta ships Friday.",
            add=[NewItem(kind=NoteKind.DECISION, text="Ship the beta Friday", evidence=[seg])],
        ),
        lambda _s, user: tags(
            (None, "Beta launch", [int(user.split('"id": "n')[1].split('"')[0])])
        ),
    )
    svc.sessions._launch_finalize(detail.id)  # pyright: ignore[reportPrivateUsage]
    snap = await svc.sessions.wait_finalized(detail.id)
    assert snap.status is MeetingStatus.COMPLETED
    found = await svc.topics.for_meeting(detail.id)
    assert [t.name for t in found.topics] == ["Beta launch"]
    assert found.scan is not None
    assert found.scan.status == "done"
    assert "We ship the beta" not in llm.requests[-1].user  # no transcript in the topics call


async def test_failure_keeps_the_meeting_and_can_be_retried(
    svc: Services, llm: ScriptedLLMProvider
) -> None:
    mid, (n1,) = await finished(svc, "Vendors", 2, [decision("Drop vendor A")])
    llm.push(UnavailableError("down"))
    await svc.topics.after_meeting(mid)  # never raises
    assert (await svc.meetings.get(mid)).status is MeetingStatus.COMPLETED
    listed = await svc.topics.list(min_meetings=1)
    assert [(f.meeting_id, f.error) for f in listed.failed] == [(mid, "unavailable")]
    assert listed.untagged == 0  # tried, so not "without topics"

    llm.push(UnavailableError("down"))
    with pytest.raises(ChatError) as caught:
        await svc.topics.scan(mid)
    assert caught.value.status_code == 503

    llm.push(tags((None, "Vendors", [n1])))
    retried = await svc.topics.scan(mid)
    assert [t.name for t in retried.topics] == ["Vendors"]
    assert (await svc.topics.list(min_meetings=1)).failed == []


async def test_no_key_records_nothing(svc: Services, llm: ScriptedLLMProvider) -> None:
    mid, _ = await finished(svc, "Vendors", 2, [decision("Drop vendor A")])
    llm.push(NotConfiguredError("no key"))
    await svc.topics.after_meeting(mid)
    view = await svc.topics.for_meeting(mid)
    assert view.topics == []
    assert view.scan is None
    assert (await svc.topics.list(min_meetings=1)).untagged == 1
    llm.push(NotConfiguredError("no key"))
    with pytest.raises(ChatError) as caught:
        await svc.topics.scan(mid)
    assert caught.value.status_code == 409


async def test_setting_off_makes_no_call(settings: Settings, llm: ScriptedLLMProvider) -> None:
    services = await Services.start(  # the shared test settings lock topics off
        settings, MemorySecretStore(), overrides=Overrides(llm_factory=lambda _u: llm)
    )
    try:
        mid, _ = await finished(services, "Vendors", 2, [decision("Drop vendor A")])
        await services.topics.after_meeting(mid)
        assert llm.requests == []
        assert (await services.topics.for_meeting(mid)).scan is None
    finally:
        await services.stop()


async def test_meeting_without_notes_needs_no_call(svc: Services, llm: ScriptedLLMProvider) -> None:
    mid, _ = await finished(svc, "Empty", 1, [])
    await svc.topics.after_meeting(mid)
    assert llm.requests == []
    view = await svc.topics.for_meeting(mid)
    assert view.topics == []
    assert view.scan is not None
    assert view.scan.status == "done"


async def test_unfinished_meetings_are_not_scanned(svc: Services, llm: ScriptedLLMProvider) -> None:
    mid, _ = await finished(svc, "Broken", 1, [decision("x")])
    await set_status(svc, mid, MeetingStatus.NEEDS_ATTENTION)
    await svc.topics.after_meeting(mid)
    assert llm.requests == []
    with pytest.raises(ConflictError):
        await svc.topics.scan(mid)


async def test_backfill_oldest_first_and_stop(svc: Services, llm: ScriptedLLMProvider) -> None:
    old, (o1,) = await finished(svc, "Old", 30, [decision("a")])
    mid, (m1,) = await finished(svc, "Middle", 20, [decision("b")])
    _new, (n1,) = await finished(svc, "New", 10, [decision("c")])
    assert (await svc.topics.list(min_meetings=1)).untagged == 3

    llm.latency_s = 0.05
    llm.push(tags((None, "Old one", [o1])), UnavailableError("down"), tags((None, "New", [n1])))
    started = await svc.topics.start_backfill()
    assert started.running
    assert started.total == 3
    with pytest.raises(ConflictError):
        await svc.topics.start_backfill()
    done = await svc.topics.wait_backfill()
    assert (done.running, done.done, done.failed, done.stopped) == (False, 3, 1, False)
    titles = ["Old", "Middle", "New"]
    order = [next(t for t in titles if f"Title: {t}\n" in r.user) for r in llm.requests]
    assert order == titles
    assert [t.name for t in (await svc.topics.for_meeting(old)).topics] == ["Old one"]
    assert (await svc.topics.list(min_meetings=1)).untagged == 0
    del mid, m1

    # Stop after the meeting being looked at.
    more = [await finished(svc, f"Later {i}", 5 - i, [decision("x")]) for i in range(3)]
    llm.push(*(tags((None, f"T{i}", ids)) for i, (_, ids) in enumerate(more)))
    await svc.topics.start_backfill()
    await asyncio.sleep(0.01)
    svc.topics.stop_backfill()
    stopped = await svc.topics.wait_backfill()
    assert stopped.stopped
    assert stopped.done == 1
    assert (await svc.topics.list(min_meetings=1)).untagged == 2


async def test_backfill_stops_without_a_key(svc: Services, llm: ScriptedLLMProvider) -> None:
    for i in range(2):
        await finished(svc, f"M{i}", 3 - i, [decision("x")])
    llm.push(NotConfiguredError("no key"))
    await svc.topics.start_backfill()
    done = await svc.topics.wait_backfill()
    assert done.message is not None
    assert "API key" in done.message
    assert done.done == 0
    assert len(llm.requests) == 1


async def test_rename_merge_delete(svc: Services, llm: ScriptedLLMProvider) -> None:
    first, hire, second, pricing = await three_meetings(svc, llm)
    senior = (await svc.topics.for_meeting(hire)).topics[0].id

    renamed = await svc.topics.update(pricing, TopicUpdate(name="Per-seat pricing"))
    assert renamed.name == "Per-seat pricing"
    with pytest.raises(ConflictError):
        await svc.topics.update(pricing, TopicUpdate(name="senior hires"))
    described = await svc.topics.update(pricing, TopicUpdate(description="New model"))
    assert (described.name, described.description) == ("Per-seat pricing", "New model")

    merged = await svc.topics.merge(senior, TopicMerge(into_id=pricing))
    assert {x.id for x in merged.meetings} == {first, second, hire}
    with pytest.raises(NotFoundError):
        await svc.topics.detail(senior)
    with pytest.raises(ConflictError):
        await svc.topics.merge(pricing, TopicMerge(into_id=pricing))

    await svc.meetings.delete(hire)
    assert {x.id for x in (await svc.topics.detail(pricing)).meetings} == {first, second}
    await svc.meetings.delete(first)
    await svc.meetings.delete(second)
    assert (await svc.topics.list(min_meetings=0)).topics[0].meetings == 0  # the topic stays

    await svc.topics.delete(pricing)
    assert (await svc.topics.list(min_meetings=0)).topics == []


async def test_merge_keeps_the_meeting_tagged(svc: Services, llm: ScriptedLLMProvider) -> None:
    mid, (n1,) = await finished(svc, "Plans", 1, [decision("x")])
    llm.push(tags((None, "Plan A", [n1]), (None, "Plan B", [n1])))
    a, b = (t.id for t in (await svc.topics.scan(mid)).topics)
    await svc.topics.set_for_meeting(mid, MeetingTopicsUpdate(topic_ids=[a]))  # remove B
    await svc.topics.merge(a, TopicMerge(into_id=b))
    assert [t.id for t in (await svc.topics.for_meeting(mid)).topics] == [b]


# ---------------------------------------------------------------------- API


@pytest.fixture
async def api(
    topics_on: Settings, llm: ScriptedLLMProvider
) -> AsyncIterator[tuple[httpx.AsyncClient, Services]]:
    app = create_app(
        topics_on, secret_store=MemorySecretStore(), overrides=Overrides(llm_factory=lambda _u: llm)
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1") as c,
    ):
        yield c, app.state.services


async def test_api_flow_and_validation(
    api: tuple[httpx.AsyncClient, Services], llm: ScriptedLLMProvider, auth: Auth
) -> None:
    client, svc = api
    mid, (n1,) = await finished(svc, "Pricing", 1, [decision("Raise prices")])
    llm.push(tags((None, "Pricing", [n1])))
    found = await client.post(f"/api/meetings/{mid}/topics/scan", headers=auth)
    assert found.status_code == 200
    topic_id = found.json()["topics"][0]["id"]

    listed = (await client.get("/api/topics", headers=auth)).json()
    assert listed["topics"] == []
    assert listed["hidden"] == 1
    listed = (await client.get("/api/topics?min_meetings=1", headers=auth)).json()
    assert listed["topics"][0]["name"] == "Pricing"
    assert (await client.get("/api/topics?min_meetings=-1", headers=auth)).status_code == 422

    detail = await client.get(f"/api/topics/{topic_id}", headers=auth)
    assert detail.json()["meetings"][0]["decisions"][0]["text"] == "Raise prices"
    assert (await client.get("/api/topics/999", headers=auth)).status_code == 404

    patch = await client.patch(
        f"/api/topics/{topic_id}", headers=auth, json={"name": "Prices", "x": 1}
    )
    assert patch.status_code == 422
    too_long = await client.patch(f"/api/topics/{topic_id}", headers=auth, json={"name": "x" * 61})
    assert too_long.status_code == 422
    ok = await client.patch(f"/api/topics/{topic_id}", headers=auth, json={"name": "Prices"})
    assert ok.json()["name"] == "Prices"

    put = await client.put(
        f"/api/meetings/{mid}/topics", headers=auth, json={"topic_ids": [], "new_names": ["Q1"]}
    )
    assert [t["name"] for t in put.json()["topics"]] == ["Q1"]
    bad = await client.put(f"/api/meetings/{mid}/topics", headers=auth, json={"topic_ids": [999]})
    assert bad.status_code == 404
    history = await client.get(f"/api/meetings?topic_id={topic_id}", headers=auth)
    assert history.json()["total"] == 0  # removed from the meeting

    merge = await client.post(
        f"/api/topics/{topic_id}/merge", headers=auth, json={"into_id": topic_id}
    )
    assert merge.status_code == 409

    backfill = await client.post("/api/topics/backfill", headers=auth)
    assert backfill.json()["running"] is False
    assert backfill.json()["total"] == 0
    assert (await client.delete("/api/topics/backfill", headers=auth)).status_code == 200
    assert (await client.delete(f"/api/topics/{topic_id}", headers=auth)).status_code == 204
    assert (await client.get("/api/topics", headers=auth)).status_code == 200
    assert (await client.get("/api/topics")).status_code == 401
