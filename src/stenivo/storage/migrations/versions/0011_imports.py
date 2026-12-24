"""Imported recordings: how far each import got (M24, D72).

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-23 16:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "imports",
        sa.Column("meeting_id", sa.String(length=36), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("position_ms", sa.Integer(), nullable=False),
        sa.Column("gain", sa.Float(), nullable=False),
        sa.Column("silence_rms", sa.Float(), nullable=False),
        sa.Column("expected_speakers", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            ["meetings.id"],
            name=op.f("fk_imports_meeting_id_meetings"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("meeting_id", name=op.f("pk_imports")),
    )


def downgrade() -> None:
    op.drop_table("imports")
    # Values the older version can't read. What was transcribed is kept.
    op.execute("UPDATE meetings SET status = 'interrupted' WHERE status = 'importing'")
    op.execute("UPDATE meetings SET mode = 'in_person' WHERE mode = 'imported'")
