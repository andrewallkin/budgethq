"""Shared transaction mutation logic used by the UI router and the external API."""
from fastapi import HTTPException

from . import models
from .transaction_categories import is_valid_category


def _get_owned_transaction(db, user_id, transaction_id):
    txn = (
        db.query(models.BankTransaction)
        .filter(
            models.BankTransaction.id == transaction_id,
            models.BankTransaction.user_id == user_id,
        )
        .first()
    )
    if not txn:
        raise HTTPException(status_code=404, detail="Transaction not found")
    return txn


def set_transaction_category(db, user_id: int, transaction_id: int, category):
    """Set a user-corrected category. Empty string/None means unclassified."""
    txn = _get_owned_transaction(db, user_id, transaction_id)
    if category == "" or category is None:
        txn.category = None
    elif is_valid_category(category):
        txn.category = category
    else:
        raise HTTPException(
            status_code=400,
            detail=(
                "Invalid category. Must be one of the valid BudgetHQ categories "
                "or empty for uncategorized"
            ),
        )
    txn.user_corrected = True
    txn.category_source = "user"
    txn.applied_rule_id = None
    db.commit()
    db.refresh(txn)
    return txn


def set_transaction_hidden(db, user_id: int, transaction_id: int, hidden: bool):
    txn = _get_owned_transaction(db, user_id, transaction_id)
    txn.hidden = bool(hidden)
    db.commit()
    db.refresh(txn)
    return txn


def set_transaction_funding(db, user_id: int, transaction_id: int, manual_account_id, funded_amount=None):
    txn = _get_owned_transaction(db, user_id, transaction_id)
    if txn.transaction_type != "DEBIT":
        raise HTTPException(status_code=400, detail="Only debit transactions can be GoalSave-funded")
    if manual_account_id is None:
        txn.funded_by_manual_account_id = None
        txn.funded_amount = None
    else:
        account = (
            db.query(models.ManualBankAccount)
            .filter(
                models.ManualBankAccount.id == manual_account_id,
                models.ManualBankAccount.user_id == user_id,
            )
            .first()
        )
        if not account:
            raise HTTPException(status_code=404, detail="Manual account not found")
        if getattr(account, "is_archived", False):
            raise HTTPException(status_code=400, detail="Archived manual accounts cannot fund transactions")
        amount = abs(txn.amount or 0.0) if funded_amount is None else abs(float(funded_amount))
        if amount <= 0:
            raise HTTPException(status_code=400, detail="funded_amount must be greater than zero")
        if amount > abs(txn.amount or 0.0) + 0.009:
            raise HTTPException(status_code=400, detail="funded_amount cannot exceed the transaction amount")
        txn.funded_by_manual_account_id = account.id
        txn.funded_amount = amount
    db.commit()
    db.refresh(txn)
    return txn
