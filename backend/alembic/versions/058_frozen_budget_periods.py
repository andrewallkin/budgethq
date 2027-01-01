"""Frozen budget period snapshots

Revision ID: 058_frozen_budget_periods
Revises: 057_budget_line_positions
Create Date: 2027-01-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from app.frozen_periods import capture_frozen_periods
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "058_frozen_budget_periods"
down_revision: str | None = "057_budget_line_positions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Save every period before 2027-01, plus 2027-01 as a comparison baseline.

    `payload` holds what the Budget Analysis page showed. `api_response` keeps
    the API's own answer for audit, because the two disagreed.
    """
    op.create_table(
        "frozen_budget_periods",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("period_end_year", sa.Integer(), nullable=False),
        sa.Column("period_end_month", sa.Integer(), nullable=False),
        sa.Column("is_baseline", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column("api_response", JSONB(), nullable=False),
        sa.Column("captured_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint(
            "user_id", "period_end_year", "period_end_month", name="uq_frozen_budget_periods_user_period"
        ),
    )
    op.create_index("ix_frozen_budget_periods_user_id", "frozen_budget_periods", ["user_id"])
    capture_frozen_periods(op.get_bind())
    op.add_column(
        "bank_transactions",
        sa.Column(
            "possible_duplicate_of_id",
            sa.Integer(),
            sa.ForeignKey("bank_transactions.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("bank_transactions", "possible_duplicate_of_id")
    op.drop_index("ix_frozen_budget_periods_user_id", table_name="frozen_budget_periods")
    op.drop_table("frozen_budget_periods")
