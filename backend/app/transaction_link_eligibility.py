"""Rules for which credits may link to debit expenses (refunds, reimbursements, savings-funded transfers)."""

from __future__ import annotations

import re
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from . import models
from .transaction_categories import EARNINGS_CATEGORIES, OFFSET_CATEGORIES

LINK_TYPES = {"offset", "pass_through"}

_MONTH_NAMES = (
    "JANUARY|FEBRUARY|MARCH|APRIL|MAY|JUNE|JULY|AUGUST|SEPTEMBER|OCTOBER|NOVEMBER|DECEMBER"
)
_MONTH_ABBREV = "JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC"

_ROUTINE_NON_LINKABLE_PATTERNS = (
    re.compile(rf"\b(?:{_MONTH_NAMES})\s+SPENDING\s+TRANSFER\b", re.IGNORECASE),
    re.compile(rf"\b(?:{_MONTH_NAMES})\s+DEBIT\s+ORDERS\s+TRANSFER\b", re.IGNORECASE),
    re.compile(
        rf"\bVF\s+(?:{_MONTH_ABBREV})\s+REPAYMENT\s+EXTRA\s+TRANSFER\b",
        re.IGNORECASE,
    ),
)


def is_routine_non_linkable_transfer_description(description: Optional[str]) -> bool:
    """Monthly funding and VF extra repayments routed through Daily — never link to card spend."""
    text = description or ""
    return any(pattern.search(text) for pattern in _ROUTINE_NON_LINKABLE_PATTERNS)


def is_internal_own_account_transfer(
    db: Session,
    user_id: int,
    credit: models.BankTransaction,
) -> bool:
    """True when this credit is the other leg of a transfer between the user's own accounts."""
    if credit.transaction_type != "CREDIT":
        return False
    if is_routine_non_linkable_transfer_description(credit.description):
        return True
    # Amount/date matching is only for transfer credits. Refunds and
    # reimbursements stay linkable even if an unrelated transfer shares the amount.
    if credit.category != "transfers":
        return False
    if not credit.transaction_date or credit.account_id is None:
        return False
    from datetime import timedelta

    window_start = credit.transaction_date - timedelta(days=2)
    window_end = credit.transaction_date + timedelta(days=2)
    amount = abs(credit.amount or 0.0)
    match = (
        db.query(models.BankTransaction)
        .filter(
            models.BankTransaction.user_id == user_id,
            models.BankTransaction.transaction_type == "DEBIT",
            models.BankTransaction.account_id != credit.account_id,
            models.BankTransaction.transaction_date >= window_start,
            models.BankTransaction.transaction_date <= window_end,
        )
        .all()
    )
    return any(abs(abs(txn.amount or 0.0) - amount) < 0.01 for txn in match)


def is_eligible_savings_funding_transfer(
    credit: models.BankTransaction,
    account: Optional[models.InvestecAccount],
) -> bool:
    # REQ-9: once GoalSave funding exists, new transfer credits are not debit offsets.
    return False


def inferred_link_type(credit: models.BankTransaction) -> str:
    if credit.category in EARNINGS_CATEGORIES:
        return "pass_through"
    return "offset"


def credit_may_pass_through(credit: models.BankTransaction) -> bool:
    return credit.transaction_type == "CREDIT" and credit.category in EARNINGS_CATEGORIES


def credit_may_link_to_debit(
    credit: models.BankTransaction,
    account: Optional[models.InvestecAccount],
    link_type: Optional[str] = None,
) -> bool:
    if credit.transaction_type != "CREDIT":
        return False
    resolved = link_type or "offset"
    if resolved == "pass_through":
        return credit_may_pass_through(credit)
    if credit.category in OFFSET_CATEGORIES:
        return True
    return is_eligible_savings_funding_transfer(credit, account)


def _load_credit_account(
    db: Session,
    user_id: int,
    credit: models.BankTransaction,
) -> Optional[models.InvestecAccount]:
    if not credit.account_id:
        return None
    return (
        db.query(models.InvestecAccount)
        .filter(
            models.InvestecAccount.id == credit.account_id,
            models.InvestecAccount.user_id == user_id,
        )
        .first()
    )


def validate_linkable_credit(
    db: Session,
    user_id: int,
    credit: models.BankTransaction,
    link_type: Optional[str] = None,
) -> str:
    if credit.transaction_type != "CREDIT":
        raise HTTPException(status_code=400, detail="Linked transaction must be a CREDIT")

    inferred = inferred_link_type(credit)
    if link_type is not None:
        if link_type not in LINK_TYPES:
            raise HTTPException(status_code=400, detail="link_type must be 'offset' or 'pass_through'")
        if link_type != inferred:
            raise HTTPException(
                status_code=400,
                detail="link_type does not match the credit category",
            )
    resolved = inferred

    if is_internal_own_account_transfer(db, user_id, credit):
        raise HTTPException(
            status_code=400,
            detail="Internal transfers between your own accounts cannot be linked to expenses",
        )

    account = _load_credit_account(db, user_id, credit)
    if credit_may_link_to_debit(credit, account, resolved):
        return resolved

    if credit.category == "transfers" and is_routine_non_linkable_transfer_description(
        credit.description
    ):
        raise HTTPException(
            status_code=400,
            detail="Routine transfer credits cannot be linked to expenses",
        )
    if credit.category == "transfers":
        raise HTTPException(
            status_code=400,
            detail="Transfer credits cannot be linked to expenses",
        )
    raise HTTPException(
        status_code=400,
        detail="Only refund, reimbursements, or explicit pass-through income credits can be linked to a debit",
    )