"""cash balances for Google Sheets investment accounts

Revision ID: 047_sheets_account_cash
Revises: 046_budget_period_plans
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "047_sheets_account_cash"
down_revision: str | None = "046_budget_period_plans"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "investment_portfolios",
        sa.Column("cash_balance", sa.Float(), nullable=False, server_default="0"),
    )
    op.add_column(
        "etf_transactions",
        sa.Column("fees", sa.Float(), nullable=False, server_default="0"),
    )
    op.add_column(
        "etf_transactions",
        sa.Column("proceeds_destination", sa.String(), nullable=True),
    )
    op.create_table(
        "portfolio_cash_movements",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "portfolio_id",
            sa.Integer(),
            sa.ForeignKey("investment_portfolios.id"),
            nullable=False,
        ),
        sa.Column("movement_type", sa.String(), nullable=False),
        sa.Column("amount", sa.Float(), nullable=False, server_default="0"),
        sa.Column("cash_balance_after", sa.Float(), nullable=False, server_default="0"),
        sa.Column("movement_date", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column(
            "etf_transaction_id",
            sa.Integer(),
            sa.ForeignKey("etf_transactions.id"),
            nullable=True,
        ),
        sa.Column(
            "tfsa_deposit_id",
            sa.Integer(),
            sa.ForeignKey("tfsa_deposits.id"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_portfolio_cash_movements_id",
        "portfolio_cash_movements",
        ["id"],
    )
    op.create_index(
        "ix_portfolio_cash_movements_user_id",
        "portfolio_cash_movements",
        ["user_id"],
    )
    op.create_index(
        "ix_portfolio_cash_movements_portfolio_id",
        "portfolio_cash_movements",
        ["portfolio_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_portfolio_cash_movements_portfolio_id", table_name="portfolio_cash_movements")
    op.drop_index("ix_portfolio_cash_movements_user_id", table_name="portfolio_cash_movements")
    op.drop_index("ix_portfolio_cash_movements_id", table_name="portfolio_cash_movements")
    op.drop_table("portfolio_cash_movements")
    op.drop_column("etf_transactions", "proceeds_destination")
    op.drop_column("etf_transactions", "fees")
    op.drop_column("investment_portfolios", "cash_balance")
