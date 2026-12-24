"""pending annotations, transaction notes, and category provenance

Revision ID: 052_pending_annotations_and_rule_source
Revises: 051_archive_and_goalsave_funding
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "052_pending_annotations_and_rule_source"
down_revision: str | None = "051_archive_and_goalsave_funding"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("bank_transactions", sa.Column("note", sa.String(length=255), nullable=True))
    op.add_column("bank_transactions", sa.Column("applied_rule_id", sa.Integer(), nullable=True))
    op.add_column("bank_transactions", sa.Column("category_source", sa.String(length=10), nullable=True))
    op.create_foreign_key(
        "fk_bank_transactions_applied_rule_id",
        "bank_transactions",
        "categorization_rules",
        ["applied_rule_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("categorization_rules", sa.Column("account_id", sa.Integer(), nullable=True))
    op.add_column("categorization_rules", sa.Column("amount_min", sa.Float(), nullable=True))
    op.add_column("categorization_rules", sa.Column("amount_max", sa.Float(), nullable=True))
    op.add_column(
        "users",
        sa.Column("pending_hold_expiry_days", sa.Integer(), nullable=False, server_default="14"),
    )
    op.create_table(
        "pending_transaction_annotations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("pending_key", sa.String(), nullable=False),
        sa.Column("category", sa.String(), nullable=True),
        sa.Column("funded_by_manual_account_id", sa.Integer(), nullable=True),
        sa.Column("funded_amount", sa.Float(), nullable=True),
        sa.Column("note", sa.String(length=255), nullable=True),
        sa.Column("matched_transaction_id", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("first_seen_at", sa.DateTime(), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(), nullable=True),
        sa.Column("dismissed_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["account_id"], ["investec_accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["funded_by_manual_account_id"], ["manual_bank_accounts.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["matched_transaction_id"], ["bank_transactions.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "pending_key", name="uq_pending_annotations_user_key"),
    )
    op.create_index("ix_pending_transaction_annotations_user_id", "pending_transaction_annotations", ["user_id"])
    op.create_index("ix_pending_transaction_annotations_pending_key", "pending_transaction_annotations", ["pending_key"])


def downgrade() -> None:
    op.drop_index("ix_pending_transaction_annotations_pending_key", table_name="pending_transaction_annotations")
    op.drop_index("ix_pending_transaction_annotations_user_id", table_name="pending_transaction_annotations")
    op.drop_table("pending_transaction_annotations")
    op.drop_column("users", "pending_hold_expiry_days")
    op.drop_column("categorization_rules", "amount_max")
    op.drop_column("categorization_rules", "amount_min")
    op.drop_column("categorization_rules", "account_id")
    op.drop_constraint("fk_bank_transactions_applied_rule_id", "bank_transactions", type_="foreignkey")
    op.drop_column("bank_transactions", "category_source")
    op.drop_column("bank_transactions", "applied_rule_id")
    op.drop_column("bank_transactions", "note")
