"""Moves existing data onto account types and paired loan payments. Used once, by migration 061."""

from __future__ import annotations

import logging
from datetime import date

import sqlalchemy as sa

from .account_types import LOAN, guess_account_type
from .budget_figures import accounts_from, net_spending
from .budget_gate import live_periods, new_figures
from .frozen_periods import FIRST_LIVE_PERIOD
from .legacy_budget_figures import LegacyPeriod, user_ids_with_transactions
from .money_model_log import delete_row, update_row
from .own_account_moves import live_check, plan_changes

logger = logging.getLogger("alembic.loan_payments")  # Shown in the deploy log
REVISION = "061_loan_payments"
CENT = 0.011

_INVESTEC = sa.table(
    "investec_accounts",
    sa.column("id", sa.Integer),
    sa.column("user_id", sa.Integer),
    sa.column("account_name", sa.String),
    sa.column("product_name", sa.String),
    sa.column("reference_name", sa.String),
    sa.column("is_primary", sa.Boolean),
    sa.column("account_type", sa.String),
)
_MANUAL = sa.table(
    "manual_bank_accounts", sa.column("id", sa.Integer), sa.column("name", sa.String), sa.column("account_type", sa.String)
)
_TXNS = sa.table(
    "bank_transactions",
    sa.column("id", sa.Integer),
    sa.column("user_id", sa.Integer),
    sa.column("account_id", sa.Integer),
    sa.column("transaction_type", sa.String),
    sa.column("transaction_category", sa.String),
    sa.column("status", sa.String),
    sa.column("amount", sa.Float),
    sa.column("transaction_date", sa.DateTime),
    sa.column("posting_date", sa.DateTime),
    sa.column("category", sa.String),
    sa.column("category_source", sa.String),
    sa.column("applied_rule_id", sa.Integer),
    sa.column("user_corrected", sa.Boolean),
    sa.column("hidden", sa.Boolean),
    sa.column("budget_period_override", sa.String),
    sa.column("waiting_for_cover", sa.Boolean),
    sa.column("receiving_account_id", sa.Integer),
    sa.column("receiving_account_source", sa.String),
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


def upgrade_data(conn, today: date | None = None) -> dict[str, int]:
    today = today or date.today()
    _store_account_types(conn)
    done = {"transactions": 0, "lines": 0}
    for user_id in user_ids_with_transactions(conn):
        accounts = [row for row in conn.execute(sa.select(_INVESTEC).where(_INVESTEC.c.user_id == user_id))]
        groups = accounts_from(accounts)
        before = _figures(conn, user_id, groups, today)
        changes = _classify(conn, user_id, {row.id for row in accounts if row.account_type == LOAN})
        removed = _agreed_changes(conn, user_id)
        after = _figures(conn, user_id, groups, today)
        _check(before, after, changes, removed)
        done["transactions"] += len(changes)
        done["lines"] += len(removed)
    return done


def _store_account_types(conn) -> None:
    for row in conn.execute(sa.select(_INVESTEC)).all():
        kind = guess_account_type(row.product_name, row.account_name, row.reference_name, is_primary=bool(row.is_primary))
        conn.execute(sa.update(_INVESTEC).where(_INVESTEC.c.id == row.id).values(account_type=kind))
    for row in conn.execute(sa.select(_MANUAL)).all():
        conn.execute(sa.update(_MANUAL).where(_MANUAL.c.id == row.id).values(account_type=guess_account_type(row.name)))


def _classify(conn, user_id: int, loans: set[int]) -> set[int]:
    rows = conn.execute(
        sa.select(_TXNS)
        .where(
            _TXNS.c.user_id == user_id,
            _TXNS.c.hidden.isnot(True),
            sa.or_(_TXNS.c.status.is_(None), _TXNS.c.status != "PENDING"),
        )
        .order_by(_TXNS.c.id)
    ).all()
    live_from = LegacyPeriod(conn, user_id, *FIRST_LIVE_PERIOD).from_date
    changes = plan_changes(rows, loans, live_check(live_from))
    old = {row.id: row.category for row in rows}
    for txn_id, values in changes.items():
        update_row(conn, REVISION, _TXNS, txn_id, values)
        if "category" in values:
            logger.info("#%s: %s is now %s", txn_id, old[txn_id], values["category"])
    return set(changes)


def _agreed_changes(conn, user_id: int) -> list[float]:
    """Retire rule #78 and remove the VF interest line from 2027-01 onwards."""
    known = conn.execute(
        sa.select(_TXNS.c.id).where(
            _TXNS.c.id == KNOWN_PAYMENT, _TXNS.c.user_id == user_id, sa.func.abs(_TXNS.c.amount) == KNOWN_AMOUNT
        )
    ).first()
    if known is None:
        return []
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
    if not lines:
        logger.warning("No %s line of R%.0f found from 2027-01", INTEREST_LINE, INTEREST_AMOUNT)
    for line in lines:
        delete_row(conn, REVISION, _LINES, line.id)
    return [line.amount for line in lines]


def _figures(conn, user_id: int, accounts, today: date) -> dict:
    """Totals for each live period, and what each debit adds to Spent."""
    waiting = {
        row[0]
        for row in conn.execute(sa.select(_TXNS.c.id).where(_TXNS.c.user_id == user_id, _TXNS.c.waiting_for_cover.is_(True)))
    }
    result, live_from = {}, None
    for period in live_periods(conn, user_id, today):
        live_from = live_from or period.from_date
        figures = new_figures(period, accounts, live_from, waiting)
        covered: dict[int, float] = {}
        for link in period.links:
            covered[link.debit_transaction_id] = covered.get(link.debit_transaction_id, 0.0) + link.amount
        spending = {
            txn.id: sum(net_spending(txn, period.splits.get(txn.id), covered.get(txn.id, 0.0), accounts).values())
            for txn in period.transactions
            if txn.id not in waiting
        }
        result[period.year, period.month] = (figures, spending)
    return result


def _check(before: dict, after: dict, changes: set[int], removed: list[float]) -> None:
    """Spent may only move by the payments reclassified here, and Budget by the line removed."""
    for key, (old, old_spending) in before.items():
        new, new_spending = after[key]
        label = "{}-{:02d}".format(*key)
        moved = 0.0
        for txn_id, amount in new_spending.items():
            difference = amount - old_spending.get(txn_id, 0.0)
            if abs(difference) < CENT:
                continue
            if txn_id not in changes:
                raise UpgradeError(f"{label}: #{txn_id} changed Spent without being reclassified")
            logger.info("%s: #%s changes Spent by R%.2f", label, txn_id, difference)
            moved += difference
        if abs(new["spent"] - old["spent"] - moved) > CENT:
            raise UpgradeError(f"{label}: Spent went from {old['spent']:.2f} to {new['spent']:.2f}, expected {moved:+.2f}")
        cut = old["budget"] - new["budget"]
        if abs(cut) > CENT and not any(abs(cut - amount) < CENT for amount in removed):
            raise UpgradeError(f"{label}: Budget went from {old['budget']:.2f} to {new['budget']:.2f}")
