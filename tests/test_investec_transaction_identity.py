"""Tests for same-day repeat Investec transaction identity."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from datetime import datetime
from types import SimpleNamespace

from app.investec_transaction_identity import (
    assign_occurrences,
    legacy_transaction_uuid,
    match_existing_transaction,
    next_occurrence_index,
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
    assert assigned[0]["investec_uuid"] != assigned[1]["investec_uuid"]


def _stored(**overrides):
    values = dict(
        id=1,
        transaction_date=datetime(2026, 12, 17),
        transaction_type="DEBIT",
        amount=200.0,
        description="VILLAGE IDIOT",
        running_balance=1000.0,
        investec_uuid=legacy_transaction_uuid(_txn()),
        investec_native_uuid=None,
        investec_posted_order=None,
        occurrence_index=1,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def test_later_identical_charge_with_new_running_balance_is_not_collapsed():
    first = _stored()
    later = assign_occurrences([_txn(runningBalance=800.0)])[0]
    matched = match_existing_transaction(later, [first], set(), "acc-1")
    assert matched is None
    assert next_occurrence_index([first], later["fingerprint"], "acc-1") == 2


def test_resync_of_same_running_balance_matches_existing_row():
    first = _stored()
    again = assign_occurrences([_txn(runningBalance=1000.0)])[0]
    matched = match_existing_transaction(again, [first], set(), "acc-1")
    assert matched is first


def test_long_descriptions_sharing_first_50_chars_get_distinct_uuids():
    prefix = "A" * 50
    assigned = assign_occurrences(
        [
            _txn(description=prefix + " ONE", runningBalance=900),
            _txn(description=prefix + " TWO", runningBalance=800),
        ]
    )
    assert assigned[0]["investec_uuid"] != assigned[1]["investec_uuid"]


def test_stored_debit_is_not_matched_to_incoming_credit():
    debit = _stored(description="TRANSFER", amount=500.0, running_balance=None)
    credit = assign_occurrences(
        [_txn(type="CREDIT", description="TRANSFER", amount=500.0, runningBalance=None)]
    )[0]
    matched = match_existing_transaction(credit, [debit], set(), "acc-1")
    assert matched is None
