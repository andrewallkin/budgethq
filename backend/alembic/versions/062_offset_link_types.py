"""Give every cover the offset link type

Revision ID: 062_offset_link_types
Revises: 061_loan_payments
Create Date: 2027-01-01
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from app.money_model_log import revert, update_row

revision: str = "062_offset_link_types"
down_revision: str | None = "061_loan_payments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.offset_link_types")  # Shown in the deploy log

LINKS = sa.table("transaction_links", sa.column("id", sa.Integer), sa.column("link_type", sa.String))


def upgrade() -> None:
    """Only the label changes. Amounts stay, and no live budget figure reads the type."""
    conn = op.get_bind()
    old_types = sa.select(LINKS.c.id).where(LINKS.c.link_type != "offset").order_by(LINKS.c.id)
    link_ids = conn.execute(old_types).scalars().all()
    for link_id in link_ids:
        update_row(conn, revision, LINKS, link_id, {"link_type": "offset"})
    logger.info("Set link_type to offset on %s cover(s): %s", len(link_ids), link_ids)


def downgrade() -> None:
    revert(op.get_bind(), revision)
