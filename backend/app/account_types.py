"""What kind of account this is: day-to-day, savings or a loan."""

import re

from fastapi import HTTPException

TRANSACTIONAL, SAVINGS, LOAN = "transactional", "savings", "loan"
ACCOUNT_TYPES = (TRANSACTIONAL, SAVINGS, LOAN)
_LOAN_WORDS = re.compile(r"\b(loan|finance|instalment|installment|credit)\b", re.IGNORECASE)


def guess_account_type(*names: str | None, is_primary: bool = False) -> str:
    """A starting point only, from the bank's own product and account names. The user can change it."""
    if is_primary:
        return TRANSACTIONAL
    return LOAN if _LOAN_WORDS.search(" ".join(name for name in names if name)) else SAVINGS


def account_type(account) -> str:
    """The stored type. An account nobody has classified yet gets the starting guess."""
    return getattr(account, "account_type", None) or guess_account_type(
        account.product_name, account.account_name, account.reference_name, is_primary=bool(account.is_primary)
    )


def manual_account_type(account) -> str:
    return getattr(account, "account_type", None) or guess_account_type(account.name)


def validated(value: str) -> str:
    if value not in ACCOUNT_TYPES:
        raise HTTPException(status_code=400, detail=f"account_type must be one of: {', '.join(ACCOUNT_TYPES)}")
    return value


def set_investec_account_type(db, user, account, value: str) -> None:
    """Change the type and update the live payments that depend on it. The caller commits."""
    from .own_account_moves import classify_moves

    if account.is_primary and validated(value) != TRANSACTIONAL:
        raise HTTPException(status_code=400, detail="Your primary account is always transactional")
    account.account_type = validated(value)
    db.flush()
    classify_moves(db, user)
