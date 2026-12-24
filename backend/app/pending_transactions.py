"""Pending Investec charge ingestion, annotation, matching, and expiry."""

from __future__ import annotations

from datetime import timedelta
from difflib import SequenceMatcher

from fastapi import HTTPException
from sqlalchemy.orm import Session

from . import models
from .investec_transaction_identity import assign_occurrences
from .transaction_categories import is_valid_category
from .utils import get_sast_now

PENDING_STATUSES = {"pending", "applied", "dismissed", "expired"}


def pending_key_for(assigned: dict) -> str:
    return assigned["investec_uuid"]


def upsert_pending_rows(db: Session, user, account, api_transactions) -> int:
    pending = [txn for txn in api_transactions if (txn.get("status") or "").upper() == "PENDING"]
    seen_keys = set()
    created = 0
    now = get_sast_now()
    for assigned in assign_occurrences(pending):
        api_txn = assigned["api_txn"]
        key = pending_key_for(assigned)
        seen_keys.add(key)
        annotation = (
            db.query(models.PendingTransactionAnnotation)
            .filter(
                models.PendingTransactionAnnotation.user_id == user.id,
                models.PendingTransactionAnnotation.pending_key == key,
            )
            .first()
        )
        if annotation is None:
            annotation = models.PendingTransactionAnnotation(
                user_id=user.id,
                account_id=account.id,
                pending_key=key,
                status="pending",
                first_seen_at=now,
                last_seen_at=now,
            )
            db.add(annotation)
            created += 1
        else:
            annotation.last_seen_at = now
            if annotation.status == "expired":
                annotation.status = "pending"

        existing = (
            db.query(models.BankTransaction)
            .filter(models.BankTransaction.investec_uuid == f"pending:{key}")
            .first()
        )
        if existing is None:
            db.add(
                models.BankTransaction(
                    user_id=user.id,
                    account_id=account.id,
                    investec_uuid=f"pending:{key}",
                    occurrence_index=assigned["occurrence_index"],
                    transaction_type=api_txn.get("type"),
                    transaction_category=api_txn.get("transactionType"),
                    status="PENDING",
                    description=api_txn.get("description", ""),
                    amount=api_txn.get("amount", 0.0),
                    transaction_date=_parse_date(api_txn.get("transactionDate")),
                    posting_date=_parse_date(api_txn.get("postingDate")),
                    value_date=_parse_date(api_txn.get("valueDate")),
                    card_number=api_txn.get("cardNumber"),
                    running_balance=api_txn.get("runningBalance"),
                    category=annotation.category,
                    category_source="pending" if annotation.category else None,
                    user_corrected=bool(annotation.category),
                    funded_by_manual_account_id=annotation.funded_by_manual_account_id,
                    funded_amount=annotation.funded_amount,
                    note=annotation.note,
                    synced_at=now,
                )
            )
        elif annotation.category:
            existing.category = annotation.category
            existing.category_source = "pending"
            existing.user_corrected = True
            existing.funded_by_manual_account_id = annotation.funded_by_manual_account_id
            existing.funded_amount = annotation.funded_amount
            existing.note = annotation.note

    _expire_missing_or_stale(db, user, account, seen_keys)
    return created


def apply_pending_annotations_to_posted(db: Session, user, account, posted_txn: models.BankTransaction) -> None:
    annotations = (
        db.query(models.PendingTransactionAnnotation)
        .filter(
            models.PendingTransactionAnnotation.user_id == user.id,
            models.PendingTransactionAnnotation.account_id == account.id,
            models.PendingTransactionAnnotation.status.in_(["pending", "dismissed"]),
        )
        .all()
    )
    match = _best_pending_match(posted_txn, annotations, db)
    if not match:
        return
    annotation, pending_row = match
    if annotation.category and is_valid_category(annotation.category):
        posted_txn.category = annotation.category
        posted_txn.user_corrected = True
        posted_txn.category_source = "pending"
    if annotation.funded_by_manual_account_id:
        posted_txn.funded_by_manual_account_id = annotation.funded_by_manual_account_id
        posted_txn.funded_amount = annotation.funded_amount
    if annotation.note:
        posted_txn.note = annotation.note
    annotation.status = "applied"
    annotation.matched_transaction_id = posted_txn.id
    if pending_row is not None:
        db.delete(pending_row)


def list_pending_annotations(db: Session, user_id: int, include_dismissed: bool = False) -> list[dict]:
    query = db.query(models.PendingTransactionAnnotation).filter(
        models.PendingTransactionAnnotation.user_id == user_id
    )
    if not include_dismissed:
        query = query.filter(models.PendingTransactionAnnotation.status == "pending")
    rows = []
    for annotation in query.all():
        pending_row = (
            db.query(models.BankTransaction)
            .filter(models.BankTransaction.investec_uuid == f"pending:{annotation.pending_key}")
            .first()
        )
        rows.append(_serialize_annotation(annotation, pending_row))
    return rows


def update_pending_annotation(db: Session, user_id: int, pending_key: str, payload: dict) -> dict:
    annotation = _get_annotation(db, user_id, pending_key)
    if "category" in payload:
        category = payload.get("category")
        if category and not is_valid_category(category):
            raise HTTPException(status_code=400, detail="Invalid category")
        annotation.category = category or None
    if "funded_by_manual_account_id" in payload:
        annotation.funded_by_manual_account_id = payload.get("funded_by_manual_account_id")
    if "funded_amount" in payload:
        annotation.funded_amount = payload.get("funded_amount")
    if "note" in payload:
        annotation.note = payload.get("note")
    pending_row = (
        db.query(models.BankTransaction)
        .filter(models.BankTransaction.investec_uuid == f"pending:{pending_key}")
        .first()
    )
    if pending_row:
        pending_row.category = annotation.category
        pending_row.category_source = "pending" if annotation.category else pending_row.category_source
        pending_row.user_corrected = bool(annotation.category)
        pending_row.funded_by_manual_account_id = annotation.funded_by_manual_account_id
        pending_row.funded_amount = annotation.funded_amount
        pending_row.note = annotation.note
    db.commit()
    return _serialize_annotation(annotation, pending_row)


def _pending_row_for(db: Session, pending_key: str):
    return (
        db.query(models.BankTransaction)
        .filter(models.BankTransaction.investec_uuid == f"pending:{pending_key}")
        .first()
    )


def dismiss_pending(db: Session, user_id: int, pending_key: str) -> dict:
    annotation = _get_annotation(db, user_id, pending_key)
    annotation.status = "dismissed"
    annotation.dismissed_at = get_sast_now()
    db.commit()
    return _serialize_annotation(annotation, _pending_row_for(db, pending_key))


def restore_pending(db: Session, user_id: int, pending_key: str) -> dict:
    annotation = _get_annotation(db, user_id, pending_key)
    annotation.status = "pending"
    annotation.dismissed_at = None
    db.commit()
    return _serialize_annotation(annotation, _pending_row_for(db, pending_key))


def _expire_missing_or_stale(db: Session, user, account, seen_keys: set[str]) -> None:
    expiry_days = getattr(user, "pending_hold_expiry_days", None) or 14
    cutoff = get_sast_now() - timedelta(days=expiry_days)
    annotations = (
        db.query(models.PendingTransactionAnnotation)
        .filter(
            models.PendingTransactionAnnotation.user_id == user.id,
            models.PendingTransactionAnnotation.account_id == account.id,
            models.PendingTransactionAnnotation.status == "pending",
        )
        .all()
    )
    for annotation in annotations:
        stale = annotation.first_seen_at and annotation.first_seen_at < cutoff
        missing = annotation.pending_key not in seen_keys
        if stale or missing:
            annotation.status = "expired"


def _best_pending_match(posted_txn, annotations, db):
    best = None
    best_score = 0.0
    for annotation in annotations:
        pending_row = (
            db.query(models.BankTransaction)
            .filter(models.BankTransaction.investec_uuid == f"pending:{annotation.pending_key}")
            .first()
        )
        if pending_row is None:
            continue
        if pending_row.transaction_type != posted_txn.transaction_type:
            continue
        amount_delta = abs(abs(pending_row.amount or 0) - abs(posted_txn.amount or 0))
        if amount_delta > max(5.0, abs(posted_txn.amount or 0) * 0.15):
            continue
        if pending_row.transaction_date and posted_txn.transaction_date:
            if abs((posted_txn.transaction_date - pending_row.transaction_date).days) > 7:
                continue
        score = SequenceMatcher(
            None,
            (pending_row.description or "").lower(),
            (posted_txn.description or "").lower(),
        ).ratio()
        if score > best_score and score >= 0.45:
            best_score = score
            best = (annotation, pending_row)
    return best


def _get_annotation(db, user_id, pending_key):
    annotation = (
        db.query(models.PendingTransactionAnnotation)
        .filter(
            models.PendingTransactionAnnotation.user_id == user_id,
            models.PendingTransactionAnnotation.pending_key == pending_key,
        )
        .first()
    )
    if not annotation:
        raise HTTPException(status_code=404, detail="Pending transaction not found")
    return annotation


def _serialize_annotation(annotation, pending_row) -> dict:
    return {
        "pending_key": annotation.pending_key,
        "account_id": annotation.account_id,
        "category": annotation.category,
        "funded_by_manual_account_id": annotation.funded_by_manual_account_id,
        "funded_amount": annotation.funded_amount,
        "note": annotation.note,
        "status": annotation.status,
        "matched_transaction_id": annotation.matched_transaction_id,
        "description": pending_row.description if pending_row else None,
        "amount": pending_row.amount if pending_row else None,
        "transaction_date": pending_row.transaction_date.isoformat() if pending_row and pending_row.transaction_date else None,
        "transaction_id": pending_row.id if pending_row else None,
    }


def _parse_date(date_str):
    from datetime import datetime

    if not date_str:
        return None
    try:
        return datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        return None
