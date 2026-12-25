"""Regression tests for the 24 Dec 2026 issue batch."""
import sys
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.routers.external_investec import ExternalSyncRequest, _resolve_sync_range
from app.transaction_budget_summary import compute_actual_spending
from app.transaction_links import effective_debit_amount, goalsave_funded_amount


class _Txn:
    def __init__(self, **kwargs):
        self.id = kwargs.get("id")
        self.category = kwargs.get("category", "groceries")
        self.transaction_type = kwargs.get("transaction_type", "DEBIT")
        self.amount = kwargs.get("amount", 0.0)
        self.hidden = kwargs.get("hidden", False)
        self.status = kwargs.get("status", "POSTED")
        self.funded_by_manual_account_id = kwargs.get("funded_by_manual_account_id")
        self.funded_by_investec_account_id = kwargs.get("funded_by_investec_account_id")
        self.funded_amount = kwargs.get("funded_amount")


class _Link:
    def __init__(self, debit_id, amount):
        self.debit_transaction_id = debit_id
        self.amount = amount


def test_links_plus_funding_cannot_reduce_another_debit():
    debit_a = _Txn(id=1, amount=1000.0, funded_by_manual_account_id=9, funded_amount=600.0)
    debit_b = _Txn(id=2, amount=500.0)
    totals = compute_actual_spending([debit_a, debit_b], [_Link(1, 600.0)])
    assert totals["groceries"] == 500.0
    assert effective_debit_amount(debit_a, [_Link(1, 600.0)]) == 0.0


def test_investec_funding_excludes_partial_amount():
    debit = _Txn(id=1, amount=1000.0, funded_by_investec_account_id=4, funded_amount=250.0)
    assert goalsave_funded_amount(debit) == 250.0
    totals = compute_actual_spending([debit])
    assert totals["groceries"] == 750.0


def test_sync_range_rejects_reversed_and_oversized_windows():
    with pytest.raises(HTTPException) as reversed_range:
        _resolve_sync_range(ExternalSyncRequest(from_date="2026-12-10", to_date="2026-12-01"))
    assert reversed_range.value.status_code == 400

    with pytest.raises(HTTPException) as too_large:
        _resolve_sync_range(ExternalSyncRequest(from_date="2025-01-01", to_date="2026-12-01"))
    assert too_large.value.status_code == 400

    with pytest.raises(HTTPException) as bad_format:
        _resolve_sync_range(ExternalSyncRequest(from_date="10-12-2026", to_date="2026-12-11"))
    assert bad_format.value.status_code == 400


def test_sync_range_accepts_six_month_backfill():
    start, end = _resolve_sync_range(ExternalSyncRequest(months=6))
    assert start is not None and end is not None
    assert (date.fromisoformat(end) - date.fromisoformat(start)).days == 180


def test_pending_override_clears_applied_rule_id():
    from app.pending_transactions import apply_pending_annotations_to_posted

    posted = SimpleNamespace(
        id=11,
        category="entertainment",
        category_source="rule",
        applied_rule_id=7,
        user_corrected=False,
        funded_by_manual_account_id=None,
        funded_by_investec_account_id=None,
        funded_amount=None,
        note=None,
        transaction_type="DEBIT",
        amount=60.0,
        description="HIGHBERRY",
        transaction_date=datetime(2026, 12, 16),
    )
    annotation = SimpleNamespace(
        category="dining_takeaways",
        funded_by_manual_account_id=None,
        funded_by_investec_account_id=None,
        funded_amount=None,
        note=None,
        status="pending",
        matched_transaction_id=None,
        pending_key="abc",
    )
    pending_row = SimpleNamespace(
        transaction_type="DEBIT",
        amount=60.0,
        description="HIGHBERRY",
        transaction_date=datetime(2026, 12, 16),
    )
    db = MagicMock()
    db.query.return_value.filter.return_value.all.return_value = [annotation]
    db.query.return_value.filter.return_value.first.return_value = pending_row

    apply_pending_annotations_to_posted(db, SimpleNamespace(id=1), SimpleNamespace(id=2), posted)
    assert posted.category == "dining_takeaways"
    assert posted.category_source == "pending"
    assert posted.applied_rule_id is None
