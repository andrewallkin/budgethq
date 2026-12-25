"""Pending Investec charge ingestion, annotation, matching, and expiry."""

from __future__ import annotations

from datetime import datetime, timedelta
from difflib import SequenceMatcher

from fastapi import HTTPException
from sqlalchemy.orm import Session

from . import models
from .investec_transaction_identity import (
    assign_occurrences,
    match_existing_transaction,
    next_occurrence_index,
    resolve_insert_uuid,
)
from .transaction_categories import is_valid_category
from .utils import get_sast_now

PENDING_STATUSES = {"pending", "applied", "dismissed", "expired"}


def pending_key_for(assigned: dict) -> str:
    return assigned["investec_uuid"]


def _copy_funding(target, annotation) -> None:
    target.funded_by_manual_account_id = annotation.funded_by_manual_account_id
    target.funded_by_investec_account_id = getattr(annotation, "funded_by_investec_account_id", None)
    target.funded_amount = annotation.funded_amount


def _refresh_pending_row(existing, api_txn, annotation, now) -> None:
    existing.description = api_txn.get("description", "")
    existing.amount = api_txn.get("amount", 0.0)
    existing.transaction_type = api_txn.get("type")
    existing.transaction_category = api_txn.get("transactionType")
    existing.transaction_date = _parse_date(api_txn.get("transactionDate"))
    existing.posting_date = _parse_date(api_txn.get("postingDate"))
    existing.value_date = _parse_date(api_txn.get("valueDate"))
    existing.card_number = api_txn.get("cardNumber")
    existing.running_balance = api_txn.get("runningBalance")
    existing.synced_at = now
    if annotation.category:
        existing.category = annotation.category
        existing.category_source = "pending"
        existing.user_corrected = True
    _copy_funding(existing, annotation)
    existing.note = annotation.note


def _annotation_bank_date(annotation, pending_row=None):
    if getattr(annotation, "transaction_date", None):
        return annotation.transaction_date
    if pending_row is not None and getattr(pending_row, "transaction_date", None):
        return pending_row.transaction_date
    return None


def _is_stale(annotation, pending_row, expiry_days: int, now) -> bool:
    if getattr(annotation, "restored_at", None):
        return False
    bank_date = _annotation_bank_date(annotation, pending_row)
    if bank_date is not None:
        bank_day = bank_date.date() if isinstance(bank_date, datetime) else bank_date
        return bank_day < (now.date() - timedelta(days=expiry_days))
    return bool(annotation.first_seen_at and annotation.first_seen_at < (now - timedelta(days=expiry_days)))


def upsert_pending_rows(db: Session, user, account, api_transactions) -> int:
    pending = [txn for txn in api_transactions if (txn.get("status") or "").upper() == "PENDING"]
    seen_keys = set()
    created = 0
    now = get_sast_now()
    expiry_days = getattr(user, "pending_hold_expiry_days", None) or 14
    existing_rows = (
        db.query(models.BankTransaction)
        .filter(
            models.BankTransaction.user_id == user.id,
            models.BankTransaction.account_id == account.id,
            models.BankTransaction.investec_uuid.like("pending:%"),
        )
        .all()
    )
    claimed_ids: set[int] = set()
    reserved_uuids: set[str] = set()
    for assigned in assign_occurrences(pending):
        api_txn = assigned["api_txn"]
        existing = match_existing_transaction(
            assigned, existing_rows, claimed_ids, account.investec_account_id
        )
        if existing:
            claimed_ids.add(existing.id)
            key = existing.investec_uuid.removeprefix("pending:")
        else:
            occurrence_index = next_occurrence_index(
                existing_rows, assigned["fingerprint"], account.investec_account_id
            )
            key = resolve_insert_uuid(
                api_txn,
                occurrence_index,
                existing_rows,
                account.investec_account_id,
                reserved_uuids,
            )
        seen_keys.add(key)
        annotation = (
            db.query(models.PendingTransactionAnnotation)
            .filter(
                models.PendingTransactionAnnotation.user_id == user.id,
                models.PendingTransactionAnnotation.pending_key == key,
            )
            .first()
        )
        bank_date = _parse_date(api_txn.get("transactionDate"))
        if annotation is None:
            annotation = models.PendingTransactionAnnotation(
                user_id=user.id,
                account_id=account.id,
                pending_key=key,
                status="pending",
                first_seen_at=now,
                last_seen_at=now,
                transaction_date=bank_date,
            )
            db.add(annotation)
            created += 1
        else:
            annotation.last_seen_at = now
            if bank_date is not None:
                annotation.transaction_date = bank_date

        pending_row = existing or _pending_row_for(db, key)
        if annotation.status == "expired" and not annotation.restored_at:
            if pending_row is not None:
                db.delete(pending_row)
                existing_rows = [row for row in existing_rows if row is not pending_row]
            continue

        if annotation.status == "dismissed":
            if pending_row is not None:
                db.delete(pending_row)
                existing_rows = [row for row in existing_rows if row is not pending_row]
            continue

        if annotation.status == "pending" and _is_stale(annotation, pending_row, expiry_days, now):
            annotation.status = "expired"
            if pending_row is not None:
                db.delete(pending_row)
                existing_rows = [row for row in existing_rows if row is not pending_row]
            continue

        if existing is None:
            new_row = models.BankTransaction(
                user_id=user.id,
                account_id=account.id,
                investec_uuid=f"pending:{key}",
                occurrence_index=assigned["occurrence_index"],
                transaction_type=api_txn.get("type"),
                transaction_category=api_txn.get("transactionType"),
                status="PENDING",
                description=api_txn.get("description", ""),
                amount=api_txn.get("amount", 0.0),
                transaction_date=bank_date,
                posting_date=_parse_date(api_txn.get("postingDate")),
                value_date=_parse_date(api_txn.get("valueDate")),
                card_number=api_txn.get("cardNumber"),
                running_balance=api_txn.get("runningBalance"),
                category=annotation.category,
                category_source="pending" if annotation.category else None,
                user_corrected=bool(annotation.category),
                funded_by_manual_account_id=annotation.funded_by_manual_account_id,
                funded_by_investec_account_id=getattr(annotation, "funded_by_investec_account_id", None),
                funded_amount=annotation.funded_amount,
                note=annotation.note,
                synced_at=now,
            )
            db.add(new_row)
            existing_rows.append(new_row)
        else:
            _refresh_pending_row(existing, api_txn, annotation, now)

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
        posted_txn.applied_rule_id = None
    if annotation.funded_by_manual_account_id or getattr(annotation, "funded_by_investec_account_id", None):
        posted_txn.funded_by_manual_account_id = annotation.funded_by_manual_account_id
        posted_txn.funded_by_investec_account_id = getattr(annotation, "funded_by_investec_account_id", None)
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


def _apply_pending_funding(db, user_id: int, annotation, payload: dict) -> None:
    has_manual = "funded_by_manual_account_id" in payload
    has_investec = "funded_by_investec_account_id" in payload
    if not has_manual and not has_investec:
        return
    manual_id = payload.get("funded_by_manual_account_id") if has_manual else annotation.funded_by_manual_account_id
    investec_id = (
        payload.get("funded_by_investec_account_id")
        if has_investec
        else getattr(annotation, "funded_by_investec_account_id", None)
    )
    if has_manual and has_investec and payload.get("funded_by_manual_account_id") and payload.get("funded_by_investec_account_id"):
        raise HTTPException(
            status_code=400,
            detail="Pass either funded_by_manual_account_id or funded_by_investec_account_id, not both",
        )
    if has_manual and manual_id:
        investec_id = None
    if has_investec and investec_id:
        manual_id = None
    if manual_id and investec_id:
        raise HTTPException(
            status_code=400,
            detail="Pass either funded_by_manual_account_id or funded_by_investec_account_id, not both",
        )
    if manual_id:
        account = (
            db.query(models.ManualBankAccount)
            .filter(
                models.ManualBankAccount.id == manual_id,
                models.ManualBankAccount.user_id == user_id,
            )
            .first()
        )
        if not account:
            raise HTTPException(status_code=404, detail="Manual account not found")
        if getattr(account, "is_archived", False):
            raise HTTPException(status_code=400, detail="Archived manual accounts cannot fund transactions")
    if investec_id:
        account = (
            db.query(models.InvestecAccount)
            .filter(
                models.InvestecAccount.id == investec_id,
                models.InvestecAccount.user_id == user_id,
            )
            .first()
        )
        if not account:
            raise HTTPException(status_code=404, detail="Investec account not found")
        if getattr(account, "is_primary", False):
            raise HTTPException(status_code=400, detail="The primary spending account cannot fund transactions")
    annotation.funded_by_manual_account_id = manual_id or None
    annotation.funded_by_investec_account_id = investec_id or None
    if not annotation.funded_by_manual_account_id and not annotation.funded_by_investec_account_id:
        annotation.funded_amount = None


def update_pending_annotation(db: Session, user_id: int, pending_key: str, payload: dict) -> dict:
    annotation = _get_annotation(db, user_id, pending_key)
    if "category" in payload:
        category = payload.get("category")
        if category and not is_valid_category(category):
            raise HTTPException(status_code=400, detail="Invalid category")
        annotation.category = category or None
    _apply_pending_funding(db, user_id, annotation, payload)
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
        _copy_funding(pending_row, annotation)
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
    annotation.restored_at = None
    pending_row = _pending_row_for(db, pending_key)
    if pending_row is not None:
        db.delete(pending_row)
    db.commit()
    return _serialize_annotation(annotation, None)


def restore_pending(db: Session, user_id: int, pending_key: str) -> dict:
    annotation = _get_annotation(db, user_id, pending_key)
    annotation.status = "pending"
    annotation.dismissed_at = None
    annotation.restored_at = get_sast_now()
    db.commit()
    return _serialize_annotation(annotation, _pending_row_for(db, pending_key))


def _expire_missing_or_stale(db: Session, user, account, seen_keys: set[str]) -> None:
    expiry_days = getattr(user, "pending_hold_expiry_days", None) or 14
    now = get_sast_now()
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
        pending_row = _pending_row_for(db, annotation.pending_key)
        stale = _is_stale(annotation, pending_row, expiry_days, now)
        missing = annotation.pending_key not in seen_keys
        if stale or missing:
            annotation.status = "expired"
            # Clear restored_at so a hold that later reappears in the feed is
            # treated consistently with its expired status, not resurrected.
            annotation.restored_at = None
            if pending_row is not None:
                db.delete(pending_row)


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
        "funded_by_investec_account_id": getattr(annotation, "funded_by_investec_account_id", None),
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
    if not date_str:
        return None
    if isinstance(date_str, datetime):
        return date_str
    try:
        return datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        return None
