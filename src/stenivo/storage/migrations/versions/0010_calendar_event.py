"""Meetings remember the calendar event they were made from (M19, D51).

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-19 10:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("meetings", sa.Column("calendar_event_id", sa.String(length=300), nullable=True))
    op.add_column("meetings", sa.Column("scheduled_start", sa.DateTime(), nullable=True))
    op.add_column("meetings", sa.Column("scheduled_end", sa.DateTime(), nullable=True))
    op.add_column("meetings", sa.Column("join_url", sa.String(length=2000), nullable=True))


def downgrade() -> None:
    # Native DROP COLUMN (SQLite 3.35+), not a batch copy: rebuilding ``meetings``
    # would cascade-delete every meeting's transcript and notes.
    for column in ("join_url", "scheduled_end", "scheduled_start", "calendar_event_id"):
        op.execute(f"ALTER TABLE meetings DROP COLUMN {column}")
