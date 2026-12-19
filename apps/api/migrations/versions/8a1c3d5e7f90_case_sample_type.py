"""case card sample type

Revision ID: 8a1c3d5e7f90
Revises: 7d4f2b8c1e65
Create Date: 2026-12-20 10:10:00.000000

案例卡增加 sample_type（real/synthetic/structural/unknown）：
合成与结构样本不得进入 A6「可引用案例」，生成层过滤 + 导出门禁双拦。
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "8a1c3d5e7f90"
down_revision = "7d4f2b8c1e65"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "case_cards",
        sa.Column("sample_type", sa.String(length=20), nullable=False, server_default="unknown"),
    )


def downgrade() -> None:
    op.drop_column("case_cards", "sample_type")
