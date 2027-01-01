"""Check the new budget calculation against the old one

Revision ID: 060_one_budget_calculation
Revises: 059_covers
Create Date: 2027-01-01
"""

from collections.abc import Sequence

from alembic import op
from app.budget_gate import check_live_periods

revision: str = "060_one_budget_calculation"
down_revision: str | None = "059_covers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Changes nothing. Stops the deploy if a live figure differs for an unexplained reason."""
    check_live_periods(op.get_bind())


def downgrade() -> None:
    pass
