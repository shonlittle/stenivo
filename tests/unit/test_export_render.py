"""Exporters: Markdown and text snapshots, JSON schema, filenames.

Set ``UPDATE_SNAPSHOTS=1`` once to rewrite the snapshot files after an
intended change, then review the diff.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import jsonschema
import pytest

from stenivo.domain.enums import ActionStatus, MeetingStatus, MeetingType, NoteKind, NoteOrigin
from stenivo.domain.template import GENERAL_TEMPLATE
from stenivo.export.model import (
    ExportMeeting,
    ExportNote,
    ExportParticipant,
    ExportSection,
    ExportSegment,
    ExportSummary,
    MeetingExport,
    json_schema,
)
from stenivo.export.render import duration, export_filename, to_markdown, to_text

SNAPSHOTS = Path(__file__).parent.parent / "snapshots"
SCHEMA_FILE = Path(__file__).parent.parent.parent / "schemas" / "meeting-export.v1.json"
START = datetime(2026, 12, 3, 17, 5, tzinfo=UTC)


def sample(**changes: object) -> MeetingExport:
    export = MeetingExport(
        exported_at=START + timedelta(hours=1),
        meeting=ExportMeeting(
            id="3f1c0d2e-0000-4000-8000-000000000001",
            title="Beta launch / planning: Q1",
            meeting_type=MeetingType.GENERAL,
            mode="virtual",
            status=MeetingStatus.COMPLETED,
            language="en",
            created_at=START - timedelta(minutes=5),
            started_at=START,
            ended_at=START + timedelta(minutes=42),
            duration_ms=(41 * 60 + 50) * 1000,
            participants=[ExportParticipant(name="Dana", role="PM"), ExportParticipant(name="Lee")],
            transcription_provider="local-whisper",
            llm_provider="anthropic",
            used_external_processing=True,
        ),
        summary=ExportSummary(
            kind="final",
            text="The team agreed to ship the beta on Friday.\n\nBudget is approved.",
            model="claude-opus-5-5",
        ),
        sections=[
            ExportSection(kind=s.kind, title=s.title) for s in GENERAL_TEMPLATE.definition.sections
        ],
        notes=[
            ExportNote(
                id=1,
                kind=NoteKind.DECISION,
                text="Ship the beta on Friday",
                origin=NoteOrigin.AI,
                evidence=[11, 12],
            ),
            ExportNote(
                id=2,
                kind=NoteKind.ACTION_ITEM,
                text="Write the release notes",
                origin=NoteOrigin.AI,
                status=ActionStatus.OPEN,
                owner="Me",
                due_text="by Thursday",
                evidence=[14],
            ),
            ExportNote(
                id=3,
                kind=NoteKind.ACTION_ITEM,
                text="Book the demo room",
                origin=NoteOrigin.USER,
                status=ActionStatus.DONE,
                evidence=[],
            ),
            ExportNote(
                id=4,
                kind=NoteKind.OPEN_QUESTION,
                text="Is the budget approved?",
                origin=NoteOrigin.AI,
                resolution="Finance approved it",
                evidence=[15],
            ),
            ExportNote(
                id=5,
                kind=NoteKind.OPEN_QUESTION,
                text="Who owns  support\nrotation?",
                origin=NoteOrigin.AI,
                evidence=[13],
            ),
        ],
        manual_notes="Dana = PM.\n\n- check *pricing* page",
        transcript=[
            ExportSegment(
                id=11,
                start_ms=0,
                end_ms=4000,
                source="system",
                speaker="Others",
                text="Let's ship the beta on Friday.",
            ),
            ExportSegment(
                id=12, start_ms=5000, end_ms=9000, source="mic", speaker="Me", text="Agreed."
            ),
            ExportSegment(
                id=13,
                start_ms=65_000,
                end_ms=69_000,
                source="system",
                speaker="Others",
                text="Who owns the support rotation?",
            ),
            ExportSegment(
                id=14,
                start_ms=3_725_000,
                end_ms=3_729_000,
                source="mic",
                speaker="Me",
                text="I'll write the release notes by Thursday.",
                edited=True,
            ),
            ExportSegment(
                id=15,
                start_ms=3_730_000,
                end_ms=3_731_000,
                source="system",
                speaker="Others",
                text="Budget is approved.",
            ),
        ],
    )
    return export.model_copy(update=changes)


def check_snapshot(name: str, actual: str) -> None:
    path = SNAPSHOTS / name
    if os.environ.get("UPDATE_SNAPSHOTS") == "1":
        path.write_text(actual)
    assert path.exists(), f"missing snapshot {name}; run with UPDATE_SNAPSHOTS=1"
    assert actual == path.read_text()


def test_markdown_snapshot() -> None:
    check_snapshot("export.md", to_markdown(sample(), tz=UTC))


def test_text_snapshot() -> None:
    check_snapshot("export.txt", to_text(sample(), tz=UTC))


def test_summary_only_and_rolling_summary() -> None:
    export = sample(summary=ExportSummary(kind="rolling", text="So far: beta planning."))
    md = to_markdown(export, tz=UTC, summary_only=True)
    assert "## Transcript" not in md
    assert "## My notes" not in md
    assert "has not finished" in md
    assert "So far: beta planning." in md
    txt = to_text(export, tz=UTC, summary_only=True)
    assert "Transcript" not in txt
    assert "My notes" not in txt


def test_empty_meeting_renders() -> None:
    export = sample(summary=None, notes=[], transcript=[], manual_notes="")
    assert to_markdown(export, tz=UTC).startswith("# Beta launch / planning: Q1\n")
    assert "## " not in to_markdown(export, tz=UTC)
    assert to_text(export, tz=UTC).count("\n") < 10


def test_json_round_trips_and_matches_the_committed_schema() -> None:
    schema = json.loads(SCHEMA_FILE.read_text())
    assert schema == json.loads(json.dumps(json_schema())), (
        "schemas/meeting-export.v1.json is stale; regenerate it from stenivo.export.model"
    )
    jsonschema.Draft202012Validator.check_schema(schema)
    raw = sample().model_dump_json(indent=2)
    jsonschema.validate(json.loads(raw), schema)
    assert MeetingExport.model_validate_json(raw) == sample()
    broken = json.loads(raw) | {"schema_version": "2"}
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(broken, schema)


def test_filename_is_safe_and_dated() -> None:
    assert export_filename(sample(), "md", UTC) == "2026-12-03-beta-launch-planning-q1.md"
    tokyo = timezone(timedelta(hours=9))
    assert export_filename(sample(), "txt", tokyo).startswith("2026-12-04-")
    odd = sample(meeting=sample().meeting.model_copy(update={"title": 'Café "über" ✨'}))
    assert export_filename(odd, "json", UTC) == "2026-12-03-cafe-uber.json"
    blank = sample(meeting=sample().meeting.model_copy(update={"title": "✨✨"}))
    assert export_filename(blank, "json", UTC) == "2026-12-03-meeting.json"


@pytest.mark.parametrize(
    ("ms", "label"),
    [
        (0, "0 s"),
        (59_000, "59 s"),
        (60_000, "1 min"),
        (41 * 60_000, "41 min"),
        (3_725_000, "1 h 02 min"),
    ],
)
def test_duration(ms: int, label: str) -> None:
    assert duration(ms) == label
