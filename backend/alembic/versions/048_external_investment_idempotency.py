"""idempotency cache for external Sheets investment trades

Revision ID: 048_external_investment_idempotency
Revises: 047_sheets_account_cash
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "048_external_investment_idempotency"
down_revision: str | None = "047_sheets_account_cash"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "external_investment_idempotency",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(), nullable=False),
        sa.Column("request_hash", sa.String(), nullable=False),
        sa.Column("response_json", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id",
            "idempotency_key",
            name="uq_external_investment_idempotency_user_key",
        ),
    )
    op.create_index(
        "ix_external_investment_idempotency_user_id",
        "external_investment_idempotency",
        ["user_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_external_investment_idempotency_user_id",
        table_name="external_investment_idempotency",
    )
    op.drop_table("external_investment_idempotency")
