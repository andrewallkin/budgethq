"""Budget line display positions

Revision ID: 057_budget_line_positions
Revises: 056_funding_and_hold_dates
Create Date: 2026-12-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "057_budget_line_positions"
down_revision: str | None = "056_funding_and_hold_dates"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add a per-section display position to every budget line.

    The backfill numbers existing rows by id ascending within each
    (budget_id, type) pair. That matches the order _replace_lines used to
    insert rows in (needs, then wants, then savings, each in array order),
    which is the best record of the order the Budget page showed until now.
    The pre-migration GET had no ORDER BY, so PostgreSQL's heap order made the
    display follow id order in practice; this backfill reproduces that. Rows
    whose order changed through an in-place UPDATE may differ slightly from
    the exact pre-migration display.
    Nothing on screen should move when this migration runs.
    """
    op.add_column("budget_categories", sa.Column("position", sa.Integer(), nullable=True))

    conn = op.get_bind()
    rows = conn.execute(
        sa.text("SELECT id, budget_id, type FROM budget_categories ORDER BY id")
    ).fetchall()
    counters: dict[tuple[int, str], int] = {}
    for row_id, budget_id, line_type in rows:
        key = (budget_id, line_type)
        position = counters.get(key, 0)
        counters[key] = position + 1
        conn.execute(
            sa.text("UPDATE budget_categories SET position = :position WHERE id = :id"),
            {"position": position, "id": row_id},
        )


def downgrade() -> None:
    op.drop_column("budget_categories", "position")
