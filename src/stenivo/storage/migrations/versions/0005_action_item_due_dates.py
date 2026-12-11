"""Fill action items' due dates from their due text (M14, D32). Data only.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-10 14:00:00.000000

``note_items.due_date`` existed unused since the baseline. New and edited
items get it from the notes repository; this fills it once for items written
before M14. It uses the pure reader in ``stenivo.domain.due_dates``; if that
reader changes later, already-filled dates stay as they are.
"""

from __future__ import annotations

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

from stenivo.domain import due_dates

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    rows = conn.execute(
        sa.text(
            "SELECT n.id, n.due_text, COALESCE(m.started_at, m.created_at) "
            "FROM note_items n JOIN meetings m ON m.id = n.meeting_id "
            "WHERE n.kind = 'action_item' AND n.due_text IS NOT NULL AND n.due_date IS NULL"
        )
    ).all()
    for note_id, due_text, when in rows:
        due = due_dates.parse(due_text, due_dates.meeting_day(_utc(when)))
        if due is not None:
            conn.execute(
                sa.text("UPDATE note_items SET due_date = :due WHERE id = :id"),
                {"due": due.isoformat(), "id": note_id},
            )


def downgrade() -> None:
    op.execute("UPDATE note_items SET due_date = NULL")


def _utc(value: datetime | str) -> datetime:
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed
