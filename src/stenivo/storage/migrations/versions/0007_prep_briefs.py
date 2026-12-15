"""Prep briefs, one per meeting (M16, D40).

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-13 10:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "prep_briefs",
        sa.Column("meeting_id", sa.String(length=36), nullable=False),
        sa.Column("excluded_ids_json", sa.JSON(), nullable=False),
        sa.Column("points_json", sa.JSON(), nullable=True),
        sa.Column("agenda_json", sa.JSON(), nullable=True),
        sa.Column("removed", sa.Integer(), nullable=False),
        sa.Column("related_ids_json", sa.JSON(), nullable=True),
        sa.Column("model", sa.String(length=100), nullable=True),
        sa.Column("prompt_version", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["meeting_id"],
            ["meetings.id"],
            name=op.f("fk_prep_briefs_meeting_id_meetings"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("meeting_id", name=op.f("pk_prep_briefs")),
    )


def downgrade() -> None:
    op.drop_table("prep_briefs")
