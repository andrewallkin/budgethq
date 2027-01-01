"""Shared transaction mutation logic used by the UI router and the external API."""
from fastapi import HTTPException

from . import models
from .transaction_categories import is_valid_category
from .transaction_links import get_links_for_transaction, uncovered_amount
from .transaction_query import daily_account_ids


PENDING_PREFIX = "pending:"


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
    if category == "salary" and txn.transaction_type == "CREDIT" and get_links_for_transaction(db, user_id, txn.id):
        raise HTTPException(
            status_code=400, detail="This money in covers a purchase. Remove the cover before calling it salary"
        )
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


def set_waiting_for_cover(db, user_id: int, transaction_id: int, waiting: bool, note=None, note_given=False):
    """Keep a debit out of Spent until the money that pays for it arrives."""
    txn = _get_owned_transaction(db, user_id, transaction_id)
    if waiting:
        if txn.transaction_type != "DEBIT":
            raise HTTPException(status_code=400, detail="Only money out can wait for cover")
        if txn.account_id not in daily_account_ids(db, user_id):
            raise HTTPException(status_code=400, detail="Only debits in your daily account can wait for cover")
        if uncovered_amount(txn, get_links_for_transaction(db, user_id, txn.id)) <= 0:
            raise HTTPException(status_code=400, detail="This transaction is already fully covered")
    txn.waiting_for_cover = waiting
    if note_given:
        txn.waiting_for_cover_note = clean_waiting_note(note)
    if txn.status == "PENDING" and (txn.investec_uuid or "").startswith(PENDING_PREFIX):
        # The annotation is what carries over to the posted row.
        annotation = (
            db.query(models.PendingTransactionAnnotation)
            .filter(
                models.PendingTransactionAnnotation.user_id == user_id,
                models.PendingTransactionAnnotation.pending_key == txn.investec_uuid[len(PENDING_PREFIX) :],
            )
            .first()
        )
        if annotation is not None:
            annotation.waiting_for_cover = txn.waiting_for_cover
            annotation.waiting_for_cover_note = txn.waiting_for_cover_note
    db.commit()
    db.refresh(txn)
    return txn


def clean_waiting_note(note) -> str | None:
    text = str(note).strip() if note is not None else ""
    if len(text) > 255:
        raise HTTPException(status_code=400, detail="The note can't be longer than 255 characters")
    return text or None


FUNDING_FIELDS = ("funded_by_manual_account_id", "funded_by_investec_account_id", "funded_amount")


def reject_funding_fields(payload: dict) -> None:
    """Savings tags are gone. An explicit null is harmless, so old callers can still send it."""
    if any(payload.get(field) is not None for field in FUNDING_FIELDS):
        raise HTTPException(
            status_code=400,
            detail=(
                "Savings funding tags were replaced. Mark the purchase waiting_for_cover, "
                "then create a transaction link from the payout once it arrives"
            ),
        )
