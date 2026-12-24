"""archive manual accounts and GoalSave funding on bank transactions

Revision ID: 051_archive_and_goalsave_funding
Revises: 050_pass_through_and_allocation_tier
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "051_archive_and_goalsave_funding"
down_revision: str | None = "050_pass_through_and_allocation_tier"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "manual_bank_accounts",
        sa.Column("is_archived", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column(
        "manual_bank_accounts",
        sa.Column("archived_at", sa.DateTime(), nullable=True),
    )
    op.add_column(
        "bank_transactions",
        sa.Column("funded_by_manual_account_id", sa.Integer(), nullable=True),
    )
    op.create_index(
        "ix_bank_transactions_funded_by_manual_account_id",
        "bank_transactions",
        ["funded_by_manual_account_id"],
    )
    op.create_foreign_key(
        "fk_bank_transactions_funded_by_manual_account_id",
        "bank_transactions",
        "manual_bank_accounts",
        ["funded_by_manual_account_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column(
        "bank_transactions",
        sa.Column("funded_amount", sa.Float(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("bank_transactions", "funded_amount")
    op.drop_constraint(
        "fk_bank_transactions_funded_by_manual_account_id",
        "bank_transactions",
        type_="foreignkey",
    )
    op.drop_index(
        "ix_bank_transactions_funded_by_manual_account_id",
        table_name="bank_transactions",
    )
    op.drop_column("bank_transactions", "funded_by_manual_account_id")
    op.drop_column("manual_bank_accounts", "archived_at")
    op.drop_column("manual_bank_accounts", "is_archived")
