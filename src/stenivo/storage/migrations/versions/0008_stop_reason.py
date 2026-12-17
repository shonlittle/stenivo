"""Meetings remember how recording ended (M17, D48).

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-16 10:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("meetings", sa.Column("stop_reason", sa.String(length=16), nullable=True))
    op.add_column("meetings", sa.Column("last_speech_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    # Native DROP COLUMN (SQLite 3.35+), not a batch copy: rebuilding ``meetings``
    # would cascade-delete every meeting's transcript and notes.
    op.execute("ALTER TABLE meetings DROP COLUMN last_speech_at")
    op.execute("ALTER TABLE meetings DROP COLUMN stop_reason")
