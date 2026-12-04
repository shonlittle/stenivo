"""Golden test: a 30-minute scripted meeting through six incremental passes."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from stenivo.config import Settings
from stenivo.domain.meeting import MeetingCreate, ParticipantIn
from stenivo.llm.fake import ScriptedLLMProvider
from stenivo.notes.schemas import NotesDelta
from stenivo.secrets import MemorySecretStore
from stenivo.services import Overrides, Services
from tests.golden.planning_meeting import EXPECTED, PASS_WINDOWS, PASSES, TRANSCRIPT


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


async def test_thirty_minute_meeting_produces_the_golden_notes(
    svc: Services, llm: ScriptedLLMProvider
) -> None:
    detail = await svc.meetings.create(
        MeetingCreate(participants=[ParticipantIn(display_name="Dana")]),
        default_template_id="general",
    )
    mid = detail.id
    seg_ids: list[int] = []
    by_text: dict[str, int] = {}

    def to_ids(lines: list[int]) -> list[int]:
        return [seg_ids[n] if n < len(seg_ids) else 10_000 + n for n in lines]

    for (start, end), recorded in zip(PASS_WINDOWS, PASSES, strict=True):
        for minute, speaker, text in TRANSCRIPT[start:end]:
            ms = round(minute * 60_000)
            seg_ids.append(
                await svc.transcripts.add_segment(
                    mid,
                    source="mic" if speaker == "Me" else "system",
                    speaker_label=speaker,
                    start_ms=ms,
                    end_ms=ms + 8000,
                    text=text,
                    provider="fake",
                )
            )
        delta = NotesDelta.model_validate(
            {
                "rolling_summary": recorded["rolling_summary"],
                "add": [{**a, "evidence": to_ids(a["evidence"])} for a in recorded.get("add", [])],
                "update": [
                    {
                        **{k: v for k, v in u.items() if k != "ref"},
                        "id": f"n{by_text[u['ref']]}",
                        "evidence": to_ids(u["evidence"]),
                    }
                    for u in recorded.get("update", [])
                ],
                "resolve": [
                    {
                        **{k: v for k, v in r.items() if k != "ref"},
                        "id": f"n{by_text[r['ref']]}",
                        "evidence": to_ids(r["evidence"]),
                    }
                    for r in recorded.get("resolve", [])
                ],
            }
        )
        llm.push(delta)
        result = await svc.notes.run_pass(mid)
        assert result.ran
        # Bounded cost: each call carries only its own window of the transcript.
        sent = llm.requests[-1].user
        assert sent.count("[seg:") == end - start
        by_text = {i.text: i.id for i in (await svc.notes.view(mid)).items}

    view = await svc.notes.view(mid)
    line_of = {sid: n for n, sid in enumerate(seg_ids)}
    got = [
        (
            i.kind.value,
            i.text,
            i.owner,
            i.due_text,
            i.status.value if i.status else None,
            i.resolution,
            [line_of[e] for e in i.evidence],
        )
        for i in view.items
    ]
    assert got == EXPECTED
    assert view.usage.calls == len(PASSES)
    assert view.revision == len(PASSES)
