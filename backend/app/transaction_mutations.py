"""Shared transaction mutation logic used by the UI router and the external API."""
import re

from fastapi import HTTPException

from . import models
from .account_types import LOAN, account_type
from .budget_period import period_key_for, resolve_period_dates
from .frozen_periods import FIRST_LIVE_PERIOD
from .transaction_categories import is_valid_category
from .transaction_links import get_links_for_transaction, uncovered_amount
from .utils import get_sast_now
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
    if category != "loan_repayment" and paid_into_loan(db, txn):
        raise HTTPException(
            status_code=400,
            detail="This payment went into your loan account, so it is a loan repayment. Change its receiving account first",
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


def paid_into_loan(db, txn) -> bool:
    if txn.transaction_type != "DEBIT" or not txn.receiving_account_id:
        return False
    account = db.get(models.InvestecAccount, txn.receiving_account_id)
    return account is not None and account_type(account) == LOAN


def set_transaction_hidden(db, user_id: int, transaction_id: int, hidden: bool):
    txn = _get_owned_transaction(db, user_id, transaction_id)
    was_hidden = bool(txn.hidden)
    txn.hidden = bool(hidden)
    if not txn.hidden:
        txn.hidden_reviewed_at = None
    elif not was_hidden:
        txn.hidden_reviewed_at = None
    db.commit()
    db.refresh(txn)
    return txn


def mark_hidden_reviewed(db, user_id: int, transaction_ids: list[int]):
    """Keep hidden and mark as reviewed so it leaves the triage queue."""
    if not transaction_ids:
        return []
    rows = (
        db.query(models.BankTransaction)
        .filter(
            models.BankTransaction.user_id == user_id,
            models.BankTransaction.id.in_(transaction_ids),
            models.BankTransaction.hidden.is_(True),
        )
        .all()
    )
    now = get_sast_now()
    for txn in rows:
        txn.hidden_reviewed_at = now
    db.commit()
    return rows


def restore_hidden_transaction(db, user_id: int, transaction_id: int):
    """Unhide and clear reviewed state."""
    txn = _get_owned_transaction(db, user_id, transaction_id)
    if not txn.hidden:
        raise HTTPException(status_code=400, detail="Transaction is not hidden")
    txn.hidden = False
    txn.hidden_reviewed_at = None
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
    """The other copy's id for triage lists; visible rows only warn when the twin is still visible."""
    other = getattr(txn, "possible_duplicate_of_id", None)
    if other is None:
        return None
    if txn.hidden:
        return other
    if other in hidden_ids:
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


def set_period_override(db, user, transaction_id: int, override):
    """Move a transaction to another budget period, or back to its own with None."""
    txn = _get_owned_transaction(db, user.id, transaction_id)
    override = str(override) if override else None
    if override and not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", override):
        raise HTTPException(status_code=400, detail="budget_period_override must be YYYY-MM")
    if override == (txn.budget_period_override or None):
        return txn
    # A saved period can't lose or gain a row, or it would count twice or not at all.
    first_live = period_key_for(*FIRST_LIVE_PERIOD)
    live_from = resolve_period_dates(db, user, *FIRST_LIVE_PERIOD)[0]
    dated_before = txn.transaction_date is not None and txn.transaction_date.date() < live_from
    for period in (txn.budget_period_override, override):
        if period < first_live if period else dated_before:
            raise HTTPException(status_code=400, detail=f"Budget periods before {first_live} are saved and can't change")
    txn.budget_period_override = override
    db.commit()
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
