"""Incremental notes passes against a real database with a scripted model."""

from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import select

from stenivo.config import Settings
from stenivo.domain.enums import NoteKind
from stenivo.domain.meeting import MeetingCreate, ParticipantIn
from stenivo.domain.notes import NotePatch
from stenivo.llm.base import NotConfiguredError, UnavailableError, Usage
from stenivo.llm.fake import ScriptedLLMProvider
from stenivo.notes.schemas import ItemResolution, ItemUpdate, NewItem, NotesDelta
from stenivo.secrets import MemorySecretStore
from stenivo.services import Overrides, Services
from stenivo.storage import models as m


@pytest.fixture
def llm() -> ScriptedLLMProvider:
    return ScriptedLLMProvider()


@pytest.fixture
async def svc(settings: Settings, llm: ScriptedLLMProvider) -> AsyncIterator[Services]:
    services = await Services.start(
        settings,
        MemorySecretStore(),
        overrides=Overrides(llm_factory=lambda _user: llm, notes_poll_seconds=0.01),
    )
    yield services
    await services.stop()


async def meeting(svc: Services) -> str:
    detail = await svc.meetings.create(
        MeetingCreate(participants=[ParticipantIn(display_name="Dana")]),
        default_template_id="general",
    )
    return detail.id


async def say(svc: Services, meeting_id: str, *lines: tuple[str, str]) -> list[int]:
    ids = []
    for speaker, text in lines:
        start = len(ids) * 5000
        ids.append(
            await svc.transcripts.add_segment(
                meeting_id,
                source="mic" if speaker == "Me" else "system",
                speaker_label=speaker,
                start_ms=start,
                end_ms=start + 4000,
                text=text,
                provider="fake",
            )
        )
    return ids


def window_ids(user: str) -> list[int]:
    return [int(x) for x in re.findall(r"\[seg:(\d+) ", user)]


async def test_pass_writes_evidence_linked_notes_and_usage(
    svc: Services, llm: ScriptedLLMProvider, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)  # log calls must work (and stay content-free)
    mid = await meeting(svc)
    ids = await say(
        svc,
        mid,
        ("Others", "Let's ship the beta on Friday."),
        ("Me", "I'll send the release notes."),
    )
    llm.push(
        NotesDelta(
            rolling_summary="Beta timing agreed.",
            add=[
                NewItem(kind=NoteKind.DECISION, text="Ship the beta on Friday", evidence=[ids[0]]),
                NewItem(
                    kind=NoteKind.ACTION_ITEM,
                    text="Send the release notes",
                    owner="Me",
                    due_text="Friday",  # said, but not in the cited segment
                    evidence=[ids[1]],
                ),
                NewItem(kind=NoteKind.RISK, text="Made up", evidence=[9999]),
            ],
        )
    )
    sub = svc.hub.subscribe(mid)
    result = await svc.notes.run_pass(mid)
    assert result.ran

    view = await svc.notes.view(mid)
    assert [(i.kind, i.text, i.evidence) for i in view.items] == [
        (NoteKind.DECISION, "Ship the beta on Friday", [ids[0]]),
        (NoteKind.ACTION_ITEM, "Send the release notes", [ids[1]]),
    ]
    action = view.items[1]
    assert (action.owner, action.due_text) == ("Me", None)
    assert view.rolling_summary == "Beta timing agreed."
    assert view.revision == 1
    assert view.usage.calls == 1
    assert view.usage.last_call_input_tokens > 0

    events = [sub.queue.get_nowait()["type"] for _ in range(sub.queue.qsize())]
    assert events == ["notes.status", "notes.updated"]

    done = next(r for r in caplog.records if r.getMessage() == "Notes pass done")
    assert done.__dict__["items_created"] == 2
    ours = [r for r in caplog.records if r.name.startswith("stenivo")]
    logged = " ".join(str(v) for r in ours for v in r.__dict__.values())
    assert "release notes" not in logged  # no transcript or note text in our logs
    assert "Beta timing agreed" not in logged

    request = llm.requests[0]
    assert window_ids(request.user) == ids
    assert "Dana" in request.user  # participants block
    assert request.model == "claude-opus-5-5"

    async with svc.db.session() as session:
        meeting_row = await session.get(m.Meeting, mid)
        assert meeting_row is not None
        assert meeting_row.llm_provider == "fake"
        assert meeting_row.used_external_processing is False


async def test_next_pass_sends_only_new_segments(svc: Services, llm: ScriptedLLMProvider) -> None:
    mid = await meeting(svc)
    first = await say(svc, mid, ("Others", "Budget review is next week."))
    llm.push(
        NotesDelta(
            rolling_summary="s1",
            add=[NewItem(kind=NoteKind.DISCUSSION_POINT, text="Budget review", evidence=first)],
        )
    )
    await svc.notes.run_pass(mid)
    assert not (await svc.notes.run_pass(mid)).ran  # nothing new: no call

    second = await say(svc, mid, ("Me", "The budget review moves to Monday."))
    llm.push(
        NotesDelta(
            rolling_summary="s2",
            add=[NewItem(kind=NoteKind.DISCUSSION_POINT, text="Budget review", evidence=second)],
        )
    )
    await svc.notes.run_pass(mid)
    assert window_ids(llm.requests[1].user) == second
    assert "s1" in llm.requests[1].user  # rolling summary carried forward
    view = await svc.notes.view(mid)
    assert len(view.items) == 1  # restated point merged, not duplicated
    assert view.items[0].evidence == first + second


async def test_user_edits_lock_items_against_the_model(
    svc: Services, llm: ScriptedLLMProvider
) -> None:
    mid = await meeting(svc)
    ids = await say(svc, mid, ("Others", "We decided to hire a designer."))
    llm.push(
        NotesDelta(
            rolling_summary="s",
            add=[NewItem(kind=NoteKind.DECISION, text="Hire a designer", evidence=ids)],
        )
    )
    await svc.notes.run_pass(mid)
    note = (await svc.notes.view(mid)).items[0]
    await svc.notes_repo.patch_item(mid, note.id, NotePatch(text="Hire a senior designer"))

    more = await say(svc, mid, ("Others", "Also the designer should start in May."))
    llm.push(
        NotesDelta(
            rolling_summary="s",
            update=[ItemUpdate(id=f"n{note.id}", text="Hire a designer in May", evidence=more)],
            add=[NewItem(kind=NoteKind.DECISION, text="Hire a senior designer", evidence=more)],
        )
    )
    await svc.notes.run_pass(mid)
    items = (await svc.notes.view(mid)).items
    assert [(i.text, i.locked) for i in items] == [("Hire a senior designer", True)]

    await svc.notes_repo.delete_item(mid, note.id)
    final = await say(svc, mid, ("Others", "So, hiring a senior designer."))
    llm.push(
        NotesDelta(
            rolling_summary="s",
            add=[NewItem(kind=NoteKind.DECISION, text="Hire a senior designer", evidence=final)],
        )
    )
    await svc.notes.run_pass(mid)
    assert (await svc.notes.view(mid)).items == []  # tombstone: not resurrected


async def test_failure_is_reported_recorded_and_recovers(
    svc: Services, llm: ScriptedLLMProvider
) -> None:
    mid = await meeting(svc)
    ids = await say(svc, mid, ("Others", "Open question: which region first?"))
    llm.push(
        UnavailableError("Anthropic is unavailable; notes will retry.", usage=Usage()),
        NotesDelta(
            rolling_summary="s",
            add=[NewItem(kind=NoteKind.OPEN_QUESTION, text="Which region first?", evidence=ids)],
        ),
    )
    with pytest.raises(UnavailableError):
        await svc.notes.run_pass(mid)
    view = await svc.notes.view(mid)
    assert view.status.state == "error"
    assert view.usage.failed_calls == 1
    assert view.items == []

    await svc.notes.run_pass(mid)  # same window again: nothing was lost
    view = await svc.notes.view(mid)
    assert view.status.state == "idle"
    assert [i.text for i in view.items] == ["Which region first?"]


async def test_missing_key_disables_notes_without_a_ledger_entry(
    svc: Services, llm: ScriptedLLMProvider
) -> None:
    mid = await meeting(svc)
    await say(svc, mid, ("Others", "hello"))
    llm.push(NotConfiguredError("Add an Anthropic API key to turn on AI notes."))
    with pytest.raises(NotConfiguredError):
        await svc.notes.run_pass(mid)
    view = await svc.notes.view(mid)
    assert view.status.state == "disabled"
    assert view.usage.calls == 0


async def test_runner_coalesces_refreshes_and_stop_flushes(
    svc: Services, llm: ScriptedLLMProvider
) -> None:
    mid = await meeting(svc)
    await svc.notes.start(mid)
    ids = await say(svc, mid, ("Others", "Risk: the vendor may be late."))
    seen: list[list[int]] = []

    def answer(_system: str, user: str) -> NotesDelta:
        seen.append(window_ids(user))
        return NotesDelta(
            rolling_summary="s",
            add=[NewItem(kind=NoteKind.RISK, text="Vendor may be late", evidence=window_ids(user))],
        )

    llm.push(answer, answer)
    llm.latency_s = 0.3  # the first pass is still waiting on the model when stop arrives
    for _ in range(5):
        await svc.notes.refresh(mid)
    await _until(lambda: len(llm.requests) == 1)  # sent, answer not back yet
    later = await say(svc, mid, ("Others", "The vendor confirmed a delay."))
    await svc.notes.stop(mid, flush=True)  # lets that pass save, then flushes the rest
    assert seen == [ids, later]  # no window sent twice
    view = await svc.notes.view(mid)
    assert view.usage.calls == 2
    assert view.items[0].evidence == ids + later
    assert not svc.notes.is_running(mid)


async def test_resolution_of_open_question(svc: Services, llm: ScriptedLLMProvider) -> None:
    mid = await meeting(svc)
    q = await say(svc, mid, ("Others", "Which region do we launch first?"))
    llm.push(
        NotesDelta(
            rolling_summary="s",
            add=[NewItem(kind=NoteKind.OPEN_QUESTION, text="Which region first?", evidence=q)],
        )
    )
    await svc.notes.run_pass(mid)
    question = (await svc.notes.view(mid)).items[0]
    a = await say(svc, mid, ("Me", "Let's launch in the EU first."))
    llm.push(
        NotesDelta(
            rolling_summary="s",
            resolve=[ItemResolution(id=f"n{question.id}", resolution="EU first", evidence=a)],
        )
    )
    await svc.notes.run_pass(mid)
    resolved = (await svc.notes.view(mid)).items[0]
    assert resolved.resolution == "EU first"
    assert resolved.evidence == q + a
    async with svc.db.session() as session:
        revisions = list(await session.scalars(select(m.NotesRevision.revision)))
    assert revisions == [1, 2]


async def _until(predicate: Any, limit: float = 3.0) -> None:
    import asyncio

    deadline = asyncio.get_running_loop().time() + limit
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.01)


async def test_new_discussion_points_stop_at_the_topic_budget(
    svc: Services, llm: ScriptedLLMProvider
) -> None:
    # A real hour-long call produced 102 discussion points. Early in a meeting
    # the target is 4 topics, so a pass may add at most 4 + SLACK of them.
    mid = await meeting(svc)
    ids = await say(svc, mid, ("Others", "We covered many different subjects today."))
    texts = [
        "Hiring two engineers for the platform team",
        "Quarterly budget review with finance",
        "Roadmap order for the mobile release",
        "Price increase for annual customers",
        "Security audit findings from November",
        "Travel policy for the conference in March",
        "Offsite venue and catering choices",
        "Switching the build system to a new vendor",
        "Billing errors reported by enterprise accounts",
        "Support rotation over the holidays",
    ]
    llm.push(
        NotesDelta(
            rolling_summary="Many subjects.",
            add=[
                NewItem(
                    kind=NoteKind.DISCUSSION_POINT,
                    text=text,
                    evidence=[ids[0]],
                )
                for text in texts
            ]
            + [NewItem(kind=NoteKind.RISK, text="Too many subjects at once", evidence=[ids[0]])],
        )
    )
    await svc.notes.run_pass(mid)
    view = await svc.notes.view(mid)
    kinds = [i.kind for i in view.items]
    assert kinds.count(NoteKind.DISCUSSION_POINT) == 8
    assert kinds.count(NoteKind.RISK) == 1
    assert "about 4 suit a meeting this long" in llm.requests[0].user
