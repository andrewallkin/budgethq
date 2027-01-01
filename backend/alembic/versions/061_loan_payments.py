"""Account types and loan payments paired by account

Revision ID: 061_loan_payments
Revises: 060_one_budget_calculation
Create Date: 2027-01-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from app.loan_payments_upgrade import REVISION, upgrade_data
from app.money_model_log import revert

revision: str = "061_loan_payments"
down_revision: str | None = "060_one_budget_calculation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("investec_accounts", sa.Column("account_type", sa.String(20), nullable=True))
    op.add_column("manual_bank_accounts", sa.Column("account_type", sa.String(20), nullable=True))
    op.add_column("bank_transactions", sa.Column("receiving_account_id", sa.Integer(), nullable=True))
    op.add_column("bank_transactions", sa.Column("receiving_account_source", sa.String(10), nullable=True))
    op.create_foreign_key(
        "fk_bank_transactions_receiving_account",
        "bank_transactions",
        "investec_accounts",
        ["receiving_account_id"],
        ["id"],
        ondelete="SET NULL",
    )
    upgrade_data(op.get_bind())


def downgrade() -> None:
    revert(op.get_bind(), REVISION)
    op.drop_constraint("fk_bank_transactions_receiving_account", "bank_transactions", type_="foreignkey")
    op.drop_column("bank_transactions", "receiving_account_source")
    op.drop_column("bank_transactions", "receiving_account_id")
    op.drop_column("manual_bank_accounts", "account_type")
    op.drop_column("investec_accounts", "account_type")
