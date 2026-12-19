"""agent run kind and chain id

Revision ID: 5b7c1e9a2d43
Revises: 3e8b6c1a94d2
Create Date: 2026-12-19 22:40:00.000000

运行性质（chain/smoke/guard/retry/test/unknown）与链路批次号：
只有 chain 且整条链路八单元全成功，才计入“合格完整链路”评估门槛。
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "5b7c1e9a2d43"
down_revision = "3e8b6c1a94d2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "agent_runs",
        sa.Column("run_kind", sa.String(length=20), nullable=False, server_default="unknown"),
    )
    op.add_column(
        "agent_runs",
        sa.Column("chain_id", sa.String(length=64), nullable=True),
    )
    op.create_index("ix_agent_runs_run_kind", "agent_runs", ["run_kind"])
    op.create_index("ix_agent_runs_chain_id", "agent_runs", ["chain_id"])


def downgrade() -> None:
    op.drop_index("ix_agent_runs_chain_id", table_name="agent_runs")
    op.drop_index("ix_agent_runs_run_kind", table_name="agent_runs")
    op.drop_column("agent_runs", "chain_id")
    op.drop_column("agent_runs", "run_kind")
