"""Phase 1 banking UI backend behaviour."""
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app import transaction_mutations, transaction_notes


def test_include_dismissed_filter_uses_pending_and_dismissed_only():
    db = MagicMock()
    query = MagicMock()
    db.query.return_value = query
    query.filter.return_value = query
    query.all.return_value = []

    from app.pending_transactions import list_pending_annotations

    list_pending_annotations(db, 1, include_dismissed=True)
    filter_args = [call.args[0] for call in query.filter.call_args_list]
    combined = " ".join(str(arg) for arg in filter_args).lower()
    assert "status in" in combined


def test_note_length_validation():
    with pytest.raises(HTTPException) as exc:
        transaction_notes.clean_transaction_note("x" * 256)
    assert exc.value.status_code == 422


def test_mark_hidden_reviewed_sets_timestamp():
    db = MagicMock()
    txn = MagicMock()
    txn.hidden = True
    txn.hidden_reviewed_at = None
    db.query.return_value.filter.return_value.all.return_value = [txn]
    transaction_mutations.mark_hidden_reviewed(db, 1, [5])
    assert txn.hidden_reviewed_at is not None
    db.commit.assert_called_once()


def test_restore_hidden_clears_flags():
    db = MagicMock()
    txn = MagicMock()
    txn.hidden = True
    txn.hidden_reviewed_at = object()
    db.query.return_value.filter.return_value.first.return_value = txn
    transaction_mutations.restore_hidden_transaction(db, 1, 5)
    assert txn.hidden is False
    assert txn.hidden_reviewed_at is None