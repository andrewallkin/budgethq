"""Hidden transaction review timestamp

Revision ID: 063_hidden_reviewed
Revises: 062_offset_link_types
Create Date: 2027-01-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "063_hidden_reviewed"
down_revision: str | None = "062_offset_link_types"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "bank_transactions",
        sa.Column("hidden_reviewed_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("bank_transactions", "hidden_reviewed_at")