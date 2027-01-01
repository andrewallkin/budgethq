"""Pairs the two sides of money moved between the user's own accounts.

Money into a loan account is a loan payment and counts as spending. Money into
any other own account is a transfer and doesn't. The user sets which accounts are loans. Only amounts, dates and accounts
are used, never descriptions. When more than one pairing fits, nothing is chosen.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session

from . import models
from .account_types import LOAN, account_type
from .budget_period import period_key_for, resolve_period_dates
from .frozen_periods import FIRST_LIVE_PERIOD
from .rule_matching import get_matching_rule

logger = logging.getLogger(__name__)
AUTO, USER = "auto", "user"  # receiving_account_source
ACCOUNT_SOURCE = "account"  # category_source for a category set here
MAX_DAYS_APART = 1
# Investec's own labels. A card purchase, fee or interest is never a move between accounts.
NEVER_A_MOVE = {"CardPurchases", "FeesAndInterest"}


def _day(row) -> date | None:
    value = row.posting_date or row.transaction_date
    return value.date() if isinstance(value, datetime) else value


def _cents(row) -> int:
    return round(abs(row.amount or 0.0) * 100)


def _fits(debit, credit) -> bool:
    if debit.account_id == credit.account_id or _day(debit) is None or _day(credit) is None:
        return False
    if debit.receiving_account_source == USER and debit.receiving_account_id != credit.account_id:
        return False
    return abs((_day(debit) - _day(credit)).days) <= MAX_DAYS_APART


def _most_pairs(options: dict[int, set[int]]) -> dict[int, int]:
    """The largest one-to-one pairing, as {debit id: credit id}."""
    taken: dict[int, int] = {}

    def place(debit: int, seen: set[int]) -> bool:
        for credit in sorted(options[debit]):
            if credit not in seen:
                seen.add(credit)
                if credit not in taken or place(taken[credit], seen):
                    taken[credit] = debit
                    return True
        return False

    for debit in sorted(options):
        place(debit, set())
    return {debit: credit for credit, debit in taken.items()}


def pair_moves(rows) -> tuple[dict[int, int], dict[int, set[int]]]:
    """({debit id: credit id} where only one pairing fits, {debit id: possible credit ids} otherwise).

    Normal Savings to Daily to Vehicle Finance on one day has four rows of the same
    amount, but only one way to pair them all, so that isn't ambiguous.
    """
    by_amount: dict[int, tuple[list, list]] = {}
    for row in rows:
        if _cents(row) and row.transaction_category not in NEVER_A_MOVE:
            by_amount.setdefault(_cents(row), ([], []))[row.transaction_type == "CREDIT"].append(row)

    pairs: dict[int, int] = {}
    unclear: dict[int, set[int]] = {}
    for debits, credits in by_amount.values():
        options = {debit.id: {credit.id for credit in credits if _fits(debit, credit)} for debit in debits}
        # The user has already said where these went, so settle them first.
        for debit in debits:
            if debit.receiving_account_source == USER and options[debit.id]:
                credit_id = min(options[debit.id])
                pairs[debit.id] = credit_id
                for others in options.values():
                    others.discard(credit_id)
            if debit.receiving_account_source == USER:
                options[debit.id] = set()
        options = {debit: found for debit, found in options.items() if found}
        best = _most_pairs(options)
        for debit, found in options.items():
            possible = set()
            for credit in found:
                rest = {other: left - {credit} for other, left in options.items() if other != debit}
                if 1 + len(_most_pairs(rest)) == len(best):
                    possible.add(credit)
            without = {other: left for other, left in options.items() if other != debit}
            if len(possible) == 1 and len(_most_pairs(without)) < len(best):
                pairs[debit] = possible.pop()
            elif possible:
                unclear[debit] = possible
    return pairs, unclear


def _user_chose(row) -> bool:
    return bool(row.user_corrected) or row.category_source in ("user", "pending")


def plan_changes(rows, loans: set[int], untyped: set[int], is_live, rule_for=lambda row: None) -> dict[int, dict]:
    """{transaction id: new column values} to record receiving accounts and categories.

    An account without a type isn't a loan. A payment into one still keeps a category
    it already has, so a loan payment doesn't drop out of Spent before the type is set.
    """
    by_id = {row.id: row for row in rows}
    pairs, unclear = pair_moves(rows)
    sources = set(pairs.values())
    unclear_credits = set().union(*unclear.values())
    changes = {}

    def undo_category(row) -> dict:
        if row.category_source != ACCOUNT_SOURCE:
            return {}
        rule = rule_for(row)
        return {
            "category": rule.category if rule else None,
            "category_source": "rule" if rule else None,
            "applied_rule_id": rule.id if rule else None,
        }

    for row in rows:
        if not is_live(row):
            continue
        receiving, source = row.receiving_account_id, row.receiving_account_source
        if row.transaction_type == "CREDIT":
            if row.id in sources:
                values = {} if _user_chose(row) else _set_category(row, "transfers")
            else:
                values = {} if row.id in unclear_credits else undo_category(row)
        else:
            if source != USER and row.id in pairs:
                receiving, source = by_id[pairs[row.id]].account_id, AUTO
            elif source != USER and row.id not in unclear:
                receiving, source = None, None
            values = {"receiving_account_id": receiving, "receiving_account_source": source}
            if receiving in loans:
                # A loan payment is a fact about the accounts, so it wins over any rule or earlier choice.
                values |= _set_category(row, "loan_repayment")
            elif receiving in untyped and row.category and row.category_source != ACCOUNT_SOURCE:
                pass
            elif receiving is not None:
                values |= {} if _user_chose(row) else _set_category(row, "transfers")
            else:
                values |= undo_category(row)
        values = {key: value for key, value in values.items() if getattr(row, key) != value}
        if values:
            changes[row.id] = values
    return changes


def _set_category(row, category: str) -> dict:
    # Already right: keep who set it, so a manual choice still shows as manual.
    if row.category == category:
        return {}
    return {"category": category, "category_source": ACCOUNT_SOURCE, "applied_rule_id": None}


# --- The database --------------------------------------------------------------


def _live_from(db: Session, user) -> date:
    return resolve_period_dates(db, user, *FIRST_LIVE_PERIOD)[0]


def live_check(live_from: date):
    """Whether a row belongs to a period the new rules apply to."""

    def is_live(row) -> bool:
        if row.budget_period_override:
            return row.budget_period_override >= period_key_for(*FIRST_LIVE_PERIOD)
        return row.transaction_date is not None and row.transaction_date.date() >= live_from

    return is_live


def _candidate_rows(db: Session, user_id: int, since: date) -> list[models.BankTransaction]:
    txn = models.BankTransaction
    return (
        db.query(txn)
        .filter(
            txn.user_id == user_id,
            txn.hidden.isnot(True),
            or_(txn.status.is_(None), txn.status != "PENDING"),
            txn.transaction_date >= datetime.combine(since - timedelta(days=7), datetime.min.time()),
        )
        .order_by(txn.id)
        .all()
    )


def classify_moves(db: Session, user) -> int:
    """Update receiving accounts and categories for the live periods. The caller commits."""
    live_from = _live_from(db, user)
    accounts = db.query(models.InvestecAccount).filter(models.InvestecAccount.user_id == user.id).all()
    loans = {account.id for account in accounts if account_type(account) == LOAN}
    untyped = {account.id for account in accounts if account_type(account) is None}
    rules = (
        db.query(models.CategorizationRule)
        .filter(models.CategorizationRule.user_id == user.id, models.CategorizationRule.is_active.is_(True))
        .order_by(models.CategorizationRule.priority.desc())
        .all()
    )

    def rule_for(row):
        return get_matching_rule(
            row.description, row.transaction_type, rules, amount=row.amount, account_id=row.account_id
        )

    rows = _candidate_rows(db, user.id, live_from)
    changes = plan_changes(rows, loans, untyped, live_check(live_from), rule_for)
    for row in rows:
        for column, value in changes.get(row.id, {}).items():
            setattr(row, column, value)
    return len(changes)


def classify_moves_after_sync(db: Session, user) -> None:
    """A problem here must not lose the transactions that were just synced."""
    try:
        with db.begin_nested():
            classify_moves(db, user)
    except Exception:
        logger.exception("Pairing own-account moves failed", extra={"user_id": user.id})


def unclear_moves(db: Session, user, account_id: int, from_date: date, to_date: date) -> list[dict]:
    """Debits on this account that could be paired in more than one way. Never picks one."""
    live_from = _live_from(db, user)
    rows = {row.id: row for row in _candidate_rows(db, user.id, live_from)}
    is_live = live_check(live_from)
    names = {
        account.id: account.reference_name or account.account_name
        for account in db.query(models.InvestecAccount).filter(models.InvestecAccount.user_id == user.id)
    }
    found = []
    for debit_id, credit_ids in sorted(pair_moves(rows.values())[1].items()):
        debit = rows[debit_id]
        if debit.account_id != account_id or not is_live(debit):
            continue
        if not from_date <= debit.transaction_date.date() <= to_date:
            continue
        found.append(
            {
                **_summary(debit),
                "category": debit.category,
                "receiving_account_id": debit.receiving_account_id,
                "candidates": [
                    {
                        **_summary(rows[credit_id]),
                        "account_id": rows[credit_id].account_id,
                        "account_name": names.get(rows[credit_id].account_id),
                    }
                    for credit_id in sorted(credit_ids)
                ],
            }
        )
    return found


def _summary(row) -> dict:
    return {
        "transaction_id": row.id,
        "transaction_date": row.transaction_date.date().isoformat(),
        "transaction_type": row.transaction_type,
        "amount": row.amount,
        "description": row.description,
    }


def set_receiving_account(db: Session, user, transaction_id: int, account_id: int | None, automatic: bool = False):
    """Say which of the user's accounts a debit went to, that it went to none, or let pairing decide."""
    txn = (
        db.query(models.BankTransaction)
        .filter(models.BankTransaction.id == transaction_id, models.BankTransaction.user_id == user.id)
        .first()
    )
    if txn is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    if txn.transaction_type != "DEBIT" or txn.status == "PENDING":
        raise HTTPException(status_code=400, detail="Only posted money out has a receiving account")
    if not live_check(_live_from(db, user))(txn):
        raise HTTPException(status_code=400, detail="This budget period is saved and can't change")
    if account_id is not None:
        account = (
            db.query(models.InvestecAccount)
            .filter(models.InvestecAccount.id == account_id, models.InvestecAccount.user_id == user.id)
            .first()
        )
        if account is None:
            raise HTTPException(status_code=404, detail="Account not found")
        if account.id == txn.account_id:
            raise HTTPException(status_code=400, detail="Money can't move to the account it came from")
    if account_id is not None:
        # Naming an own account also says what the payment is, replacing an earlier category.
        txn.user_corrected = False
        txn.category_source = ACCOUNT_SOURCE
    txn.receiving_account_id = None if automatic else account_id
    txn.receiving_account_source = None if automatic else USER
    db.flush()
    classify_moves(db, user)
    db.commit()
    db.refresh(txn)
    return txn
