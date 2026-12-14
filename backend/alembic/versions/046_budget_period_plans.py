"""attach the live budget to the current period

Revision ID: 046_budget_period_plans
Revises: 045_investec_movements
Create Date: 2026-12-14

The existing budget row and its categories stay. This only records which
period that row belongs to, and copies the start day onto the user.
"""

from collections.abc import Sequence
from datetime import date

import sqlalchemy as sa
from alembic import op

from app.budget_period import get_current_period

revision: str = "046_budget_period_plans"
down_revision: str | None = "045_investec_movements"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("budget_period_start_day", sa.Integer(), nullable=True))
    op.add_column("budgets", sa.Column("period_end_year", sa.Integer(), nullable=True))
    op.add_column("budgets", sa.Column("period_end_month", sa.Integer(), nullable=True))

    conn = op.get_bind()
    conn.execute(
        sa.text(
            """
            UPDATE users AS u
            SET budget_period_start_day = src.budget_period_start_day
            FROM (
                SELECT DISTINCT ON (user_id) user_id, budget_period_start_day
                FROM budgets
                ORDER BY user_id, id
            ) AS src
            WHERE u.id = src.user_id
              AND src.budget_period_start_day IS NOT NULL
            """
        )
    )

    extras = conn.execute(
        sa.text(
            """
            SELECT id
            FROM budgets
            WHERE id NOT IN (SELECT MIN(id) FROM budgets GROUP BY user_id)
            """
        )
    ).fetchall()
    for (extra_id,) in extras:
        conn.execute(
            sa.text(
                """
                UPDATE budget_categories
                SET budget_id = (
                    SELECT MIN(keeper.id)
                    FROM budgets AS keeper
                    WHERE keeper.user_id = (SELECT user_id FROM budgets WHERE id = :extra_id)
                )
                WHERE budget_id = :extra_id
                """
            ),
            {"extra_id": extra_id},
        )
        conn.execute(sa.text("DELETE FROM budgets WHERE id = :extra_id"), {"extra_id": extra_id})

    rows = conn.execute(sa.text("SELECT id, budget_period_start_day FROM budgets")).fetchall()
    today = date.today()
    for row in rows:
        start_day = row.budget_period_start_day or 1
        _, to_date = get_current_period(today, start_day)
        conn.execute(
            sa.text(
                """
                UPDATE budgets
                SET period_end_year = :year, period_end_month = :month
                WHERE id = :budget_id
                """
            ),
            {"year": to_date.year, "month": to_date.month, "budget_id": row.id},
        )

    op.alter_column("budgets", "period_end_year", nullable=False)
    op.alter_column("budgets", "period_end_month", nullable=False)
    op.create_unique_constraint(
        "uq_budgets_user_period",
        "budgets",
        ["user_id", "period_end_year", "period_end_month"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_budgets_user_period", "budgets", type_="unique")
    op.drop_column("budgets", "period_end_month")
    op.drop_column("budgets", "period_end_year")
    op.drop_column("users", "budget_period_start_day")
