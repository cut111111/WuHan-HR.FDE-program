"""agent run model metrics (effort / finish_reason / usage / quoting)

Revision ID: 7c1a4d2e9b30
Revises: eb9774fcf19e
Create Date: 2026-12-19 18:05:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "7c1a4d2e9b30"
down_revision = "eb9774fcf19e"
branch_labels = None
depends_on = None


NEW_COLUMNS = (
    ("reasoning_effort", sa.String(length=20), ""),
    ("max_completion_tokens", sa.Integer(), "0"),
    ("finish_reason", sa.String(length=40), ""),
    ("duration_ms", sa.Integer(), "0"),
    ("dropped_quote_count", sa.Integer(), "0"),
    ("pending_evidence_count", sa.Integer(), "0"),
    ("retry_count", sa.Integer(), "0"),
)


def upgrade() -> None:
    for name, type_, default in NEW_COLUMNS:
        op.add_column(
            "agent_runs",
            sa.Column(name, type_, nullable=False, server_default=default),
        )
        op.alter_column("agent_runs", name, server_default=None)

    op.add_column("agent_runs", sa.Column("usage", sa.JSON(), nullable=True))
    op.execute("UPDATE agent_runs SET usage = '{}'::json WHERE usage IS NULL")
    op.alter_column("agent_runs", "usage", nullable=False)

    op.add_column("agent_runs", sa.Column("quote_hit_rate", sa.Float(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_runs", "quote_hit_rate")
    op.drop_column("agent_runs", "usage")
    for name, _type, _default in reversed(NEW_COLUMNS):
        op.drop_column("agent_runs", name)
