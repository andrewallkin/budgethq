"""Covers and waiting for cover

Revision ID: 059_covers
Revises: 058_frozen_budget_periods
Create Date: 2027-01-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from app.funding_to_covers import REVISION, convert
from app.money_model_log import revert
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "059_covers"
down_revision: str | None = "058_frozen_budget_periods"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("bank_transactions", "pending_transaction_annotations")


def upgrade() -> None:
    """Turn savings tags into covers. Stops if any live budget figure would change."""
    op.create_table(
        "money_model_changes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("revision", sa.String(40), nullable=False),
        sa.Column("table_name", sa.String(64), nullable=False),
        sa.Column("row_id", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(10), nullable=False),
        sa.Column("old_values", JSONB(), nullable=True),
    )
    op.create_index("ix_money_model_changes_revision", "money_model_changes", ["revision"])
    for table in TABLES:
        op.add_column(table, sa.Column("waiting_for_cover", sa.Boolean(), nullable=False, server_default="false"))
        op.add_column(table, sa.Column("waiting_for_cover_note", sa.String(255), nullable=True))
    convert(op.get_bind())


def downgrade() -> None:
    revert(op.get_bind(), REVISION)
    for table in TABLES:
        op.drop_column(table, "waiting_for_cover_note")
        op.drop_column(table, "waiting_for_cover")
    op.drop_index("ix_money_model_changes_revision", table_name="money_model_changes")
    op.drop_table("money_model_changes")
