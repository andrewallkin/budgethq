"""Read-only comparison of stored transactions with the live Investec feed."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy.orm import Session

from . import models
from .investec_matching import (
    FEED_OVERLAP_DAYS,
    as_date,
    as_float,
    feed_sort_key,
    is_possible_duplicate,
    match_posted_batch,
    overlap_start,
)
from .investec_service import InvestecService
from .investec_transaction_identity import native_uuid
from .account_types import accounts_without_type
from .own_account_moves import unclear_moves
from .utils import decrypt_api_key, get_sast_now

MAX_RANGE_DAYS = 366


def _parse(value: str, name: str) -> date:
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail=f"{name} must be YYYY-MM-DD") from None


def _row_payload(row) -> dict:
    day = as_date(row.transaction_date)
    return {
        "transaction_id": row.id,
        "transaction_date": day.isoformat() if day else None,
        "transaction_type": row.transaction_type,
        "amount": row.amount,
        "description": row.description,
        "running_balance": row.running_balance,
    }


def _feed_payload(txn: dict) -> dict:
    return {
        "transaction_date": txn.get("transactionDate"),
        "posting_date": txn.get("postingDate"),
        "transaction_type": txn.get("type"),
        "amount": txn.get("amount"),
        "description": txn.get("description"),
        "running_balance": txn.get("runningBalance"),
    }


def compare_feed(feed, rows, from_date: date, to_date: date, fetched_from: date, fetched_to: date) -> dict:
    """Compare a fetched feed with visible stored rows. Never changes a row."""

    def in_range(value) -> bool:
        day = as_date(value)
        return day is not None and from_date <= day <= to_date

    matches = match_posted_batch(feed, rows, fetched_from, fetched_to, pair_identical=True)
    matched_rows = {id(m.row) for m in matches if m.row is not None}
    in_scope = [m for m in matches if in_range(m.api_txn.get("transactionDate"))]
    scoped_rows = [r for r in rows if in_range(r.transaction_date)]

    mismatches = []
    for match in in_scope:
        if match.row is None:
            continue
        stored = as_float(match.row.running_balance)
        live = as_float(match.api_txn.get("runningBalance"))
        if stored is not None and live is not None and abs(stored - live) >= 0.005:
            mismatches.append({**_row_payload(match.row), "investec_running_balance": live})

    missing = [_feed_payload(m.api_txn) for m in in_scope if m.row is None]
    extra = [_row_payload(r) for r in scoped_rows if id(r) not in matched_rows]
    return {
        "in_sync": not missing and not extra and not mismatches,
        "feed_count": len(in_scope),
        "db_count": len(scoped_rows),
        "missing_from_budgethq": missing,
        "extra_in_budgethq": extra,
        "running_balance_mismatches": mismatches,
        "ambiguous_matches": [
            {
                "investec": _feed_payload(m.api_txn),
                "candidate_transaction_ids": [r.id for r in m.candidates],
            }
            for m in in_scope
            if m.ambiguous
        ],
    }


def hidden_pairs(feed, rows, hidden_rows, from_date: date, to_date: date) -> list[dict]:
    """Visible rows with a hidden duplicate, and which one holds Investec's current id."""
    live_ids = {native_uuid(txn) for txn in feed} - {None}
    unused = list(hidden_rows)
    pairs = []
    for row in rows:
        day = as_date(row.transaction_date)
        if day is None or not from_date <= day <= to_date:
            continue
        twin = next((h for h in unused if is_possible_duplicate(row, h)), None)
        if twin is None:
            continue
        unused.remove(twin)
        holder = None
        if row.investec_native_uuid in live_ids:
            holder = "visible"
        elif twin.investec_native_uuid in live_ids:
            holder = "hidden"
        pairs.append({"visible": _row_payload(row), "hidden": _row_payload(twin), "final_id_held_by": holder})
    return pairs


def _latest_balance(feed, rows, balance: dict, fetched_from: date, fetched_to: date) -> dict:
    live = as_float((balance or {}).get("currentBalance"))
    stored = None
    if feed:
        newest = max(feed, key=feed_sort_key)
        for match in match_posted_batch(feed, rows, fetched_from, fetched_to, pair_identical=True):
            if match.api_txn is newest and match.row is not None:
                stored = as_float(match.row.running_balance)
    matches = None if live is None or stored is None else abs(live - stored) < 0.005
    return {"matches": matches, "stored_running_balance": stored, "investec_balance": live}


def reconcile_account(db: Session, user, account_id: int, from_date: str, to_date: str) -> dict:
    start = _parse(from_date, "from_date")
    end = _parse(to_date, "to_date")
    today = get_sast_now().date()
    if start > end:
        raise HTTPException(status_code=400, detail="from_date must be on or before to_date")
    if end > today:
        raise HTTPException(status_code=400, detail="to_date cannot be in the future")
    if (end - start).days > MAX_RANGE_DAYS:
        raise HTTPException(status_code=400, detail="Range cannot exceed 12 months")

    account = (
        db.query(models.InvestecAccount)
        .filter(models.InvestecAccount.id == account_id, models.InvestecAccount.user_id == user.id)
        .first()
    )
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")
    if not all([user.investec_client_id, user.investec_client_secret, user.investec_api_key]):
        raise HTTPException(status_code=400, detail="Investec credentials not configured")

    # Look past both ends so a row whose dates moved isn't reported as missing.
    fetched_from = overlap_start(start)
    fetched_to = min(today, end + timedelta(days=FEED_OVERLAP_DAYS))

    service = InvestecService(
        decrypt_api_key(user.investec_client_id),
        decrypt_api_key(user.investec_client_secret),
        decrypt_api_key(user.investec_api_key),
    )
    try:
        feed = service.get_transactions(
            account.investec_account_id,
            from_date=fetched_from.isoformat(),
            to_date=fetched_to.isoformat(),
            include_pending=False,
        )
        balance = service.get_account_balance(account.investec_account_id)
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Could not read this account from Investec") from exc

    stored = (
        db.query(models.BankTransaction)
        .filter(
            models.BankTransaction.user_id == user.id,
            models.BankTransaction.account_id == account.id,
            models.BankTransaction.investec_uuid.notlike("pending:%"),
            models.BankTransaction.transaction_date >= datetime.combine(fetched_from, datetime.min.time()),
            models.BankTransaction.transaction_date
            < datetime.combine(fetched_to + timedelta(days=1), datetime.min.time()),
        )
        .order_by(models.BankTransaction.id)
        .all()
    )

    rows = [row for row in stored if not row.hidden]
    hidden_rows = [row for row in stored if row.hidden]

    result = compare_feed(feed, rows, start, end, fetched_from, fetched_to)
    # The live balance is only comparable when the range reaches today.
    latest = (
        _latest_balance(feed, rows, balance, fetched_from, fetched_to) if end == today else None
    )
    return {
        "account_id": account.id,
        "account_name": account.reference_name or account.account_name,
        "from_date": start.isoformat(),
        "to_date": end.isoformat(),
        **result,
        "in_sync": result["in_sync"] and (latest is None or latest["matches"] is not False),
        "hidden_duplicate_pairs": hidden_pairs(feed, rows, hidden_rows, start, end),
        "latest_balance_match": latest,
        "accounts_without_type": accounts_without_type(db, user.id),
        "ambiguous_payments": unclear_moves(db, user, account.id, start, end),
    }
