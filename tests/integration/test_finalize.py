"""Post-meeting processing against a real database with a scripted model."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import select

from stenivo.config import Settings
from stenivo.domain.enums import MeetingStatus, NoteKind
from stenivo.domain.meeting import MeetingCreate, ParticipantIn
from stenivo.domain.notes import NoteCreate
from stenivo.llm.base import NotConfiguredError, UnavailableError
from stenivo.llm.fake import ScriptedLLMProvider
from stenivo.notes.finalize import PURPOSE_FINAL, PURPOSE_PART, Finalizer
from stenivo.notes.schemas import (
    ChunkDigest,
    FinalNotes,
    ItemMerge,
    ItemResolution,
    NewItem,
    NotesDelta,
)
from stenivo.secrets import MemorySecretStore
from stenivo.services import Overrides, Services
from stenivo.storage import models as m
from stenivo.storage.errors import ConflictError
from stenivo.storage.notes import LlmCallRepository

LINES = [
    ("Others", "Let's ship the beta on Friday."),
    ("Me", "Agreed, Friday it is."),
    ("Others", "Who writes the release notes?"),
    ("Me", "I'll write the release notes."),
    ("Others", "Is the budget approved? Yes, finance approved it this morning."),
]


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


async def meeting_with_transcript(svc: Services) -> tuple[str, list[int]]:
    detail = await svc.meetings.create(
        MeetingCreate(participants=[ParticipantIn(display_name="Dana")]),
        default_template_id="general",
    )
    ids = []
    for index, (speaker, text) in enumerate(LINES):
        ids.append(
            await svc.transcripts.add_segment(
                detail.id,
                source="mic" if speaker == "Me" else "system",
                speaker_label=speaker,
                start_ms=index * 5000,
                end_ms=index * 5000 + 4000,
                text=text,
                provider="fake",
            )
        )
    return detail.id, ids


async def live_pass(svc: Services, llm: ScriptedLLMProvider, mid: str, delta: NotesDelta) -> None:
    llm.push(delta)
    await svc.notes.run_pass(mid)


async def test_final_pass_consolidates_and_summarises(
    svc: Services, llm: ScriptedLLMProvider, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    mid, ids = await meeting_with_transcript(svc)
    await live_pass(
        svc,
        llm,
        mid,
        NotesDelta(
            rolling_summary="Beta planning.",
            add=[
                NewItem(kind=NoteKind.DECISION, text="Ship the beta on Friday", evidence=[ids[0]]),
                NewItem(
                    kind=NoteKind.DECISION, text="Beta release set for Friday", evidence=[ids[1]]
                ),
                NewItem(
                    kind=NoteKind.DECISION, text="Release goes out end of week", evidence=[ids[1]]
                ),
                NewItem(
                    kind=NoteKind.OPEN_QUESTION, text="Is the budget approved?", evidence=[ids[4]]
                ),
            ],
        ),
    )
    items = {i.text: i.id for i in await svc.notes_repo.items(mid)}
    mine = await svc.notes_repo.create_user_item(
        mid, NoteCreate(kind=NoteKind.DECISION, text="Friday launch (my wording)")
    )
    await svc.meetings.set_manual_notes(mid, "Dana = PM. SECRET-NOTE")

    llm.push(
        FinalNotes(
            executive_summary=(
                "  The team agreed to ship the beta on Friday.\n\n\nBudget is approved. "
            ),
            add=[
                NewItem(
                    kind=NoteKind.ACTION_ITEM,
                    text="Write the release notes",
                    owner="Me",
                    due_text="Monday",  # never said: dropped
                    evidence=[ids[3]],
                ),
                NewItem(kind=NoteKind.RISK, text="Unsupported", evidence=[999_999]),
            ],
            resolve=[
                ItemResolution(
                    id=f"n{items['Is the budget approved?']}",
                    resolution="Finance approved it",
                    evidence=[ids[4]],
                )
            ],
            merge=[
                ItemMerge(
                    keep=f"n{items['Ship the beta on Friday']}",
                    duplicates=[f"n{items['Beta release set for Friday']}", f"n{mine.id}"],
                ),
                ItemMerge(
                    keep=f"n{mine.id}", duplicates=[f"n{items['Release goes out end of week']}"]
                ),
            ],
        )
    )
    outcome = await svc.finalizer.run(mid)
    assert outcome.ran
    assert outcome.parts == 1

    request = llm.requests[-1]
    assert request.model == "claude-opus-5-5"  # final_model
    assert "<transcript>" in request.user
    assert "SECRET-NOTE" in request.user
    assert "Let's ship" not in request.system  # meeting data stays out of the cached prompt

    view = await svc.notes.view(mid)
    by_text = {i.text: i for i in view.items}
    assert set(by_text) == {
        "Ship the beta on Friday",
        "Friday launch (my wording)",
        "Is the budget approved?",
        "Write the release notes",
    }
    assert by_text["Ship the beta on Friday"].evidence == [ids[0], ids[1]]
    assert by_text["Friday launch (my wording)"].evidence == [ids[1]]  # gained evidence only
    assert by_text["Is the budget approved?"].resolution == "Finance approved it"
    action = by_text["Write the release notes"]
    assert (action.owner, action.due_text) == ("Me", None)
    assert view.final_summary is not None
    assert view.final_summary.text == (
        "The team agreed to ship the beta on Friday.\n\nBudget is approved."
    )
    detail = await svc.meetings.get(mid)
    assert (
        detail.summary_preview == "The team agreed to ship the beta on Friday. Budget is approved."
    )
    assert detail.manual_notes == "Dana = PM. SECRET-NOTE"  # untouched
    assert all("SECRET-NOTE" not in i.text for i in view.items)

    async with svc.db.session() as session:
        purposes = list(await session.scalars(select(m.LlmCall.purpose)))
        snapshots = list(await session.scalars(select(m.NotesRevision.snapshot_json)))
    assert purposes == ["notes.incremental", PURPOSE_FINAL]
    assert snapshots[-1]["final"] is True
    assert len(snapshots[0]["items"]) == 4  # the running notes are kept as history

    ours = [r for r in caplog.records if r.name.startswith("stenivo")]
    assert any(r.getMessage() == "Meeting finalized" for r in ours)
    logged = " ".join(str(v) for r in ours for v in r.__dict__.values())
    for secret in ("SECRET-NOTE", "release notes", "Budget is approved", "Friday"):
        assert secret not in logged


async def test_retry_replaces_the_final_summary(svc: Services, llm: ScriptedLLMProvider) -> None:
    mid, _ = await meeting_with_transcript(svc)
    llm.push(FinalNotes(executive_summary="First."), FinalNotes(executive_summary="Second."))
    await svc.finalizer.run(mid)
    await svc.finalizer.run(mid)
    async with svc.db.session() as session:
        finals = list(
            await session.scalars(
                select(m.MeetingSummary.body_md).where(m.MeetingSummary.kind == "final")
            )
        )
    assert finals == ["Second."]


async def test_long_meeting_is_condensed_in_parts(
    svc: Services, llm: ScriptedLLMProvider, settings: Settings
) -> None:
    mid, ids = await meeting_with_transcript(svc)
    finalizer = Finalizer(
        repo=svc.notes_repo,
        ledger=LlmCallRepository(svc.db),
        settings=svc.settings,
        templates=svc.templates,
        provider_factory=lambda _u: llm,
        single_call_words=20,
        part_words=12,
    )

    def digest(_system: str, user: str) -> ChunkDigest:
        seen = [int(x) for x in re.findall(r"\[seg:(\d+) ", user)]
        return ChunkDigest(
            summary=f"Part with {len(seen)} lines",
            highlights=[NewItem(kind=NoteKind.DECISION, text="Ship Friday", evidence=seen[:1])],
        )

    llm.push(
        digest,
        digest,
        digest,
        FinalNotes(
            executive_summary="Condensed.",
            add=[NewItem(kind=NoteKind.DECISION, text="Ship Friday", evidence=[ids[0]])],
        ),
    )
    outcome = await finalizer.run(mid)
    parts = [r for r in llm.requests if "<transcript_part " in r.user]
    assert outcome.parts == len(parts) == 3
    seen = [int(x) for r in parts for x in re.findall(r"\[seg:(\d+) ", r.user)]
    assert seen == ids  # every line in exactly one part, in order
    final = llm.requests[-1].user
    assert "<transcript_parts>" in final
    assert "[seg:" not in final
    assert "Part with" in final
    items = await svc.notes_repo.items(mid)
    assert [(i.text, i.evidence) for i in items] == [("Ship Friday", [ids[0]])]
    async with svc.db.session() as session:
        purposes = list(await session.scalars(select(m.LlmCall.purpose)))
    assert purposes == [PURPOSE_PART] * 3 + [PURPOSE_FINAL]


async def test_empty_meeting_needs_no_model(svc: Services, llm: ScriptedLLMProvider) -> None:
    detail = await svc.meetings.create(MeetingCreate(), default_template_id="general")
    outcome = await svc.finalizer.run(detail.id)
    assert not outcome.ran
    assert llm.requests == []
    assert (await svc.notes.view(detail.id)).final_summary is None


async def stopped_meeting(svc: Services) -> str:
    """A meeting the controller treats as just stopped (finalizing)."""
    mid, _ = await meeting_with_transcript(svc)
    await svc.session_store.transition(mid, "start")
    await svc.session_store.transition(mid, "stop")
    return mid


async def test_failure_needs_attention_and_retry_completes(
    svc: Services, llm: ScriptedLLMProvider
) -> None:
    mid = await stopped_meeting(svc)
    sub = svc.hub.subscribe(mid)
    llm.push(
        NotesDelta(rolling_summary="So far."),  # the flush pass
        UnavailableError("Couldn't reach the AI service. Retrying shortly."),
    )
    svc.sessions._launch_finalize(mid)  # pyright: ignore[reportPrivateUsage]
    failed = await svc.sessions.wait_finalized(mid)
    assert failed.status is MeetingStatus.NEEDS_ATTENTION
    assert failed.allowed_actions == ["finish"]
    assert failed.attention is not None
    assert "Couldn't reach" in failed.attention
    assert (await svc.meetings.get(mid)).counts.transcript_segments == len(LINES)  # all kept

    llm.push(FinalNotes(executive_summary="Recovered."))
    retrying = await svc.sessions.finish(mid)
    assert retrying.status is MeetingStatus.FINALIZING
    done = await svc.sessions.wait_finalized(mid)
    assert done.status is MeetingStatus.COMPLETED
    assert done.attention is None
    assert (await svc.notes.view(mid)).final_summary is not None

    events = []
    while not sub.queue.empty():
        events.append(sub.queue.get_nowait())
    states = [e["snapshot"]["status"] for e in events if e["type"] == "session.state"]
    assert states == ["needs_attention", "finalizing", "completed"]
    assert any(e["type"] == "notes.updated" and e["notes"]["final_summary"] for e in events)


async def test_missing_key_explains_itself(svc: Services, llm: ScriptedLLMProvider) -> None:
    mid = await stopped_meeting(svc)
    error = NotConfiguredError("Add an Anthropic API key to turn on AI notes.")
    llm.push(error, error)
    svc.sessions._launch_finalize(mid)  # pyright: ignore[reportPrivateUsage]
    snap = await svc.sessions.wait_finalized(mid)
    assert snap.status is MeetingStatus.NEEDS_ATTENTION
    assert snap.attention is not None
    assert "API key" in snap.attention
    # No request was made: no failed call in the ledger, nothing marked external.
    assert (await svc.notes.view(mid)).usage.calls == 0
    assert not (await svc.meetings.get(mid)).used_external_processing


async def test_shutdown_while_finalizing_leaves_it_finishable(
    settings: Settings,
) -> None:
    slow = ScriptedLLMProvider(latency_s=5.0)
    svc = await Services.start(
        settings, MemorySecretStore(), overrides=Overrides(llm_factory=lambda _u: slow)
    )
    mid = await stopped_meeting(svc)
    slow.push(NotesDelta(rolling_summary="x"), FinalNotes(executive_summary="never"))
    svc.sessions._launch_finalize(mid)  # pyright: ignore[reportPrivateUsage]
    await asyncio.sleep(0.1)
    with pytest.raises(ConflictError, match="still being written"):
        await svc.meetings.delete(mid)
    await svc.stop()

    again = await Services.start(settings, MemorySecretStore())
    try:
        snap = await again.sessions.snapshot(mid)
        assert snap.status is MeetingStatus.INTERRUPTED
        assert snap.allowed_actions == ["start", "finish"]
    finally:
        await again.stop()
