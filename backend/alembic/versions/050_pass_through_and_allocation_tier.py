"""add transaction link_type and budget allocation_tier

Revision ID: 050_pass_through_and_allocation_tier
Revises: 049_transaction_occurrence_identity
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "050_pass_through_and_allocation_tier"
down_revision: str | None = "049_transaction_occurrence_identity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "transaction_links",
        sa.Column(
            "link_type",
            sa.String(length=20),
            nullable=False,
            server_default="offset",
        ),
    )
    op.add_column(
        "budget_categories",
        sa.Column(
            "allocation_tier",
            sa.String(length=20),
            nullable=False,
            server_default="disposable",
        ),
    )
    op.execute(
        """
        UPDATE budget_categories
        SET allocation_tier = 'fixed'
        WHERE type = 'savings'
           OR transaction_category IN ('bills', 'subscriptions', 'savings', 'loan_repayment')
        """
    )


def downgrade() -> None:
    op.drop_column("budget_categories", "allocation_tier")
    op.drop_column("transaction_links", "link_type")
