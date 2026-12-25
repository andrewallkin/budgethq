"""Regression tests for issue #116: legacy rows re-inserted as occurrence 2
and the smaller leftovers from PR #115."""
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.investec_sync import _backfill_identity, _ingest_posted_transactions
from app.investec_transaction_identity import legacy_transaction_uuid
from app.pending_transactions import _apply_pending_funding, _expire_missing_or_stale
from app.routers.external_investec import ExternalSyncRequest, _resolve_sync_range
from app.utils import get_sast_now

SHAUN_UUID = "39128202612230002725"


def _shaun_payload(running_balance=-541.03):
    return {
        "accountId": "acc-1",
        "transactionDate": "2026-12-23",
        "type": "DEBIT",
        "amount": -220.0,
        "description": "SHAUN DRINKS",
        "postingDate": "2026-12-23",
        "runningBalance": running_balance,
        "uuid": SHAUN_UUID,
        "postedOrder": 42,
    }


def _legacy_shaun_row(running_balance=-320.83):
    return SimpleNamespace(
        id=1417,
        transaction_date=datetime(2026, 12, 23),
        transaction_type="DEBIT",
        amount=-220.0,
        description="SHAUN DRINKS",
        running_balance=running_balance,
        investec_uuid=legacy_transaction_uuid(_shaun_payload()),
        investec_native_uuid=None,
        investec_posted_order=None,
        occurrence_index=1,
        category=None,
        category_source=None,
        user_corrected=False,
        ai_category_confidence=None,
        applied_rule_id=None,
        hidden=False,
    )


def _fake_db():
    db = MagicMock()
    db.begin_nested.return_value = MagicMock()
    return db


@patch("app.investec_sync.apply_pending_annotations_to_posted")
@patch("app.investec_sync.rule_matching.get_matching_rule", return_value=None)
@patch("app.investec_sync._posted_rows_for_account")
def test_shaun_scenario_synced_twice_yields_one_row(mock_rows, mock_rule, mock_apply):
    """Legacy row with a recalculated running balance is matched, not re-inserted."""
    stored = _legacy_shaun_row()
    mock_rows.return_value = [stored]
    db = _fake_db()
    user = SimpleNamespace(id=1, pending_hold_expiry_days=14)
    account = SimpleNamespace(id=10, investec_account_id="acc-1")

    new_count, _, skipped = _ingest_posted_transactions(
        db, user, account, [_shaun_payload()], []
    )
    assert new_count == 0
    assert skipped == 0
    db.add.assert_not_called()
    # Identity backfilled so later syncs match on native uuid.
    assert stored.investec_native_uuid == SHAUN_UUID
    assert stored.investec_posted_order == 42
    assert stored.running_balance == pytest.approx(-541.03)
    assert stored.occurrence_index == 1

    # Second sync over the same day: still exactly one row.
    new_count, _, _ = _ingest_posted_transactions(
        db, user, account, [_shaun_payload()], []
    )
    assert new_count == 0
    db.add.assert_not_called()


@patch("app.investec_sync.apply_pending_annotations_to_posted")
@patch("app.investec_sync.rule_matching.get_matching_rule", return_value=None)
@patch("app.investec_sync._posted_rows_for_account")
def test_legacy_row_with_two_same_day_charges_stores_both(mock_rows, mock_rule, mock_apply):
    """Genuine same-day repeats are still stored separately when one is legacy."""
    stored = _legacy_shaun_row()
    mock_rows.return_value = [stored]
    db = _fake_db()
    user = SimpleNamespace(id=1, pending_hold_expiry_days=14)
    account = SimpleNamespace(id=10, investec_account_id="acc-1")

    feed = [_shaun_payload(running_balance=800.0), _shaun_payload(running_balance=600.0)]
    new_count, _, _ = _ingest_posted_transactions(db, user, account, feed, [])
    # First occurrence claims the legacy row; second is inserted as occurrence 2.
    assert new_count == 1
    db.add.assert_called_once()
    new_txn = db.add.call_args[0][0]
    assert new_txn.occurrence_index == 2
    legacy = legacy_transaction_uuid(_shaun_payload())
    assert new_txn.investec_uuid != legacy
    assert stored.occurrence_index == 1
    db.add.reset_mock()

    # Resync: still exactly two rows, nothing new.
    mock_rows.return_value = [stored, new_txn]
    new_count, _, _ = _ingest_posted_transactions(db, user, account, feed, [])
    assert new_count == 0
    db.add.assert_not_called()


def test_backfill_identity_refreshes_running_balance_and_backfills():
    row = _legacy_shaun_row()
    assigned = {
        "native_uuid": SHAUN_UUID,
        "posted_order": 42,
        "occurrence_index": 1,
        "api_txn": {"runningBalance": -541.03},
    }
    _backfill_identity(row, assigned)
    assert row.investec_native_uuid == SHAUN_UUID
    assert row.investec_posted_order == 42
    assert row.occurrence_index == 1
    assert row.running_balance == pytest.approx(-541.03)

    # Refreshing again with the same balance does not drift it.
    _backfill_identity(row, assigned)
    assert row.running_balance == pytest.approx(-541.03)


def test_pending_funding_with_both_ids_returns_400():
    annotation = SimpleNamespace(
        funded_by_manual_account_id=None,
        funded_by_investec_account_id=None,
        funded_amount=None,
    )
    db = MagicMock()
    with pytest.raises(HTTPException) as exc:
        _apply_pending_funding(
            db, 1, annotation,
            {"funded_by_manual_account_id": 3, "funded_by_investec_account_id": 4},
        )
    assert exc.value.status_code == 400


def test_pending_funding_switch_source_still_allowed():
    annotation = SimpleNamespace(
        funded_by_manual_account_id=None,
        funded_by_investec_account_id=4,
        funded_amount=None,
    )
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(is_archived=False)
    _apply_pending_funding(db, 1, annotation, {"funded_by_manual_account_id": 3})
    assert annotation.funded_by_manual_account_id == 3
    assert annotation.funded_by_investec_account_id is None


def test_expire_missing_hold_clears_restored_at():
    annotation = SimpleNamespace(
        id=5,
        pending_key="abc",
        status="pending",
        restored_at=get_sast_now(),
        first_seen_at=None,
        transaction_date=datetime(2026, 12, 1),
    )
    db = MagicMock()
    annotation_query = MagicMock()
    annotation_query.filter.return_value.all.return_value = [annotation]
    row_query = MagicMock()
    row_query.filter.return_value.first.return_value = None
    db.query.side_effect = [annotation_query, row_query]

    user = SimpleNamespace(id=1, pending_hold_expiry_days=14)
    account = SimpleNamespace(id=10)
    _expire_missing_or_stale(db, user, account, seen_keys=set())

    assert annotation.status == "expired"
    assert annotation.restored_at is None


def test_external_sync_accepts_current_sast_day():
    today = get_sast_now().date()
    start, end = _resolve_sync_range(
        ExternalSyncRequest(
            from_date=(today - timedelta(days=5)).isoformat(),
            to_date=today.isoformat(),
        )
    )
    assert end == today.isoformat()
