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


def clear_duplicate_warning(db, user_id: int, transaction_id: int):
    txn = _get_owned_transaction(db, user_id, transaction_id)
    txn.possible_duplicate_of_id = None
    db.commit()
    db.refresh(txn)
    return txn


def open_duplicate_warning(txn, hidden_ids: set[int]) -> int | None:
    """The other copy's id, while both copies are still visible."""
    other = getattr(txn, "possible_duplicate_of_id", None)
    if other is None or txn.hidden or other in hidden_ids:
        return None
    return other


def hidden_duplicate_ids(db, transactions) -> set[int]:
    ids = {txn.possible_duplicate_of_id for txn in transactions if getattr(txn, "possible_duplicate_of_id", None)}
    if not ids:
        return set()
    rows = db.query(models.BankTransaction.id).filter(
        models.BankTransaction.id.in_(ids), models.BankTransaction.hidden.is_(True)
    )
    return {row[0] for row in rows}


def _linked_total_for_debit(db, debit_id: int) -> float:
    rows = (
        db.query(models.TransactionLink)
        .filter(models.TransactionLink.debit_transaction_id == debit_id)
        .with_entities(models.TransactionLink.amount)
        .all()
    )
    return sum(row[0] for row in rows)


def _validate_manual_funding_account(db, user_id: int, manual_account_id: int):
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
    return account


def _validate_investec_funding_account(db, user_id: int, investec_account_id: int):
    account = (
        db.query(models.InvestecAccount)
        .filter(
            models.InvestecAccount.id == investec_account_id,
            models.InvestecAccount.user_id == user_id,
        )
        .first()
    )
    if not account:
        raise HTTPException(status_code=404, detail="Investec account not found")
    if getattr(account, "is_primary", False):
        raise HTTPException(
            status_code=400,
            detail="The primary spending account cannot fund transactions",
        )
    return account


def set_transaction_funding(
    db,
    user_id: int,
    transaction_id: int,
    manual_account_id=None,
    funded_amount=None,
    investec_account_id=None,
):
    txn = _get_owned_transaction(db, user_id, transaction_id)
    if txn.transaction_type != "DEBIT":
        raise HTTPException(status_code=400, detail="Only debit transactions can be GoalSave-funded")
    if manual_account_id is not None and investec_account_id is not None:
        raise HTTPException(
            status_code=400,
            detail="Pass either manual_account_id or investec_account_id, not both",
        )
    if manual_account_id is None and investec_account_id is None:
        txn.funded_by_manual_account_id = None
        txn.funded_by_investec_account_id = None
        txn.funded_amount = None
    else:
        if manual_account_id is not None:
            account = _validate_manual_funding_account(db, user_id, manual_account_id)
            txn.funded_by_manual_account_id = account.id
            txn.funded_by_investec_account_id = None
        else:
            account = _validate_investec_funding_account(db, user_id, investec_account_id)
            txn.funded_by_investec_account_id = account.id
            txn.funded_by_manual_account_id = None
        linked_total = _linked_total_for_debit(db, txn.id)
        max_fundable = max(0.0, abs(txn.amount or 0.0) - linked_total)
        amount = max_fundable if funded_amount is None else abs(float(funded_amount))
        if amount <= 0:
            raise HTTPException(status_code=400, detail="funded_amount must be greater than zero")
        if amount > max_fundable + 0.009:
            raise HTTPException(
                status_code=400,
                detail="funded_amount cannot exceed the debit amount remaining after linked offsets",
            )
        txn.funded_amount = amount
    db.commit()
    db.refresh(txn)
    return txn
