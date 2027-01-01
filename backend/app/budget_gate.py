"""Migration 060's check that the new calculation agrees with the old one.

The two differ on purpose in a few ways (issue #126, section 1). Those rows are
taken out or added by name first, so anything left over is a mistake.
"""

from __future__ import annotations

import logging
from datetime import date
from types import SimpleNamespace

import sqlalchemy as sa

from .budget_figures import EXPENSE_CATEGORIES, TIERS, accounts_from, calculate
from .budget_period import adjacent_period
from .frozen_periods import FIRST_LIVE_PERIOD
from .legacy_budget_figures import LegacyPeriod, api_comparison, user_ids_with_transactions
from .utils import sast_today

logger = logging.getLogger("alembic.budget_gate")  # Shown in the deploy log
ONE_CENT = 0.0151  # each side is rounded to the cent

_ACCOUNTS = sa.table(
    "investec_accounts",
    *(sa.column(name) for name in ("id", "user_id", "account_name", "product_name", "reference_name", "is_primary")),
)
_WAITING = sa.table("bank_transactions", sa.column("id"), sa.column("user_id"), sa.column("waiting_for_cover", sa.Boolean))


class FiguresDiffer(RuntimeError):
    """Stops the migration, leaving the database as it was."""


def live_periods(conn, user_id: int, today: date):
    current = FIRST_LIVE_PERIOD
    while True:
        period = LegacyPeriod(conn, user_id, *current)
        if current != FIRST_LIVE_PERIOD and period.from_date > today:
            return
        yield period
        current = adjacent_period(*current, 1)


def new_figures(period: LegacyPeriod, accounts, live_from: date, waiting: set[int]) -> dict:
    for txn in period.transactions:
        txn.waiting_for_cover = txn.id in waiting
    return calculate(
        period.transactions,
        period.links,
        period.splits,
        period.lines,
        accounts,
        linked={link.debit_transaction_id: link.debit for link in period.links if link.debit},
        live_from=live_from,
    )


def check_live_periods(conn, today: date | None = None) -> int:
    """Compare every live period for every user. Returns how many were checked."""
    checked = 0
    for user_id in user_ids_with_transactions(conn):
        rows = [SimpleNamespace(**r._mapping) for r in conn.execute(sa.select(_ACCOUNTS).where(_ACCOUNTS.c.user_id == user_id))]
        accounts = accounts_from(rows)
        waiting = {
            r[0] for r in conn.execute(sa.select(_WAITING.c.id).where(_WAITING.c.user_id == user_id, _WAITING.c.waiting_for_cover))
        }
        live_from = None
        for period in live_periods(conn, user_id, today or sast_today()):
            live_from = live_from or period.from_date
            problem = compare(period, new_figures(period, accounts, live_from, waiting), accounts, waiting)
            if problem:
                raise FiguresDiffer(f"User {user_id}, {period.year}-{period.month:02d}: {problem}")
            checked += 1
    return checked


def compare(period: LegacyPeriod, new: dict, accounts, waiting: set[int]) -> str | None:
    """The first unexpected difference, or None."""
    kept, newly_counted = [], 0.0
    covered: dict[int, float] = {}
    for link in period.links:
        covered[link.debit_transaction_id] = covered.get(link.debit_transaction_id, 0.0) + link.amount
    for txn in period.transactions:
        if txn.transaction_type != "DEBIT" or txn.id in waiting:
            continue
        from_daily = txn.account_id in accounts.daily
        if txn.account_id in accounts.loans or not (from_daily or txn.category == "loan_repayment"):
            if txn.category != "transfers":
                logger.info("No longer spending: #%s on account %s", txn.id, txn.account_id)
            continue
        kept.append(txn)
        # The old API skipped a debit filed under an income category.
        known = txn.category in (None, "", "uncategorized", "transfers", *EXPENSE_CATEGORIES)
        if not known and not period.splits.get(txn.id):
            logger.info("Now counted as uncategorized spending: #%s (%s)", txn.id, txn.category)
            newly_counted += max(0.0, abs(txn.amount or 0.0) - covered.get(txn.id, 0.0))

    old = api_comparison(period, transactions=kept, lines=period.lines, use_funding=False)
    if not old["rows"] and not new["rows"]:
        return None
    old_rows = {row["category_key"]: row for row in old["rows"]}
    new_rows = {row["category_key"]: row for row in new["rows"]}
    for key in sorted(old_rows.keys() | new_rows.keys()):
        for figure in ("budgeted", "actual"):
            before = old_rows.get(key, {}).get(figure, 0.0)
            if key == "uncategorized" and figure == "actual":
                before += newly_counted
            after = new_rows.get(key, {}).get(figure, 0.0)
            if abs(before - after) > ONE_CENT:
                return f"{key} {figure} was {before:.2f}, now {after:.2f}"
    for tier in TIERS:
        for name in ("budgeted", "spent"):
            before, after = old["tiers"][tier][name], new["tiers"][tier][name]
            if name == "spent" and tier == "disposable":
                before += newly_counted
            if abs(before - after) > ONE_CENT:
                return f"{tier} {name} was {before:.2f}, now {after:.2f}"
    return None
