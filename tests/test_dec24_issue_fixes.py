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
        note=None,
        transaction_type="DEBIT",
        amount=60.0,
        description="HIGHBERRY",
        transaction_date=datetime(2026, 12, 16),
    )
    annotation = SimpleNamespace(
        category="dining_takeaways",
        waiting_for_cover=True,
        waiting_for_cover_note="Irregular Costs",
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
    assert posted.waiting_for_cover is True
    assert posted.waiting_for_cover_note == "Irregular Costs"
