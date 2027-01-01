"""Tests for issue #118: the 'donations' expense category."""
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app import auth, database
from app.routers import external_budget, investec
from app.transaction_categories import (
    BUDGET_TRANSACTION_CATEGORIES,
    VALID_TRANSACTION_CATEGORIES,
    category_label,
    is_valid_category,
)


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
