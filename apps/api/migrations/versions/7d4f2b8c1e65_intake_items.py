"""intake items for real sample onboarding

Revision ID: 7d4f2b8c1e65
Revises: 5b7c1e9a2d43
Create Date: 2026-12-19 23:20:00.000000

真实样本接入清单：五项资料逐项登记提供状态、脱敏确认、授权范围与确认人；
未脱敏或未授权时上传接口拒绝。
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "7d4f2b8c1e65"
down_revision = "5b7c1e9a2d43"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "intake_items",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("enterprise_id", sa.String(length=32), sa.ForeignKey("enterprises.id"), nullable=False),
        sa.Column("item_key", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="missing"),
        sa.Column("desensitized", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("authorization_scope", sa.String(length=20), nullable=False, server_default="none"),
        sa.Column("confirmed_by", sa.String(length=80), nullable=False, server_default=""),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_intake_items_enterprise_id", "intake_items", ["enterprise_id"])
    op.create_index("ix_intake_items_item_key", "intake_items", ["item_key"])


def downgrade() -> None:
    op.drop_index("ix_intake_items_item_key", table_name="intake_items")
    op.drop_index("ix_intake_items_enterprise_id", table_name="intake_items")
    op.drop_table("intake_items")
