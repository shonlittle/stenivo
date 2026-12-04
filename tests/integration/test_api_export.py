"""The export endpoint end to end: a finished meeting in all three formats."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import jsonschema

from stenivo.domain.enums import NoteKind
from stenivo.domain.meeting import MeetingCreate, ParticipantIn
from stenivo.domain.notes import NoteCreate
from stenivo.export.model import MeetingExport
from stenivo.services import Services

SCHEMA = json.loads(
    (Path(__file__).parent.parent.parent / "schemas" / "meeting-export.v1.json").read_text()
)


def services_of(client: httpx.AsyncClient) -> Services:
    transport = client._transport  # pyright: ignore[reportPrivateUsage]
    return transport.app.state.services  # type: ignore[attr-defined]


async def seeded(client: httpx.AsyncClient) -> str:
    svc = services_of(client)
    detail = await svc.meetings.create(
        MeetingCreate(title="Weekly sync", participants=[ParticipantIn(display_name="Dana")]),
        default_template_id="general",
    )
    seg = await svc.transcripts.add_segment(
        detail.id,
        source="mic",
        speaker_label="Me",
        start_ms=61_000,
        end_ms=64_000,
        text="I'll send the agenda.",
        provider="fake",
    )
    await svc.notes_repo.create_user_item(
        detail.id, NoteCreate(kind=NoteKind.ACTION_ITEM, text="Send the agenda", owner="Me")
    )
    await svc.meetings.set_manual_notes(detail.id, "Remember the *demo*.")
    assert seg
    return detail.id


async def test_export_formats(client: httpx.AsyncClient, auth: dict[str, str]) -> None:
    mid = await seeded(client)

    md = await client.get(f"/api/meetings/{mid}/export", params={"format": "md"}, headers=auth)
    assert md.status_code == 200
    assert md.headers["content-type"].startswith("text/markdown")
    assert md.headers["cache-control"] == "no-store"
    assert md.headers["content-disposition"].startswith('attachment; filename="')
    assert md.headers["content-disposition"].endswith('-weekly-sync.md"')
    assert "# Weekly sync" in md.text
    assert "- [ ] Send the agenda — **Owner:** Me" in md.text
    assert "Remember the *demo*." in md.text
    assert "· Me:** I'll send the agenda." in md.text

    txt = await client.get(f"/api/meetings/{mid}/export?format=txt", headers=auth)
    assert txt.headers["content-type"].startswith("text/plain")
    assert "Weekly sync\n===========" in txt.text

    short = await client.get(
        f"/api/meetings/{mid}/export?format=md&summary_only=true", headers=auth
    )
    assert "Send the agenda" in short.text
    assert "Transcript" not in short.text
    assert "Remember the" not in short.text

    raw = await client.get(f"/api/meetings/{mid}/export?format=json", headers=auth)
    assert raw.headers["content-type"] == "application/json"
    data = raw.json()
    jsonschema.validate(data, SCHEMA)
    export = MeetingExport.model_validate(data)
    assert export.meeting.title == "Weekly sync"
    assert [s.text for s in export.transcript] == ["I'll send the agenda."]
    assert export.summary is None


async def test_export_errors(client: httpx.AsyncClient, auth: dict[str, str]) -> None:
    assert (await client.get("/api/meetings/nope/export", headers=auth)).status_code == 404
    mid = await seeded(client)
    bad = await client.get(f"/api/meetings/{mid}/export?format=pdf", headers=auth)
    assert bad.status_code == 422
    assert (await client.get(f"/api/meetings/{mid}/export")).status_code == 401
