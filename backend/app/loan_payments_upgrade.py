"""The agreed plan and rule changes for loan payments. Used once, by migration 061.

Account types start empty, because only the user sets them. Payments are paired
after that, when a type is set and at each sync, so nothing is reclassified here.
"""

from __future__ import annotations

import logging
from datetime import date
from types import SimpleNamespace

import sqlalchemy as sa

from .budget_figures import accounts_from
from .budget_gate import live_periods, new_figures
from .frozen_periods import FIRST_LIVE_PERIOD
from .legacy_budget_figures import user_ids_with_transactions
from .money_model_log import delete_row, update_row
from .utils import sast_today

logger = logging.getLogger("alembic.loan_payments")  # Shown in the deploy log
REVISION = "061_loan_payments"
CENT = 0.011

_INVESTEC = sa.table(
    "investec_accounts", sa.column("id", sa.Integer), sa.column("user_id", sa.Integer), sa.column("is_primary", sa.Boolean)
)
_TXNS = sa.table(
    "bank_transactions",
    sa.column("id", sa.Integer),
    sa.column("user_id", sa.Integer),
    sa.column("amount", sa.Float),
    sa.column("waiting_for_cover", sa.Boolean),
)
_RULES = sa.table(
    "categorization_rules", sa.column("id", sa.Integer), sa.column("user_id", sa.Integer), sa.column("is_active", sa.Boolean)
)
_BUDGETS = sa.table(
    "budgets",
    sa.column("id", sa.Integer),
    sa.column("user_id", sa.Integer),
    sa.column("period_end_year", sa.Integer),
    sa.column("period_end_month", sa.Integer),
)
_LINES = sa.table(
    "budget_categories",
    sa.column("id", sa.Integer),
    sa.column("budget_id", sa.Integer),
    sa.column("type", sa.String),
    sa.column("name", sa.String),
    sa.column("amount", sa.Float),
    sa.column("transaction_category", sa.String),
    sa.column("excluded", sa.Boolean),
    sa.column("allocation_tier", sa.String),
    sa.column("due_day", sa.Integer),
    sa.column("position", sa.Integer),
)

# Andrew's agreed changes name rows by id, so check it really is his data first.
KNOWN_PAYMENT, KNOWN_AMOUNT = 1415, 21000.0
RETIRED_RULE = 78
INTEREST_LINE, INTEREST_AMOUNT = "VF - Interest", 700.0


class UpgradeError(RuntimeError):
    """Stops the migration, leaving the database as it was."""


def upgrade_data(conn, today: date | None = None) -> int:
    """Returns how many budget lines were removed."""
    today = today or sast_today()
    removed = 0
    for user_id in user_ids_with_transactions(conn):
        if not _is_andrew(conn, user_id):
            continue
        before = _figures(conn, user_id, today)
        amounts = _agreed_changes(conn, user_id)
        _check(before, _figures(conn, user_id, today), amounts)
        for period in live_periods(conn, user_id, today):
            if any(line.name == INTEREST_LINE for line in period.lines):
                raise UpgradeError(f"{period.year}-{period.month:02d} still shows the {INTEREST_LINE} line")
        removed += len(amounts)
    return removed


def _is_andrew(conn, user_id: int) -> bool:
    query = sa.select(_TXNS.c.id).where(
        _TXNS.c.id == KNOWN_PAYMENT, _TXNS.c.user_id == user_id, sa.func.abs(_TXNS.c.amount) == KNOWN_AMOUNT
    )
    return conn.execute(query).first() is not None


def _agreed_changes(conn, user_id: int) -> list[float]:
    """Retire rule #78 and remove the VF interest line from 2027-01 onwards."""
    rule = conn.execute(sa.select(_RULES).where(_RULES.c.id == RETIRED_RULE, _RULES.c.user_id == user_id)).first()
    if rule is not None and rule.is_active:
        update_row(conn, REVISION, _RULES, rule.id, {"is_active": False})
    year, month = FIRST_LIVE_PERIOD
    lines = conn.execute(
        sa.select(_LINES.c.id, _LINES.c.amount)
        .join(_BUDGETS, _BUDGETS.c.id == _LINES.c.budget_id)
        .where(
            _BUDGETS.c.user_id == user_id,
            sa.or_(
                _BUDGETS.c.period_end_year > year,
                sa.and_(_BUDGETS.c.period_end_year == year, _BUDGETS.c.period_end_month >= month),
            ),
            _LINES.c.name == INTEREST_LINE,
            _LINES.c.transaction_category == "bills",
            _LINES.c.amount == INTEREST_AMOUNT,
        )
    ).all()
    for line in lines:
        delete_row(conn, REVISION, _LINES, line.id)
    logger.info("Removed %s %s line(s) from 2027-01 onwards", len(lines), INTEREST_LINE)
    return [line.amount for line in lines]


def _figures(conn, user_id: int, today: date) -> dict:
    accounts = accounts_from(
        [SimpleNamespace(**row._mapping) for row in conn.execute(sa.select(_INVESTEC).where(_INVESTEC.c.user_id == user_id))]
    )
    waiting = {
        row[0]
        for row in conn.execute(sa.select(_TXNS.c.id).where(_TXNS.c.user_id == user_id, _TXNS.c.waiting_for_cover.is_(True)))
    }
    result, live_from = {}, None
    for period in live_periods(conn, user_id, today):
        live_from = live_from or period.from_date
        result[period.year, period.month] = new_figures(period, accounts, live_from, waiting)
    return result


def _check(before: dict, after: dict, removed: list[float]) -> None:
    """Spent mustn't move, and Budget may only fall by the line removed."""
    for key, old in before.items():
        new, label = after[key], "{}-{:02d}".format(*key)
        if abs(new["spent"] - old["spent"]) > CENT:
            raise UpgradeError(f"{label}: Spent went from {old['spent']:.2f} to {new['spent']:.2f}")
        cut = old["budget"] - new["budget"]
        if abs(cut) > CENT and not any(abs(cut - amount) < CENT for amount in removed):
            raise UpgradeError(f"{label}: Budget went from {old['budget']:.2f} to {new['budget']:.2f}")
