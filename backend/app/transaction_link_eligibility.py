"""Rules for which credits may link to debit expenses (refunds, reimbursements, savings-funded transfers)."""

from __future__ import annotations

import re
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from . import models
from .transaction_categories import OFFSET_CATEGORIES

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


def is_eligible_savings_funding_transfer(
    credit: models.BankTransaction,
    account: Optional[models.InvestecAccount],
) -> bool:
    if credit.transaction_type != "CREDIT" or credit.category != "transfers":
        return False
    if not account or not account.is_primary:
        return False
    if is_routine_non_linkable_transfer_description(credit.description):
        return False
    return True


def credit_may_link_to_debit(
    credit: models.BankTransaction,
    account: Optional[models.InvestecAccount],
) -> bool:
    if credit.transaction_type != "CREDIT":
        return False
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
) -> None:
    if credit.transaction_type != "CREDIT":
        raise HTTPException(status_code=400, detail="Linked transaction must be a CREDIT")

    account = _load_credit_account(db, user_id, credit)
    if credit_may_link_to_debit(credit, account):
        return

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
            detail="Only transfer credits on your primary spending account can be linked to expenses",
        )
    raise HTTPException(
        status_code=400,
        detail="Only refund, reimbursements, or eligible savings-funded transfer credits can be linked to a debit",
    )