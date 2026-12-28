# tests/test_external_budget_api.py
"""Tests for external budget summary/comparison and taxonomy endpoints."""
import sys
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app import auth, database, models
from app.budget_plans import ResolvedPlan
from app.routers import external_budget
from app.routers.external import router as investments_router


def _make_client(db: MagicMock, user=None) -> TestClient:
    app = FastAPI()
    app.include_router(external_budget.router, prefix="/api", dependencies=[])
    # investments router included so the write-403 behavior can be probed later if needed
    app.include_router(investments_router, prefix="/api", dependencies=[])

    def override_get_db():
        yield db

    app.dependency_overrides[database.get_db] = override_get_db
    if user is not None:

        async def override_user():
            return user

        app.dependency_overrides[auth.get_user_from_external_api_key] = override_user
    return TestClient(app)


class TestCategoriesEndpoint:
    def test_categories_shape_and_budget_linkable(self):
        client = _make_client(MagicMock(), user=MagicMock(id=1))
        response = client.get("/api/external/categories")
        assert response.status_code == 200
        rows = response.json()["categories"]
        by_slug = {c["slug"]: c for c in rows}
        assert by_slug["groceries"]["group"] == "expense"
        assert "supermarkets" in by_slug["groceries"]["description"]
        assert by_slug["groceries"]["budget_linkable"] is True
        assert by_slug["salary"]["budget_linkable"] is False
        assert by_slug["uncategorized"]["group"] == "neutral"


def _plan(**overrides) -> ResolvedPlan:
    values = dict(
        period_end_year=2026,
        period_end_month=10,
        plan_source="saved",
        source_period_end_year=None,
        source_period_end_month=None,
        editable=True,
        start_day=22,
        legacy_salary=0.0,
        lines=[],
    )
    values.update(overrides)
    return ResolvedPlan(**values)


class TestBudgetSummary:
    def test_summary_falls_back_to_budget_salary_without_payslips(self):
        user = MagicMock(id=1)
        plan = _plan(legacy_salary=48000.0)

        with patch("app.routers.external_budget.monthly_budget_income_for_user", return_value=None), \
             patch("app.routers.external_budget.load_resolved_plan", return_value=plan), \
             patch("app.routers.external_budget.get_current_period_for_user",
                   return_value=(date(2026, 9, 22), date(2026, 10, 21), 2026, 10)):
            client = _make_client(MagicMock(), user=user)
            response = client.get("/api/external/budget/summary")

        assert response.status_code == 200
        body = response.json()
        assert body["income"] == 48000.0
        assert body["income_payslip_year"] is None
        assert body["income_payslip_month"] is None
        assert body["income_skipped_additional"] is False

    def test_summary_splits_excluded_items(self):
        user = MagicMock(id=1)
        income = MagicMock(amount=45000.0, year=2026, month=9, skipped_additional=True)
        needs = [
            models.BudgetCategory(id=1, type="needs", name="Groceries", amount=7000.0,
                                  transaction_category="groceries", excluded=False),
            models.BudgetCategory(id=2, type="savings", name="TFSA", amount=4000.0,
                                  transaction_category="savings", excluded=True),
        ]
        plan = _plan(lines=needs)

        with patch("app.routers.external_budget.monthly_budget_income_for_user", return_value=income), \
             patch("app.routers.external_budget.load_resolved_plan", return_value=plan), \
             patch("app.routers.external_budget.get_current_period_for_user",
                   return_value=(date(2026, 9, 22), date(2026, 10, 21), 2026, 10)):
            client = _make_client(MagicMock(), user=user)
            response = client.get("/api/external/budget/summary")

        assert response.status_code == 200
        body = response.json()
        assert body["income"] == 45000.0 and body["income_skipped_additional"] is True
        assert body["budget_period_start_day"] == 22
        assert body["current_period"]["from_date"] == "2026-09-22"
        assert [i["name"] for i in body["excluded_items"]] == ["TFSA"]
        assert body["expected_totals"]["needs"] == 7000.0
        assert body["expected_totals"]["savings"] == 0.0  # excluded TFSA never contributes


class TestBudgetSummaryOrder:
    def test_items_follow_saved_order_with_position(self):
        user = MagicMock(id=1)
        income = MagicMock(amount=45000.0, year=2026, month=9, skipped_additional=False)
        # Stored order differs from id order: positions drive the display order.
        lines = [
            models.BudgetCategory(id=3, type="needs", name="Food", amount=50.0,
                                  transaction_category="groceries", excluded=False, position=0),
            models.BudgetCategory(id=1, type="needs", name="Rent", amount=100.0,
                                  transaction_category="bills", excluded=False, position=1),
            models.BudgetCategory(id=4, type="wants", name="Coffee", amount=20.0,
                                  transaction_category="coffee", excluded=False, position=0),
            models.BudgetCategory(id=2, type="savings", name="TFSA", amount=400.0,
                                  transaction_category="savings", excluded=True, position=0),
        ]
        plan = _plan(lines=lines)

        with patch("app.routers.external_budget.monthly_budget_income_for_user", return_value=income), \
             patch("app.routers.external_budget.load_resolved_plan", return_value=plan), \
             patch("app.routers.external_budget.get_current_period_for_user",
                   return_value=(date(2026, 9, 22), date(2026, 10, 21), 2026, 10)):
            client = _make_client(MagicMock(), user=user)
            response = client.get("/api/external/budget/summary")

        assert response.status_code == 200
        body = response.json()
        included = body["included_items"]
        assert [(i["name"], i["position"], i["id"]) for i in included] == [
            ("Food", 0, 3),
            ("Rent", 1, 1),
            ("Coffee", 0, 4),
        ]
        excluded = body["excluded_items"]
        assert [(i["name"], i["position"], i["id"]) for i in excluded] == [("TFSA", 0, 2)]


class TestBudgetComparison:
    def test_comparison_delegates_and_matches_service_rows(self):
        user = MagicMock(id=1)
        budget = MagicMock(id=5, budget_period_start_day=1)
        budget_query = MagicMock()
        budget_query.filter.return_value.first.return_value = budget

        class _Row:
            category_key, label = "groceries", "Groceries"
            budgeted, actual, remaining = 7000.0, 7450.50, -450.50

        class _Summary:
            rows = [_Row()]
            total_budgeted, total_spent, remaining = 34200.0, 36100.0, -1900.0
            unlinked_refund_total = 500.0
            unlinked_reimbursement_total = 0.0
            linked_offset_total = 320.0
            linked_refund_reimbursement_offset_total = 320.0
            linked_savings_funding_total = 0.0
            linked_pass_through_total = 0.0
            goal_save_funded_total = 0.0
            tiers = {
                "fixed": {"budgeted": 0.0, "spent": 0.0, "remaining": 0.0, "rows": []},
                "disposable": {"budgeted": 7000.0, "spent": 7450.50, "remaining": -450.50, "rows": []},
            }

        db = MagicMock()
        db.query.side_effect = [budget_query]
        txn_query = MagicMock()
        txn_query.all.return_value = []

        with patch("app.budget_period.resolve_period_dates",
                   return_value=(date(2026, 9, 22), date(2026, 10, 21))), \
             patch("app.budget_period.load_transactions_overridden_into_period", return_value=[]), \
             patch("app.routers.external_budget.build_transactions_query", return_value=txn_query), \
             patch("app.routers.external_budget.build_budget_comparison", return_value=_Summary()):
            client = _make_client(db, user=user)
            response = client.get("/api/external/budget/comparison", params={"period": "2026-10"})

        assert response.status_code == 200
        body = response.json()
        assert body["period"]["year"] == 2026 and body["period"]["month"] == 10
        assert body["rows"][0] == {"category_key": "groceries", "label": "Groceries",
                                   "budgeted": 7000.0, "actual": 7450.50, "remaining": -450.50}
        assert body["totals"] == {"budgeted": 34200.0, "spent": 36100.0, "remaining": -1900.0}
        assert body["refunds"]["linked_offset_total"] == 320.0
        # build_budget_comparison received the period transactions
        assert txn_query.all.called

    def test_comparison_no_budget_returns_zeros(self):
        user = MagicMock(id=1)
        budget_query = MagicMock()
        budget_query.filter.return_value.first.return_value = None
        db = MagicMock()
        db.query.side_effect = [budget_query]
        txn_query = MagicMock()
        txn_query.all.return_value = []

        with patch("app.routers.external_budget.get_current_period_for_user",
                   return_value=(date(2026, 10, 1), date(2026, 10, 31), 2026, 10)), \
             patch("app.budget_period.load_transactions_overridden_into_period", return_value=[]), \
             patch("app.routers.external_budget.build_transactions_query", return_value=txn_query), \
             patch("app.routers.external_budget.build_budget_comparison", return_value=None):
            client = _make_client(db, user=user)
            response = client.get("/api/external/budget/comparison")

        body = response.json()
        assert body["rows"] == []
        assert body["totals"] == {"budgeted": 0.0, "spent": 0.0, "remaining": 0.0}

    def test_comparison_rejects_malformed_and_out_of_range_period(self):
        user = MagicMock(id=1)
        budget = MagicMock(id=5, budget_period_start_day=1)
        budget_query = MagicMock()
        budget_query.filter.return_value.first.return_value = budget
        db = MagicMock()
        # return_value (not side_effect): the same Budget query must answer
        # every request in the loop below.
        db.query.return_value = budget_query

        with patch("app.routers.external_budget.build_transactions_query") as txn_query, \
             patch("app.routers.external_budget.build_budget_comparison"):
            client = _make_client(db, user=user)
            for period in ["2026-10-15", "junk", "2026", "2026-13", "1900-01"]:
                response = client.get("/api/external/budget/comparison", params={"period": period})
                assert response.status_code == 400, period
                assert response.json()["detail"] == "period must be YYYY-MM", period

        assert not txn_query.called


class TestDocsEndpoint:
    def test_docs_endpoint_serves_markdown(self):
        client = _make_client(MagicMock())
        with patch("app.routers.external_budget._DOCS_CANDIDATES", (Path(__file__).resolve().parent.parent / "docs" / "external-budget-transactions-api.md",)):
            response = client.get("/api/external/budget-transactions/docs")
        assert response.status_code == 200
        assert "text/markdown" in response.headers["content-type"]
        assert "budgethq.andrewallkin.com" in response.text
