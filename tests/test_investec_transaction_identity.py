"""Tests for same-day repeat Investec transaction identity."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.investec_transaction_identity import (
    assign_occurrences,
    legacy_transaction_uuid,
    occurrence_uuid,
)


def _txn(**overrides):
    payload = {
        "accountId": "acc-1",
        "transactionDate": "2026-12-17",
        "type": "DEBIT",
        "amount": 200.0,
        "description": "VILLAGE IDIOT",
        "postingDate": "2026-12-17",
        "runningBalance": 1000.0,
    }
    payload.update(overrides)
    return payload


def test_legacy_hash_matches_occurrence_one():
    txn = _txn()
    assert occurrence_uuid(txn, 1) == legacy_transaction_uuid(txn)


def test_two_identical_same_day_charges_get_distinct_uuids():
    assigned = assign_occurrences([_txn(runningBalance=800), _txn(runningBalance=600)])
    uuids = [row["investec_uuid"] for row in assigned]
    assert len(set(uuids)) == 2
    assert assigned[0]["occurrence_index"] == 1
    assert assigned[1]["occurrence_index"] == 2
    assert assigned[0]["investec_uuid"] == legacy_transaction_uuid(_txn())


def test_three_identical_charges_keep_legacy_first_row():
    assigned = assign_occurrences([_txn(), _txn(), _txn()])
    assert [row["occurrence_index"] for row in assigned] == [1, 2, 3]
    assert assigned[0]["investec_uuid"] == legacy_transaction_uuid(_txn())
    assert len({row["investec_uuid"] for row in assigned}) == 3


def test_credit_and_debit_same_amount_are_distinct_fingerprints():
    assigned = assign_occurrences(
        [
            _txn(type="DEBIT", description="TRANSFER"),
            _txn(type="CREDIT", description="TRANSFER"),
        ]
    )
    assert assigned[0]["fingerprint"] != assigned[1]["fingerprint"]
    assert assigned[0]["occurrence_index"] == 1
    assert assigned[1]["occurrence_index"] == 1
