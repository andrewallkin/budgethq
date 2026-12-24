"""custom budget period dates and per-transaction period override

Revision ID: 054_custom_period_dates
Revises: 053_transaction_splits
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "054_custom_period_dates"
down_revision: str | None = "053_transaction_splits"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("budgets", sa.Column("period_start_date", sa.Date(), nullable=True))
    op.add_column("budgets", sa.Column("period_end_date", sa.Date(), nullable=True))
    op.add_column("bank_transactions", sa.Column("budget_period_override", sa.String(length=7), nullable=True))
    op.create_index(
        "ix_bank_transactions_budget_period_override",
        "bank_transactions",
        ["budget_period_override"],
    )
    op.add_column("budget_categories", sa.Column("due_day", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("budget_categories", "due_day")
    op.drop_index("ix_bank_transactions_budget_period_override", table_name="bank_transactions")
    op.drop_column("bank_transactions", "budget_period_override")
    op.drop_column("budgets", "period_end_date")
    op.drop_column("budgets", "period_start_date")
