"""Turns savings funding tags into covers. Used once, by migration 059.

The tags name a savings pot, not the payout that arrived from it, so the
credit behind each tag comes from the list agreed in issue #126.
"""

from __future__ import annotations

import logging
from datetime import datetime

import sqlalchemy as sa

from .budget_period import adjacent_period
from .frozen_periods import FIRST_LIVE_PERIOD
from .legacy_budget_figures import (
    LINKS,
    SPLITS,
    TRANSACTIONS,
    LegacyPeriod,
    api_comparison,
    user_ids_with_transactions,
)
from .money_model_log import insert_row, update_row
from .utils import sast_today

logger = logging.getLogger(__name__)
REVISION = "059_covers"
CENT = 0.005

# credit id: {debit id: tagged amount}
AGREED_COVERS = {
    1230: {1240: 483.19},
    1307: {1316: 2299.70},
    1331: {1332: 3700.00},
    1328: {1334: 855.00},
    1355: {1354: 1150.00},
    1346: {1365: 1241.96},
    1369: {1370: 2500.00},
    1482: {1477: 675.00},
}
# #1375 paid for these in full, except #1380. Their tags must add up to the credit.
WEDDING_CREDIT, WEDDING_TOTAL = 1375, 3143.60
WEDDING_DEBITS = (1373, 1374, 1380, *range(1382, 1392), 1430, 1431)

_COVERS = sa.table(
    "transaction_links",
    *(sa.column(column.name, column.type) for column in LINKS.c),
    sa.column("created_at", sa.DateTime),
)
_TXNS = sa.table(
    "bank_transactions",
    sa.column("id", sa.Integer),
    sa.column("note", sa.String),
    sa.column("waiting_for_cover", sa.Boolean),
    sa.column("waiting_for_cover_note", sa.String),
)
_PENDING = sa.table(
    "pending_transaction_annotations",
    sa.column("id", sa.Integer),
    sa.column("status", sa.String),
    sa.column("funded_by_manual_account_id", sa.Integer),
    sa.column("funded_by_investec_account_id", sa.Integer),
    sa.column("waiting_for_cover", sa.Boolean),
    sa.column("waiting_for_cover_note", sa.String),
)
_MANUAL = sa.table("manual_bank_accounts", sa.column("id", sa.Integer), sa.column("name", sa.String))
_INVESTEC = sa.table(
    "investec_accounts",
    sa.column("id", sa.Integer),
    sa.column("account_name", sa.String),
    sa.column("reference_name", sa.String),
)


class ConversionError(RuntimeError):
    """Stops the migration, leaving the database as it was."""


def convert(conn) -> dict[str, int]:
    before = {user_id: _live_figures(conn, user_id) for user_id in user_ids_with_transactions(conn)}
    result = {"covers": 0, "waiting": 0, "left": 0}
    pots = _pot_names(conn)
    transactions = {row.id: row for row in conn.execute(sa.select(TRANSACTIONS))}
    splits: dict[int, list] = {}
    for split in conn.execute(sa.select(SPLITS).order_by(SPLITS.c.id)):
        splits.setdefault(split.transaction_id, []).append(split)
    tags = {
        txn.id: tag for txn in transactions.values() if (tag := _tag(txn, splits.get(txn.id, []), pots)) is not None
    }

    mapping = {debit: (credit, amount) for credit, debits in AGREED_COVERS.items() for debit, amount in debits.items()}
    wedding = {debit: tags[debit][0] for debit in WEDDING_DEBITS if debit in tags}
    if wedding and abs(sum(wedding.values()) - WEDDING_TOTAL) > CENT:
        raise ConversionError(f"The tags paid by #{WEDDING_CREDIT} add up to {sum(wedding.values()):.2f}")
    mapping.update({debit: (WEDDING_CREDIT, amount) for debit, amount in wedding.items()})

    for debit_id, (credit_id, amount) in mapping.items():
        if debit_id not in tags:
            continue
        tagged, pot = tags.pop(debit_id)
        if abs(tagged - amount) > CENT:
            raise ConversionError(f"#{debit_id} is tagged {tagged:.2f}, expected {amount:.2f}")
        _add_cover(conn, transactions.get(credit_id), transactions[debit_id], round(tagged, 2))
        _keep_pot_name(conn, debit_id, pot)
        for split in splits.get(debit_id, []):
            if split.funded_by_manual_account_id or split.funded_by_investec_account_id:
                update_row(
                    conn,
                    REVISION,
                    SPLITS,
                    split.id,
                    {"funded_by_manual_account_id": None, "funded_by_investec_account_id": None},
                )
        result["covers"] += 1

    waiting = set()
    for txn_id, (tagged, pot) in tags.items():
        txn = transactions[txn_id]
        if txn.hidden or txn.transaction_type != "DEBIT":
            continue
        if txn.status != "PENDING":
            if not _is_live(conn, txn):
                logger.warning("Savings tag on #%s has no agreed payout; its period is frozen, so it stays", txn_id)
                result["left"] += 1
                continue
            covered = conn.execute(
                sa.select(sa.func.coalesce(sa.func.sum(LINKS.c.amount), 0.0)).where(
                    LINKS.c.debit_transaction_id == txn_id
                )
            ).scalar()
            if abs(txn.amount or 0.0) - covered - tagged > CENT:
                raise ConversionError(f"#{txn_id} is partly tagged to savings and has no agreed payout")
        # Fully paid from savings with no payout named: keep it out of Spent.
        update_row(conn, REVISION, _TXNS, txn_id, {"waiting_for_cover": True, "waiting_for_cover_note": pot})
        waiting.add(txn_id)
    for row in conn.execute(sa.select(_PENDING).where(_PENDING.c.status == "pending")).all():
        pot = _pot(row, pots)
        if pot:
            update_row(conn, REVISION, _PENDING, row.id, {"waiting_for_cover": True, "waiting_for_cover_note": pot})
    result["waiting"] = len(waiting)

    for user_id, figures in before.items():
        problem = _first_difference(figures, _live_figures(conn, user_id, waiting))
        if problem:
            raise ConversionError(f"Budget figures changed for user {user_id}: {problem}")
    return result


def _pot_names(conn) -> dict[str, dict[int, str]]:
    return {
        "manual": {row.id: row.name for row in conn.execute(sa.select(_MANUAL))},
        "investec": {row.id: row.reference_name or row.account_name for row in conn.execute(sa.select(_INVESTEC))},
    }


def _pot(row, pots) -> str | None:
    if row.funded_by_manual_account_id:
        return (pots["manual"].get(row.funded_by_manual_account_id) or "Savings")[:255]
    if row.funded_by_investec_account_id:
        return (pots["investec"].get(row.funded_by_investec_account_id) or "Savings")[:255]
    return None


def _tag(txn, splits, pots) -> tuple[float, str] | None:
    """The amount paid from savings and the pot it came from."""
    if splits:
        tagged = [(abs(split.amount or 0.0), pot) for split in splits if (pot := _pot(split, pots))]
        if not tagged:
            return None
        names = ", ".join(dict.fromkeys(pot for _, pot in tagged))
        return sum(amount for amount, _ in tagged), names[:255]
    pot = _pot(txn, pots)
    if not pot:
        return None
    gross = abs(txn.amount or 0.0)
    amount = gross if txn.funded_amount is None else min(gross, max(0.0, txn.funded_amount))
    return (amount, pot) if amount > 0 else None


def _add_cover(conn, credit, debit, amount: float) -> None:
    if credit is None or credit.transaction_type != "CREDIT" or credit.user_id != debit.user_id:
        raise ConversionError(f"The payout for #{debit.id} isn't there")
    links = conn.execute(
        sa.select(LINKS).where(
            sa.or_(LINKS.c.credit_transaction_id == credit.id, LINKS.c.debit_transaction_id == debit.id)
        )
    ).all()
    if any(link.credit_transaction_id == credit.id and link.debit_transaction_id == debit.id for link in links):
        raise ConversionError(f"#{credit.id} already covers #{debit.id}; remove the savings tag first")
    for txn, side in ((credit, "credit_transaction_id"), (debit, "debit_transaction_id")):
        used = sum(link.amount for link in links if getattr(link, side) == txn.id)
        if used + amount > abs(txn.amount or 0.0) + CENT:
            raise ConversionError(f"Covering #{debit.id} with #{credit.id} would use more than #{txn.id} is worth")
    insert_row(
        conn,
        REVISION,
        _COVERS,
        {
            "user_id": debit.user_id,
            "debit_transaction_id": debit.id,
            "credit_transaction_id": credit.id,
            "amount": amount,
            "link_type": "offset",
            "created_at": datetime.now(),
        },
    )


def _keep_pot_name(conn, debit_id: int, pot: str) -> None:
    note = conn.execute(sa.select(_TXNS.c.note).where(_TXNS.c.id == debit_id)).scalar()
    if not note:
        update_row(conn, REVISION, _TXNS, debit_id, {"note": f"Paid from {pot}"[:255]})


def _is_live(conn, txn) -> bool:
    if txn.budget_period_override:
        return txn.budget_period_override >= "{}-{:02d}".format(*FIRST_LIVE_PERIOD)
    start = LegacyPeriod(conn, txn.user_id, *FIRST_LIVE_PERIOD).from_date
    return txn.transaction_date is not None and txn.transaction_date.date() >= start


def _live_figures(conn, user_id: int, waiting: set | None = None) -> dict:
    """The comparison for every live period so far. `waiting` is None before the conversion."""
    figures = {}
    current = FIRST_LIVE_PERIOD
    while True:
        period = LegacyPeriod(conn, user_id, *current)
        if current != FIRST_LIVE_PERIOD and period.from_date > sast_today():
            return figures
        transactions = [txn for txn in period.transactions if txn.id not in (waiting or ())]
        answer = api_comparison(period, transactions=transactions, use_funding=waiting is None)
        key = "{}-{:02d}".format(*current)
        for name in ("budgeted", "spent", "remaining"):
            figures[f"{key} {name}"] = answer["totals"][name]
            for tier in ("fixed", "disposable"):
                figures[f"{key} {tier} {name}"] = answer["tiers"][tier][name]
        for row in answer["rows"]:
            figures[f"{key} {row['category_key']}"] = row["actual"]
        current = adjacent_period(*current, 1)


def _first_difference(before: dict, after: dict) -> str | None:
    for key in sorted(before.keys() | after.keys()):
        old, new = before.get(key, 0.0), after.get(key, 0.0)
        if abs(old - new) > CENT:
            return f"{key} went from {old:.2f} to {new:.2f}"
    return None
