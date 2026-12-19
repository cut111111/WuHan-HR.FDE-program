"""manual review note + ranking weight versions

Revision ID: 3e8b6c1a94d2
Revises: 7c1a4d2e9b30
Create Date: 2026-12-19 21:20:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "3e8b6c1a94d2"
down_revision = "7c1a4d2e9b30"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "agent_runs",
        sa.Column("manual_review_note", sa.Text(), nullable=False, server_default=""),
    )
    op.alter_column("agent_runs", "manual_review_note", server_default=None)

    op.create_table(
        "ranking_weight_versions",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("enterprise_id", sa.String(length=32), sa.ForeignKey("enterprises.id"), nullable=False),
        sa.Column("project_id", sa.String(length=32), sa.ForeignKey("projects.id"), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("weights", sa.JSON(), nullable=False),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_ranking_weight_versions_enterprise_id", "ranking_weight_versions", ["enterprise_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_ranking_weight_versions_enterprise_id", table_name="ranking_weight_versions")
    op.drop_table("ranking_weight_versions")
    op.drop_column("agent_runs", "manual_review_note")
