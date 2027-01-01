"""What kind of account this is: day-to-day, savings or a loan. Only the user decides; it is never guessed."""

from fastapi import HTTPException

from . import models

TRANSACTIONAL, SAVINGS, LOAN = "transactional", "savings", "loan"
ACCOUNT_TYPES = (TRANSACTIONAL, SAVINGS, LOAN)


def account_type(account) -> str | None:
    """The type the user set, or None. Migration 060 runs before the column exists."""
    return getattr(account, "account_type", None)


def validated(value: str) -> str:
    if value not in ACCOUNT_TYPES:
        raise HTTPException(status_code=400, detail=f"account_type must be one of: {', '.join(ACCOUNT_TYPES)}")
    return value


def check_primary_type(value: str | None) -> None:
    if value not in (None, TRANSACTIONAL):
        raise HTTPException(status_code=400, detail="Your primary account can only be transactional")


def set_investec_account_type(db, user, account, value: str) -> None:
    """Change the type and update the live payments that depend on it. The caller commits."""
    from .own_account_moves import classify_moves

    validated(value)
    if account.is_primary:
        check_primary_type(value)
    account.account_type = value
    db.flush()
    classify_moves(db, user)


def accounts_without_type(db, user_id: int) -> list[dict]:
    """Every account in use that still needs a type."""
    investec, manual = models.InvestecAccount, models.ManualBankAccount
    linked = db.query(investec).filter(
        investec.user_id == user_id, investec.is_active.isnot(False), investec.account_type.is_(None)
    )
    tracked = db.query(manual).filter(
        manual.user_id == user_id, manual.is_archived.isnot(True), manual.account_type.is_(None)
    )
    return [
        {"source": "investec", "account_id": row.id, "account_name": row.reference_name or row.account_name}
        for row in linked.order_by(investec.id)
    ] + [{"source": "manual", "account_id": row.id, "account_name": row.name} for row in tracked.order_by(manual.id)]
