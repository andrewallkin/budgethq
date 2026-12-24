"""add investec native uuid, posted order, and occurrence index

Revision ID: 049_transaction_occurrence_identity
Revises: 048_external_investment_idempotency
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "049_transaction_occurrence_identity"
down_revision: str | None = "048_external_investment_idempotency"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "bank_transactions",
        sa.Column("investec_native_uuid", sa.String(), nullable=True),
    )
    op.create_index(
        "ix_bank_transactions_investec_native_uuid",
        "bank_transactions",
        ["investec_native_uuid"],
    )
    op.add_column(
        "bank_transactions",
        sa.Column("investec_posted_order", sa.Integer(), nullable=True),
    )
    op.add_column(
        "bank_transactions",
        sa.Column(
            "occurrence_index",
            sa.Integer(),
            nullable=False,
            server_default="1",
        ),
    )


def downgrade() -> None:
    op.drop_column("bank_transactions", "occurrence_index")
    op.drop_column("bank_transactions", "investec_posted_order")
    op.drop_index(
        "ix_bank_transactions_investec_native_uuid",
        table_name="bank_transactions",
    )
    op.drop_column("bank_transactions", "investec_native_uuid")
