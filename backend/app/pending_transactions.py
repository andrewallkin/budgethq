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
from .transaction_mutations import clean_waiting_note, reject_funding_fields
from .utils import get_sast_now

PENDING_STATUSES = {"pending", "applied", "dismissed", "expired"}


def pending_key_for(assigned: dict) -> str:
    return assigned["investec_uuid"]


def _copy_waiting(target, annotation) -> None:
    target.waiting_for_cover = bool(annotation.waiting_for_cover)
    target.waiting_for_cover_note = annotation.waiting_for_cover_note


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
    _copy_waiting(existing, annotation)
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

        if annotation.status == "applied":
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
                waiting_for_cover=bool(annotation.waiting_for_cover),
                waiting_for_cover_note=annotation.waiting_for_cover_note,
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
    if annotation.waiting_for_cover:
        _copy_waiting(posted_txn, annotation)
    if annotation.note:
        posted_txn.note = annotation.note
    annotation.status = "applied"
    annotation.matched_transaction_id = posted_txn.id
    if pending_row is not None:
        db.delete(pending_row)


def count_dismissed_pending(db: Session, user_id: int) -> int:
    return (
        db.query(models.PendingTransactionAnnotation)
        .filter(
            models.PendingTransactionAnnotation.user_id == user_id,
            models.PendingTransactionAnnotation.status == "dismissed",
        )
        .count()
    )


def list_pending_annotations(db: Session, user_id: int, include_dismissed: bool = False) -> list[dict]:
    query = db.query(models.PendingTransactionAnnotation).filter(
        models.PendingTransactionAnnotation.user_id == user_id
    )
    if include_dismissed:
        query = query.filter(
            models.PendingTransactionAnnotation.status.in_(["pending", "dismissed"])
        )
    else:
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
    reject_funding_fields(payload)
    annotation = _get_annotation(db, user_id, pending_key)
    if "category" in payload:
        category = payload.get("category")
        if category and not is_valid_category(category):
            raise HTTPException(status_code=400, detail="Invalid category")
        annotation.category = category or None
    if "waiting_for_cover" in payload:
        if not isinstance(payload["waiting_for_cover"], bool):
            raise HTTPException(status_code=400, detail="waiting_for_cover must be true or false")
        annotation.waiting_for_cover = payload["waiting_for_cover"]
    if "waiting_for_cover_note" in payload:
        annotation.waiting_for_cover_note = clean_waiting_note(payload["waiting_for_cover_note"])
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
        _copy_waiting(pending_row, annotation)
        pending_row.note = annotation.note
    db.commit()
    return _serialize_annotation(annotation, pending_row)


def _pending_row_for(db: Session, pending_key: str):
    return (
        db.query(models.BankTransaction)
        .filter(models.BankTransaction.investec_uuid == f"pending:{pending_key}")
        .first()
    )


def _snapshot_pending_row(annotation, pending_row) -> None:
    if pending_row is None:
        return
    annotation.held_description = pending_row.description
    annotation.held_amount = pending_row.amount
    annotation.held_transaction_type = pending_row.transaction_type


def _ensure_pending_row(db: Session, user_id: int, annotation) -> models.BankTransaction | None:
    pending_row = _pending_row_for(db, annotation.pending_key)
    if pending_row is not None:
        return pending_row
    if annotation.held_description is None and annotation.held_amount is None:
        return None
    now = get_sast_now()
    pending_row = models.BankTransaction(
        user_id=user_id,
        account_id=annotation.account_id,
        investec_uuid=f"pending:{annotation.pending_key}",
        transaction_type=annotation.held_transaction_type or "DEBIT",
        status="PENDING",
        description=annotation.held_description or "",
        amount=annotation.held_amount if annotation.held_amount is not None else 0.0,
        transaction_date=annotation.transaction_date,
        category=annotation.category,
        category_source="pending" if annotation.category else None,
        user_corrected=bool(annotation.category),
        waiting_for_cover=bool(annotation.waiting_for_cover),
        waiting_for_cover_note=annotation.waiting_for_cover_note,
        note=annotation.note,
        synced_at=now,
    )
    db.add(pending_row)
    db.flush()
    return pending_row


def dismiss_pending(db: Session, user_id: int, pending_key: str) -> dict:
    annotation = _get_annotation(db, user_id, pending_key)
    annotation.status = "dismissed"
    annotation.dismissed_at = get_sast_now()
    annotation.restored_at = None
    pending_row = _pending_row_for(db, pending_key)
    _snapshot_pending_row(annotation, pending_row)
    if pending_row is not None:
        db.delete(pending_row)
    db.commit()
    return _serialize_annotation(annotation, None)


def restore_pending(db: Session, user_id: int, pending_key: str) -> dict:
    annotation = _get_annotation(db, user_id, pending_key)
    if annotation.status == "applied":
        raise HTTPException(
            status_code=400,
            detail="This hold already posted as a transaction; it cannot be restored as pending",
        )
    if annotation.status == "pending":
        pending_row = _pending_row_for(db, pending_key)
        return _serialize_annotation(annotation, pending_row)
    annotation.status = "pending"
    annotation.dismissed_at = None
    annotation.restored_at = get_sast_now()
    pending_row = _ensure_pending_row(db, user_id, annotation)
    db.commit()
    return _serialize_annotation(annotation, pending_row)


def _expire_missing_or_stale(db: Session, user, account, seen_keys: set[str]) -> None:
    expiry_days = getattr(user, "pending_hold_expiry_days", None) or 14
    now = get_sast_now()
    annotations = (
        db.query(models.PendingTransactionAnnotation)
        .filter(
            models.PendingTransactionAnnotation.user_id == user.id,
            models.PendingTransactionAnnotation.account_id == account.id,
            models.PendingTransactionAnnotation.status.in_(["pending", "dismissed"]),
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


def _pending_match_profile(annotation, pending_row):
    if pending_row is not None:
        return {
            "transaction_type": pending_row.transaction_type,
            "amount": pending_row.amount,
            "description": pending_row.description,
            "transaction_date": pending_row.transaction_date,
        }
    if annotation.status != "dismissed":
        return None
    if annotation.held_description is None and annotation.held_amount is None:
        return None
    return {
        "transaction_type": annotation.held_transaction_type,
        "amount": annotation.held_amount,
        "description": annotation.held_description,
        "transaction_date": annotation.transaction_date,
    }


def _best_pending_match(posted_txn, annotations, db):
    live = [annotation for annotation in annotations if _pending_row_for(db, annotation.pending_key) is not None]
    match = _best_pending_match_for_profiles(posted_txn, live, db, live_rows=True)
    if match:
        return match
    dismissed = [annotation for annotation in annotations if annotation.status == "dismissed"]
    return _best_pending_match_for_profiles(posted_txn, dismissed, db, live_rows=False)


def _best_pending_match_for_profiles(posted_txn, annotations, db, *, live_rows: bool):
    best = None
    best_score = 0.0
    for annotation in annotations:
        pending_row = _pending_row_for(db, annotation.pending_key) if live_rows else None
        profile = _pending_match_profile(annotation, pending_row)
        if profile is None:
            continue
        if profile["transaction_type"] != posted_txn.transaction_type:
            continue
        amount_delta = abs(abs(profile["amount"] or 0) - abs(posted_txn.amount or 0))
        if amount_delta > max(5.0, abs(posted_txn.amount or 0) * 0.15):
            continue
        if profile["transaction_date"] and posted_txn.transaction_date:
            if abs((posted_txn.transaction_date - profile["transaction_date"]).days) > 7:
                continue
        score = SequenceMatcher(
            None,
            (profile["description"] or "").lower(),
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
    description = pending_row.description if pending_row else annotation.held_description
    amount = pending_row.amount if pending_row else annotation.held_amount
    transaction_type = pending_row.transaction_type if pending_row else annotation.held_transaction_type
    transaction_date = None
    if pending_row and pending_row.transaction_date:
        transaction_date = pending_row.transaction_date.isoformat()
    elif annotation.transaction_date:
        transaction_date = annotation.transaction_date.isoformat()
    return {
        "pending_key": annotation.pending_key,
        "account_id": annotation.account_id,
        "category": annotation.category,
        "waiting_for_cover": bool(annotation.waiting_for_cover),
        "waiting_for_cover_note": annotation.waiting_for_cover_note,
        "note": annotation.note,
        "status": annotation.status,
        "matched_transaction_id": annotation.matched_transaction_id,
        "description": description,
        "amount": amount,
        "transaction_type": transaction_type,
        "transaction_date": transaction_date,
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
