"""Investec funding tags and pending hold bank dates

Revision ID: 056_funding_and_hold_dates
Revises: 055_unique_investec_native_uuid
Create Date: 2026-12-25
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "056_funding_and_hold_dates"
down_revision: str | None = "055_unique_investec_native_uuid"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "bank_transactions",
        sa.Column("funded_by_investec_account_id", sa.Integer(), nullable=True),
    )
    op.create_index(
        "ix_bank_transactions_funded_by_investec_account_id",
        "bank_transactions",
        ["funded_by_investec_account_id"],
    )
    op.create_foreign_key(
        "fk_bank_transactions_funded_by_investec_account_id",
        "bank_transactions",
        "investec_accounts",
        ["funded_by_investec_account_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column(
        "pending_transaction_annotations",
        sa.Column("funded_by_investec_account_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "fk_pending_annotations_funded_by_investec_account_id",
        "pending_transaction_annotations",
        "investec_accounts",
        ["funded_by_investec_account_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column(
        "pending_transaction_annotations",
        sa.Column("transaction_date", sa.DateTime(), nullable=True),
    )
    op.add_column(
        "pending_transaction_annotations",
        sa.Column("restored_at", sa.DateTime(), nullable=True),
    )
    op.add_column(
        "transaction_splits",
        sa.Column("funded_by_investec_account_id", sa.Integer(), nullable=True),
    )
    op.create_foreign_key(
        "fk_transaction_splits_funded_by_investec_account_id",
        "transaction_splits",
        "investec_accounts",
        ["funded_by_investec_account_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_transaction_splits_funded_by_investec_account_id",
        "transaction_splits",
        type_="foreignkey",
    )
    op.drop_column("transaction_splits", "funded_by_investec_account_id")
    op.drop_column("pending_transaction_annotations", "restored_at")
    op.drop_column("pending_transaction_annotations", "transaction_date")
    op.drop_constraint(
        "fk_pending_annotations_funded_by_investec_account_id",
        "pending_transaction_annotations",
        type_="foreignkey",
    )
    op.drop_column("pending_transaction_annotations", "funded_by_investec_account_id")
    op.drop_constraint(
        "fk_bank_transactions_funded_by_investec_account_id",
        "bank_transactions",
        type_="foreignkey",
    )
    op.drop_index(
        "ix_bank_transactions_funded_by_investec_account_id",
        table_name="bank_transactions",
    )
    op.drop_column("bank_transactions", "funded_by_investec_account_id")
