"""Tests for issue #118: the 'donations' expense category."""
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app import auth, database
from app.routers import external_budget, investec
from app.transaction_budget_summary import (
    COMPARISON_CATEGORIES,
    FIXED_DEFAULT_CATEGORIES,
    _category_tier_shares,
    _line_tier,
    build_budget_comparison,
    compute_actual_spending,
)
from app.transaction_categories import (
    BUDGET_TRANSACTION_CATEGORIES,
    VALID_TRANSACTION_CATEGORIES,
    category_label,
    is_valid_category,
)


class _Txn:
    def __init__(self, id=1, amount=-100.0, category="donations", txn_type="DEBIT",
                 hidden=False, status="POSTED", splits=None):
        self.id = id
        self.amount = amount
        self.category = category
        self.transaction_type = txn_type
        self.hidden = hidden
        self.status = status
        self.splits = splits or []
        self.funded_by_manual_account_id = None
        self.funded_by_investec_account_id = None
        self.funded_amount = None
        self.transaction_date = datetime(2026, 12, 26)


class _Split:
    def __init__(self, category, amount, funded_by_manual_account_id=None):
        self.category = category
        self.amount = amount
        self.funded_by_manual_account_id = funded_by_manual_account_id
        self.funded_by_investec_account_id = None




def test_donations_slug_is_valid_and_budget_linkable():
    assert "donations" in VALID_TRANSACTION_CATEGORIES
    assert "donations" in BUDGET_TRANSACTION_CATEGORIES
    assert is_valid_category("donations")
    assert not is_valid_category("donationss")
    assert not is_valid_category("donation")


def test_donations_taxonomy_metadata():
    from app import transaction_categories as tc

    assert tc.CATEGORY_LABELS["donations"] == "Donations"
    assert "Charitable giving" in tc.CATEGORY_DESCRIPTIONS["donations"]
    assert "BackaBuddy" in tc.CATEGORY_EXAMPLES["donations"]
    # Irregular is for gifts to people you know, not charitable giving.
    assert "gifts to people you know" in tc.CATEGORY_DESCRIPTIONS["irregular"]
    assert tc.CATEGORY_LABELS["irregular"] == "Irregular"
    assert category_label("donations") == "Donations"


def test_categorizer_prompt_picks_up_donations():
    from app.transaction_categorizer import TransactionCategorization, TransactionCategorizer

    assert "donations" in TransactionCategorizer.CATEGORIES
    assert "donations" in TransactionCategorization.model_fields["category"].description
    prompt = TransactionCategorizer(api_key="k", db=MagicMock())._build_system_prompt()
    assert "**donations**" in prompt


def test_donations_counts_in_actual_spending_and_nets_linked_refund():
    totals = compute_actual_spending([_Txn()], [])
    assert totals["donations"] == 100.0

    # A linked refund credit offsets the donations debit.
    link = SimpleNamespace(debit_transaction_id=1, amount=40.0)
    totals = compute_actual_spending([_Txn()], [link])
    assert totals["donations"] == 60.0


def test_donations_debit_without_budget_line_is_disposable_and_unbudgeted():
    db = MagicMock()
    # Groceries budget line only — the donations debit is unbudgeted.
    plan = SimpleNamespace(
        legacy_salary=None,
        lines=[SimpleNamespace(excluded=False, transaction_category="groceries",
                               amount=1000.0, allocation_tier=None, type="needs")],
    )
    db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(id=1)

    txn = _Txn()
    with patch("app.transaction_budget_summary.load_user_transaction_links", return_value=[]), \
         patch("app.transaction_splits.load_splits_by_transaction", return_value={}), \
         patch("app.transaction_budget_summary.load_resolved_plan", return_value=plan), \
         patch("app.transaction_budget_summary.monthly_budget_income_for_user", return_value=None):
        summary = build_budget_comparison(db, 1, [txn], 2026, 12)
        shares = _category_tier_shares(db, 1, 2026, 12)

    assert "donations" in COMPARISON_CATEGORIES
    assert shares["donations"] == {"fixed": 0.0, "disposable": 1.0}
    assert summary is not None
    donations_rows = [row for row in summary.rows if row.category_key == "donations"]
    assert len(donations_rows) == 1
    assert donations_rows[0].budgeted == 0.0
    assert donations_rows[0].actual == 100.0
    # The unbudgeted donation still counts in total spent.
    assert summary.total_spent == 100.0


def test_donations_budget_line_defaults_to_disposable_tier():
    line = SimpleNamespace(transaction_category="donations", allocation_tier=None, type="needs")
    assert _line_tier(line) == "disposable"
    # A fixed/committed charity debit order stays on whatever tier the user set.
    line_fixed = SimpleNamespace(transaction_category="donations", allocation_tier="fixed", type="needs")
    assert _line_tier(line_fixed) == "fixed"
    assert "donations" not in FIXED_DEFAULT_CATEGORIES


def test_donations_split_across_categories():
    # Race entry: R300 entry fee (irregular) + R200 charity add-on (donations).
    splits = [_Split("irregular", 300.0), _Split("donations", 200.0)]
    txn = _Txn(amount=-500.0, category="irregular", splits=splits)
    totals = compute_actual_spending([txn], [], {txn.id: splits})
    assert totals["donations"] == 200.0
    assert totals["irregular"] == 300.0


def test_budget_line_with_donations_rolls_up_in_comparison():
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(id=1)
    plan = SimpleNamespace(
        legacy_salary=None,
        lines=[SimpleNamespace(excluded=False, transaction_category="donations", amount=500.0,
                               allocation_tier=None, type="wants")],
    )
    with patch("app.transaction_budget_summary.load_user_transaction_links", return_value=[]), \
         patch("app.transaction_splits.load_splits_by_transaction", return_value={}), \
         patch("app.transaction_budget_summary.load_resolved_plan", return_value=plan), \
         patch("app.transaction_budget_summary.monthly_budget_income_for_user", return_value=None):
        summary = build_budget_comparison(db, 1, [], 2026, 12)
    rows = {row.category_key: row for row in summary.rows}
    assert rows["donations"].budgeted == 500.0
    assert rows["donations"].actual == 0.0
    assert rows["donations"].remaining == 500.0


def test_external_categories_endpoint_lists_donations():
    db = MagicMock()
    app = FastAPI()
    app.include_router(external_budget.router, prefix="/api")

    def override_get_db():
        yield db

    app.dependency_overrides[database.get_db] = override_get_db

    async def override_user():
        return MagicMock(id=1)

    app.dependency_overrides[auth.get_user_from_external_api_key] = override_user
    client = TestClient(app)
    response = client.get("/api/external/categories")
    assert response.status_code == 200
    by_slug = {c["slug"]: c for c in response.json()["categories"]}
    assert by_slug["donations"]["label"] == "Donations"
    assert by_slug["donations"]["group"] == "expense"
    assert by_slug["donations"]["budget_linkable"] is True


def _patch_client(db):
    app = FastAPI()
    app.include_router(external_budget.router, prefix="/api")

    def override_get_db():
        yield db

    app.dependency_overrides[database.get_db] = override_get_db

    async def override_user():
        return MagicMock(id=1)

    async def override_write_user():
        return MagicMock(id=1)

    app.dependency_overrides[auth.get_user_from_external_api_key] = override_user
    app.dependency_overrides[auth.get_user_from_external_api_key_write] = override_write_user
    return TestClient(app)


def test_patch_transaction_category_accepts_donations():
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = MagicMock(id=9)
    with patch("app.routers.external_budget.set_transaction_category", return_value=MagicMock(id=9)) as setter, \
         patch("app.routers.external_budget.get_links_for_transaction", return_value=[]), \
         patch("app.routers.external_budget.payload_for_transaction",
               return_value={"id": 9, "category": "donations"}):
        client = _patch_client(db)
        response = client.patch("/api/external/transactions/9/category", json={"category": "donations"})
    assert response.status_code == 200
    assert response.json()["category"] == "donations"
    assert setter.call_args.args == (db, 1, 9, "donations")


def test_patch_transaction_category_rejects_unknown_slug():
    db = MagicMock()
    client = _patch_client(db)
    response = client.patch("/api/external/transactions/9/category", json={"category": "charity"})
    assert response.status_code == 400


def test_rule_create_accepts_donations():
    db = MagicMock()
    app = FastAPI()
    app.include_router(investec.router)

    def override_get_db():
        yield db

    app.dependency_overrides[database.get_db] = override_get_db

    async def override_user():
        return MagicMock(id=1)

    app.dependency_overrides[auth.get_current_user] = override_user
    created = SimpleNamespace(
        id=3, pattern="backabuddy", category="donations", priority=5,
        transaction_type="DEBIT", account_id=None, amount_min=None, amount_max=None,
        user_id=1, is_active=True, usage_count=0, created_from_correction=False,
    )
    with patch("app.rule_matching.validate_rule_pattern"), \
         patch("app.routers.investec._validate_rule_account"), \
         patch("app.routers.investec._validate_rule_amounts"), \
         patch("app.routers.investec.models.CategorizationRule", MagicMock(return_value=created)):
        client = TestClient(app)
        response = client.post(
            "/api/investec/rules",
            json={"pattern": "backabuddy", "category": "donations", "priority": 5},
        )
    assert response.status_code == 201
    assert response.json()["category"] == "donations"

    db = MagicMock()
    app = FastAPI()
    app.include_router(investec.router)

    def override_get_db():
        yield db

    app.dependency_overrides[database.get_db] = override_get_db
    app.dependency_overrides[auth.get_current_user] = override_user
    client = TestClient(app)
    response = client.post(
        "/api/investec/rules",
        json={"pattern": "backabuddy", "category": "charity", "priority": 5},
    )
    assert response.status_code == 400
    assert "Invalid category" in response.json()["detail"]
