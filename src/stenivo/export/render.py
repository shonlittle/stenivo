"""Render a ``MeetingExport`` as Markdown or plain text (pure, snapshot-tested).

Dates are shown in ``tz`` (the Mac's local time zone by default). Note and
transcript text is put on one line each; the user's own notes are copied
verbatim. ``summary_only`` leaves out the user's notes and the transcript
(used for "Copy summary").
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from datetime import datetime, tzinfo

from stenivo.domain.enums import ActionStatus, NoteKind
from stenivo.export.model import ExportNote, MeetingExport

MODE_LABELS = {
    "virtual": "Virtual meeting (microphone and system audio)",
    "in_person": "In person (microphone)",
    "system_only": "System audio only",
    "imported": "Imported recording",
}
_SPACE = re.compile(r"\s+")
_SLUG = re.compile(r"[^a-z0-9]+")


def one_line(text: str) -> str:
    return _SPACE.sub(" ", text).strip()


def clock(ms: int) -> str:
    seconds = ms // 1000
    return f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"


def duration(ms: int) -> str:
    seconds = round(ms / 1000)
    if seconds < 60:
        return f"{seconds} s"
    minutes = round(seconds / 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min" if hours else f"{minutes} min"


def date_label(value: datetime, tz: tzinfo | None) -> str:
    local = value.astimezone(tz)
    hour = local.hour % 12 or 12
    return f"{local:%A}, {local:%B} {local.day}, {local.year}, {hour}:{local:%M %p}"


def export_filename(export: MeetingExport, extension: str, tz: tzinfo | None = None) -> str:
    """e.g. ``2026-12-03-weekly-sync.md`` (ASCII only, safe in a header)."""
    when = (export.meeting.started_at or export.meeting.created_at).astimezone(tz)
    ascii_title = unicodedata.normalize("NFKD", export.meeting.title).encode("ascii", "ignore")
    slug = _SLUG.sub("-", ascii_title.decode().lower()).strip("-")[:60].strip("-") or "meeting"
    return f"{when:%Y-%m-%d}-{slug}.{extension}"


class _Context:
    def __init__(self, export: MeetingExport, tz: tzinfo | None) -> None:
        self.export = export
        self.tz = tz
        self.starts = {s.id: s.start_ms for s in export.transcript}

    def facts(self) -> list[tuple[str, str]]:
        meeting = self.export.meeting
        rows = [("Date", date_label(meeting.started_at or meeting.created_at, self.tz))]
        if meeting.duration_ms:
            rows.append(("Duration", duration(meeting.duration_ms)))
        if meeting.participants:
            rows.append(("Participants", ", ".join(p.name for p in meeting.participants)))
        rows.append(("Recording", MODE_LABELS.get(meeting.mode, meeting.mode)))
        if meeting.used_external_processing:
            rows.append(("Processing", "Includes external AI or transcription services"))
        return rows

    def when(self, note: ExportNote) -> str | None:
        times = [self.starts[e] for e in note.evidence if e in self.starts]
        return clock(min(times)) if times else None

    def sections(self) -> list[tuple[str, list[ExportNote]]]:
        out: list[tuple[str, list[ExportNote]]] = []
        for section in self.export.sections:
            notes = [n for n in self.export.notes if n.kind is section.kind]
            if section.kind is NoteKind.OPEN_QUESTION:  # unresolved first
                notes.sort(key=lambda n: n.resolution is not None)
            if notes:
                out.append((section.title, notes))
        return out


def _details(note: ExportNote, bold: Callable[[str], str], separator: str) -> str:
    parts: list[str] = []
    if note.owner:
        parts.append(f"{bold('Owner:')} {one_line(note.owner)}")
    if note.due_text:
        parts.append(f"{bold('Due:')} {one_line(note.due_text)}")
    if note.status is ActionStatus.CANCELLED:
        parts.append("cancelled")
    return separator.join(parts)


def to_markdown(
    export: MeetingExport, *, tz: tzinfo | None = None, summary_only: bool = False
) -> str:
    ctx = _Context(export, tz)
    lines = [f"# {one_line(export.meeting.title)}", ""]
    lines += [f"- **{label}:** {value}" for label, value in ctx.facts()]

    if export.summary is not None and export.summary.text:
        lines += ["", "## Summary", ""]
        if export.summary.kind == "rolling":
            lines += ["_Summary so far: post-meeting processing has not finished._", ""]
        lines.append(export.summary.text.strip())

    for title, notes in ctx.sections():
        lines += ["", f"## {title}", ""]
        for note in notes:
            prefix = "- "
            if note.kind is NoteKind.ACTION_ITEM:
                prefix = "- [x] " if note.status is ActionStatus.DONE else "- [ ] "
            text = one_line(note.text)
            details = _details(note, lambda s: f"**{s}**", " · ")
            when = ctx.when(note)
            line = prefix + text
            if details:
                line += f" — {details}"
            if when:
                line += f" `{when}`"
            lines.append(line)
            if note.resolution:
                lines.append(f"  - Answered: {one_line(note.resolution)}")

    if not summary_only:
        if export.manual_notes.strip():
            lines += ["", "## My notes", "", export.manual_notes.strip()]
        if export.transcript:
            lines += ["", "## Transcript", ""]
            for seg in export.transcript:
                lines += [
                    f"**{clock(seg.start_ms)} · {one_line(seg.speaker)}:** {one_line(seg.text)}",
                    "",
                ]
            lines.pop()
    return "\n".join(lines).rstrip() + "\n"


def _heading(title: str, underline: str) -> list[str]:
    return [title, underline * len(title)]


def to_text(export: MeetingExport, *, tz: tzinfo | None = None, summary_only: bool = False) -> str:
    ctx = _Context(export, tz)
    lines = _heading(one_line(export.meeting.title), "=")
    lines.append("")
    lines += [f"{label}: {value}" for label, value in ctx.facts()]

    if export.summary is not None and export.summary.text:
        lines += ["", *_heading("Summary", "-"), ""]
        if export.summary.kind == "rolling":
            lines += ["(Summary so far: post-meeting processing has not finished.)", ""]
        lines.append(export.summary.text.strip())

    for title, notes in ctx.sections():
        lines += ["", *_heading(title, "-"), ""]
        for note in notes:
            prefix = "- "
            if note.kind is NoteKind.ACTION_ITEM:
                prefix = "[x] " if note.status is ActionStatus.DONE else "[ ] "
            line = prefix + one_line(note.text)
            details = _details(note, lambda s: s, "; ")
            if details:
                line += f" ({details})"
            when = ctx.when(note)
            if when:
                line += f" [{when}]"
            lines.append(line)
            if note.resolution:
                lines.append(f"    Answered: {one_line(note.resolution)}")

    if not summary_only:
        if export.manual_notes.strip():
            lines += ["", *_heading("My notes", "-"), "", export.manual_notes.strip()]
        if export.transcript:
            lines += ["", *_heading("Transcript", "-"), ""]
            lines += [
                f"[{clock(seg.start_ms)}] {one_line(seg.speaker)}: {one_line(seg.text)}"
                for seg in export.transcript
            ]
    return "\n".join(lines).rstrip() + "\n"
