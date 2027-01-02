"""Store display fields when a pending hold is dismissed

Revision ID: 064_pending_held_display
Revises: 063_hidden_reviewed
Create Date: 2027-01-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "064_pending_held_display"
down_revision: str | None = "063_hidden_reviewed"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "pending_transaction_annotations",
        sa.Column("held_description", sa.String(), nullable=True),
    )
    op.add_column(
        "pending_transaction_annotations",
        sa.Column("held_amount", sa.Float(), nullable=True),
    )
    op.add_column(
        "pending_transaction_annotations",
        sa.Column("held_transaction_type", sa.String(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("pending_transaction_annotations", "held_transaction_type")
    op.drop_column("pending_transaction_annotations", "held_amount")
    op.drop_column("pending_transaction_annotations", "held_description")