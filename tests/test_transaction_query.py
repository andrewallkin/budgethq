"""Unit tests for category labels and the transactions query."""
import sys
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.transaction_categories import category_label
from app.transaction_query import build_transactions_query


class TestCategoryLabel:
    def test_null_category_returns_uncategorized(self):
        assert category_label(None) == "Uncategorized"

    def test_known_category_returns_label(self):
        assert category_label("groceries") == "Groceries"

    def test_transfers_label(self):
        assert category_label("transfers") == "Transfers"

    def test_reimbursements_label(self):
        assert category_label("reimbursements") == "Reimbursements"


class TestBuildTransactionsQuery:
    def _mock_db_chain(self):
        db = MagicMock()
        query = MagicMock()
        db.query.return_value = query
        query.filter.return_value = query
        query.order_by.return_value = query
        return db, query

    def test_scopes_to_user(self):
        db, query = self._mock_db_chain()
        build_transactions_query(db, user_id=42)
        db.query.assert_called_once()
        query.filter.assert_called()

    def test_multi_account_filter(self):
        db, query = self._mock_db_chain()
        build_transactions_query(db, user_id=1, account_ids=[2, 3])
        assert query.filter.call_count >= 2

    def test_exclude_transfers_adds_extra_filter(self):
        db, query = self._mock_db_chain()
        build_transactions_query(db, user_id=1, include_transfers=False)
        with_transfers_calls = query.filter.call_count

        db, query = self._mock_db_chain()
        build_transactions_query(db, user_id=1, include_transfers=True)
        without_transfer_filter_calls = query.filter.call_count

        assert with_transfers_calls == without_transfer_filter_calls + 1
