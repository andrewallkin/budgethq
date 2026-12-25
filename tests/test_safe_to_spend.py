"""Safe-to-spend math stays on disposable budget, never bank available balance."""
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.transaction_budget_summary import build_safe_to_spend


class _Txn:
    def __init__(self, amount=-50.0, category="dining_takeaways", hidden=False):
        self.amount = amount
        self.category = category
        self.transaction_type = "DEBIT"
        self.hidden = hidden
        self.funded_by_manual_account_id = None
        self.funded_amount = None
        self.status = "PENDING"


def test_safe_to_spend_subtracts_pending_disposable_and_ignores_hidden():
    summary = MagicMock()
    summary.tiers = {
        "disposable": {"budgeted": 17000.0, "spent": 4000.0, "remaining": 13000.0},
        "fixed": {"budgeted": 8000.0, "spent": 5000.0, "remaining": 3000.0},
    }
    with patch("app.transaction_budget_summary.build_budget_comparison", return_value=summary), patch(
        "app.transaction_budget_summary._category_tier_shares",
        return_value={
            "dining_takeaways": {"disposable": 1.0, "fixed": 0.0},
            "bills": {"disposable": 0.0, "fixed": 1.0},
        },
    ):
        payload = build_safe_to_spend(
            MagicMock(),
            1,
            [],
            [_Txn(), _Txn(hidden=True), _Txn(amount=-200.0, category="bills")],
            2026,
            12,
        )
    assert payload["pending_disposable_spend"] == 50.0
    assert payload["safe_to_spend"] == 12950.0
    assert payload["upcoming_committed_unpaid"] == 3000.0
    assert "available_balance" not in payload


def test_safe_to_spend_without_budget_does_not_go_negative():
    with patch("app.transaction_budget_summary.build_budget_comparison", return_value=None), patch(
        "app.transaction_budget_summary._category_tier_shares",
        return_value={"dining_takeaways": {"disposable": 1.0, "fixed": 0.0}},
    ):
        payload = build_safe_to_spend(MagicMock(), 1, [], [_Txn()], 2026, 12)
    assert payload["budget_available"] is False
    assert payload["pending_disposable_spend"] == 50.0
    assert payload["safe_to_spend"] == 0.0
