"""Row ids for Investec transactions, and matching for pending holds.

Posted transactions are matched in investec_matching.py, which never reads
descriptions. The description-based hashes here only give new rows a unique id
and match pending holds, which have no native id to match on.
"""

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


def disambiguated_occurrence_uuid(api_txn: dict, occurrence_index: int, salt: int = 0) -> str:
    """Distinct ID for a fingerprint that cannot keep the colliding legacy hash."""
    legacy = legacy_transaction_uuid(api_txn)
    fingerprint = base_fingerprint(api_txn)
    if salt <= 0 and occurrence_index <= 1:
        raw = f"{legacy}#{fingerprint}"
    else:
        raw = f"{legacy}#{fingerprint}#{occurrence_index}#{salt}"
    return hashlib.sha256(raw.encode()).hexdigest()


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


def stored_base_fingerprint(account_investec_id: str, txn) -> str:
    """Fingerprint a stored BankTransaction the same way as an API payload."""
    txn_date = ""
    if getattr(txn, "transaction_date", None):
        txn_date = txn.transaction_date.strftime("%Y-%m-%d")
    return base_fingerprint(
        {
            "accountId": account_investec_id or "",
            "transactionDate": txn_date,
            "type": getattr(txn, "transaction_type", "") or "",
            "amount": getattr(txn, "amount", 0.0),
            "description": getattr(txn, "description", "") or "",
        }
    )


def _running_balance(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _stored_legacy_uuid(account_investec_id: str, row) -> str:
    return legacy_transaction_uuid(
        {
            "accountId": account_investec_id or "",
            "transactionDate": row.transaction_date.strftime("%Y-%m-%d") if row.transaction_date else "",
            "amount": row.amount,
            "description": row.description or "",
        }
    )


def _same_type_and_description(row, api_txn: dict) -> bool:
    if (getattr(row, "transaction_type", None) or "") != (api_txn.get("type") or ""):
        return False
    return (getattr(row, "description", None) or "") == (api_txn.get("description") or "")


def _uuid_owner(existing_rows, uuid: str):
    pending = f"pending:{uuid}"
    for row in existing_rows:
        stored = getattr(row, "investec_uuid", None)
        if stored == uuid or stored == pending:
            return row
    return None


def resolve_insert_uuid(
    api_txn: dict,
    occurrence_index: int,
    existing_rows,
    account_investec_id: str,
    reserved_uuids: set[str] | None = None,
) -> str:
    """Pick an insert UUID that never collides with a different fingerprint."""
    reserved = reserved_uuids if reserved_uuids is not None else set()
    fingerprint = base_fingerprint(api_txn)
    candidate = occurrence_uuid(api_txn, occurrence_index)
    owner = _uuid_owner(existing_rows, candidate)
    if candidate not in reserved and (
        owner is None or stored_base_fingerprint(account_investec_id, owner) == fingerprint
    ):
        reserved.add(candidate)
        return candidate

    salt = 0
    while True:
        distinct = disambiguated_occurrence_uuid(api_txn, occurrence_index, salt)
        owner = _uuid_owner(existing_rows, distinct)
        if distinct not in reserved and (
            owner is None or stored_base_fingerprint(account_investec_id, owner) == fingerprint
        ):
            reserved.add(distinct)
            return distinct
        salt += 1


def _is_unambiguous_legacy_match(assigned: dict, row, family) -> bool:
    """Legacy rows predate occurrence-identity columns, so runningBalance drift
    (Investec recalculates it after a row was first synced) must not reject the
    only stored copy of a payment. Only relax when the match is unambiguous:
    the feed contains exactly one occurrence of the fingerprint and there is
    exactly one candidate stored row."""
    if assigned.get("occurrence_index", 1) != 1:
        return False
    if getattr(row, "investec_native_uuid", None) is not None:
        return False
    if getattr(row, "investec_posted_order", None) is not None:
        return False
    return len(family) == 1


def match_existing_transaction(assigned: dict, existing_rows, claimed_ids: set[int], account_investec_id: str):
    """Match an API occurrence to a stored row without collapsing a later duplicate."""
    api_txn = assigned["api_txn"]
    native = assigned.get("native_uuid")
    posted = assigned.get("posted_order")
    running = _running_balance(api_txn.get("runningBalance"))
    fingerprint = assigned.get("fingerprint") or base_fingerprint(api_txn)

    unclaimed = [row for row in existing_rows if getattr(row, "id", None) not in claimed_ids]

    if native:
        for row in unclaimed:
            if getattr(row, "investec_native_uuid", None) == native:
                return row

    family = [
        row
        for row in unclaimed
        if stored_base_fingerprint(account_investec_id, row) == fingerprint
        or (
            _same_type_and_description(row, api_txn)
            and _stored_legacy_uuid(account_investec_id, row) == legacy_transaction_uuid(api_txn)
        )
    ]

    if posted is not None:
        for row in family:
            if getattr(row, "investec_posted_order", None) == posted:
                return row

    if running is not None:
        for row in family:
            row_running = _running_balance(getattr(row, "running_balance", None))
            if row_running is not None and abs(row_running - running) < 0.001:
                return row

    if (api_txn.get("status") or "").upper() == "PENDING" and family:
        if len(family) == 1:
            return family[0]
        for row in family:
            stored = getattr(row, "investec_uuid", "") or ""
            if stored.startswith("pending:"):
                return row

    uuid = assigned.get("investec_uuid")
    for row in unclaimed:
        if getattr(row, "investec_uuid", None) != uuid and getattr(row, "investec_uuid", None) != f"pending:{uuid}":
            continue
        if not _same_type_and_description(row, api_txn):
            continue
        row_native = getattr(row, "investec_native_uuid", None)
        if native and row_native and row_native != native:
            continue
        row_running = _running_balance(getattr(row, "running_balance", None))
        if running is not None and row_running is not None and abs(row_running - running) >= 0.001:
            # Legacy rows (no native uuid, no posted order) whose running balance
            # Investec recalculated since they were synced are still the same
            # payment when the match is unambiguous. Do not re-insert them.
            if _is_unambiguous_legacy_match(assigned, row, family):
                return row
            continue
        return row
    return None


def next_occurrence_index(existing_rows, fingerprint: str, account_investec_id: str) -> int:
    indexes = [
        int(getattr(row, "occurrence_index", 1) or 1)
        for row in existing_rows
        if stored_base_fingerprint(account_investec_id, row) == fingerprint
    ]
    return (max(indexes) if indexes else 0) + 1


def assign_occurrences(api_transactions: Iterable[dict]) -> list[dict[str, Any]]:
    """Sort a sync batch and assign 1-based occurrence indexes per fingerprint."""
    indexed = list(enumerate(api_transactions))
    indexed.sort(key=_sort_key)
    counts: dict[str, int] = {}
    reserved: set[str] = set()
    assigned: list[dict[str, Any]] = []
    for _, api_txn in indexed:
        fingerprint = base_fingerprint(api_txn)
        counts[fingerprint] = counts.get(fingerprint, 0) + 1
        occurrence_index = counts[fingerprint]
        assigned.append(
            {
                "api_txn": api_txn,
                "occurrence_index": occurrence_index,
                "investec_uuid": resolve_insert_uuid(
                    api_txn, occurrence_index, [], "", reserved
                ),
                "native_uuid": native_uuid(api_txn),
                "posted_order": posted_order(api_txn),
                "fingerprint": fingerprint,
            }
        )
    return assigned
