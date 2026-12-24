"""Stable identity for Investec transactions, including same-day repeats."""

from __future__ import annotations

import hashlib
from typing import Any, Iterable


def _amount_2dp(api_txn: dict) -> str:
    amount = api_txn.get("amount", 0.0)
    return f"{float(amount):.2f}" if amount is not None else "0.00"


def legacy_transaction_uuid(api_txn: dict) -> str:
    """Original SHA-256 used by existing bank_transactions.investec_uuid rows."""
    unique_string = (
        f"{api_txn.get('accountId', '')}"
        f"{api_txn.get('transactionDate', '')}"
        f"{_amount_2dp(api_txn)}"
        f"{(api_txn.get('description') or '')[:50]}"
    )
    return hashlib.sha256(unique_string.encode()).hexdigest()


def base_fingerprint(api_txn: dict) -> str:
    """Fingerprint that distinguishes CREDIT/DEBIT and uses the full description."""
    unique_string = (
        f"{api_txn.get('accountId', '')}"
        f"{api_txn.get('transactionDate', '')}"
        f"{api_txn.get('type', '')}"
        f"{_amount_2dp(api_txn)}"
        f"{api_txn.get('description') or ''}"
    )
    return hashlib.sha256(unique_string.encode()).hexdigest()


def occurrence_uuid(api_txn: dict, occurrence_index: int) -> str:
    """Occurrence 1 keeps the legacy hash so historical rows are never re-inserted."""
    legacy = legacy_transaction_uuid(api_txn)
    if occurrence_index <= 1:
        return legacy
    return hashlib.sha256(f"{legacy}#{occurrence_index}".encode()).hexdigest()


def native_uuid(api_txn: dict) -> str | None:
    for key in ("uuid", "transactionUuid", "transactionId"):
        value = api_txn.get(key)
        if value:
            return str(value)
    return None


def posted_order(api_txn: dict) -> int | None:
    value = api_txn.get("postedOrder")
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _sort_key(item: tuple[int, dict]) -> tuple:
    index, api_txn = item
    order = posted_order(api_txn)
    posting = api_txn.get("postingDate") or ""
    running = api_txn.get("runningBalance")
    try:
        running_value = float(running) if running is not None else 0.0
    except (TypeError, ValueError):
        running_value = 0.0
    return (
        order if order is not None else 10**9,
        posting,
        running_value,
        index,
    )


def assign_occurrences(api_transactions: Iterable[dict]) -> list[dict[str, Any]]:
    """Sort a sync batch and assign 1-based occurrence indexes per fingerprint."""
    indexed = list(enumerate(api_transactions))
    indexed.sort(key=_sort_key)
    counts: dict[str, int] = {}
    assigned: list[dict[str, Any]] = []
    for _, api_txn in indexed:
        fingerprint = base_fingerprint(api_txn)
        counts[fingerprint] = counts.get(fingerprint, 0) + 1
        occurrence_index = counts[fingerprint]
        assigned.append(
            {
                "api_txn": api_txn,
                "occurrence_index": occurrence_index,
                "investec_uuid": occurrence_uuid(api_txn, occurrence_index),
                "native_uuid": native_uuid(api_txn),
                "posted_order": posted_order(api_txn),
                "fingerprint": fingerprint,
            }
        )
    return assigned
