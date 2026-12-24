"""unique investec native uuid per user

Revision ID: 055_unique_investec_native_uuid
Revises: 054_custom_period_dates
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "055_unique_investec_native_uuid"
down_revision: str | None = "054_custom_period_dates"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE bank_transactions
        SET investec_native_uuid = NULL
        WHERE id IN (
            SELECT id FROM (
                SELECT id,
                       ROW_NUMBER() OVER (
                           PARTITION BY user_id, investec_native_uuid
                           ORDER BY id
                       ) AS rn
                FROM bank_transactions
                WHERE investec_native_uuid IS NOT NULL
            ) ranked
            WHERE rn > 1
        )
        """
    )
    op.create_unique_constraint(
        "uq_bank_transactions_user_native_uuid",
        "bank_transactions",
        ["user_id", "investec_native_uuid"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_bank_transactions_user_native_uuid",
        "bank_transactions",
        type_="unique",
    )
