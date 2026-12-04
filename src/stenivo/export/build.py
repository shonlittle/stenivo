"""Assemble a ``MeetingExport`` from storage (read-only)."""

from __future__ import annotations

from datetime import UTC, datetime

from stenivo.domain.template import GENERAL_TEMPLATE, Template
from stenivo.export.model import (
    ExportMeeting,
    ExportNote,
    ExportParticipant,
    ExportSection,
    ExportSegment,
    ExportSummary,
    MeetingExport,
)
from stenivo.storage.errors import NotFoundError
from stenivo.storage.meetings import MeetingRepository
from stenivo.storage.notes import NotesRepository
from stenivo.storage.templates import TemplateRepository

PAGE = 200


async def build_export(
    meeting_id: str,
    *,
    meetings: MeetingRepository,
    notes: NotesRepository,
    templates: TemplateRepository,
    now: datetime | None = None,
) -> MeetingExport:
    detail = await meetings.get(meeting_id)  # NotFoundError for unknown meetings

    segments: list[ExportSegment] = []
    after = 0
    while True:
        page = await meetings.transcript(meeting_id, after_id=after, limit=PAGE)
        segments.extend(
            ExportSegment(
                id=s.id,
                start_ms=s.start_ms,
                end_ms=s.end_ms,
                source=s.source,
                speaker=s.speaker_name or s.speaker_label,
                text=s.text,
                edited=s.edited,
            )
            for s in page.items
        )
        if page.next_after_id is None:
            break
        after = page.next_after_id

    final = await notes.final_summary(meeting_id)
    summary: ExportSummary | None
    if final is not None:
        summary = ExportSummary(kind="final", text=final.text, model=final.model)
    else:
        rolling = (await notes.progress(meeting_id)).rolling_summary
        summary = ExportSummary(kind="rolling", text=rolling) if rolling else None

    template = await _template(templates, detail.template_id)
    return MeetingExport(
        exported_at=now or datetime.now(UTC),
        meeting=ExportMeeting(
            id=detail.id,
            title=detail.title,
            meeting_type=detail.meeting_type,
            mode=detail.mode.value,
            status=detail.status,
            language=detail.language,
            created_at=detail.created_at,
            started_at=detail.started_at,
            ended_at=detail.ended_at,
            duration_ms=detail.duration_ms,
            participants=[
                ExportParticipant(name=p.display_name, email=p.email, role=p.role)
                for p in detail.participants
            ],
            transcription_provider=detail.transcription_provider,
            llm_provider=detail.llm_provider,
            used_external_processing=detail.used_external_processing,
        ),
        summary=summary,
        sections=[ExportSection(kind=s.kind, title=s.title) for s in template.definition.sections],
        notes=[
            ExportNote(
                id=i.id,
                kind=i.kind,
                text=i.text,
                origin=i.origin,
                status=i.status,
                owner=i.owner,
                due_text=i.due_text,
                resolution=i.resolution,
                evidence=i.evidence,
            )
            for i in await notes.items(meeting_id)
            if not i.deleted
        ],
        manual_notes=detail.manual_notes,
        transcript=segments,
    )


async def _template(templates: TemplateRepository, template_id: str | None) -> Template:
    if template_id is None:
        return GENERAL_TEMPLATE
    try:
        return await templates.get(template_id)
    except NotFoundError:
        return GENERAL_TEMPLATE
