"""The budget calculation behind every page, the API and the PDF (issue #126)."""
import json
from datetime import date, datetime, timezone

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from .money_db import MoneyDb, january, pending

from app import auth, budget_gate, database, models  # noqa: E402
from app.budget_figures import period_figures, safe_to_spend, tier_shares  # noqa: E402
from app.routers import budget, external_budget  # noqa: E402
from app.transaction_mutations import set_period_override  # noqa: E402

TODAY = date(2026, 12, 31)


@pytest.fixture
def money():
    return MoneyDb()


def figures(money, year=2027, month=1):
    return period_figures(money.db, money.user, year, month, TODAY)


def rows(result):
    return {row["category_key"]: row for row in result["rows"]}


def client(money):
    app = FastAPI()
    app.include_router(budget.router, prefix="/api")
    app.include_router(external_budget.router, prefix="/api")
    app.dependency_overrides[database.get_db] = lambda: money.db
    for dependency in (
        auth.get_current_user,
        auth.get_user_from_external_api_key,
        auth.get_user_from_external_api_key_write,
    ):
        app.dependency_overrides[dependency] = lambda: money.user
    return TestClient(app)


# --- The worked example --------------------------------------------------------


def test_worked_example_to_the_cent(money):
    january(money)
    result = figures(money)
    assert (result["budget"], result["extra_money_in"], result["spent"], result["left_to_spend"]) == (
        41302.78, 0.0, 14003.92, 27298.86,
    )
    fixed, disposable = result["tiers"]["fixed"], result["tiers"]["disposable"]
    assert (fixed["budgeted"], fixed["spent"], fixed["remaining"]) == (24177.78, 8094.53, 16083.25)
    assert (disposable["budgeted"], disposable["spent"], disposable["remaining"]) == (17125.0, 5909.39, 11215.61)
    by_category = rows(result)
    assert by_category["household_home"]["actual"] == 900.0
    assert by_category["bills"]["actual"] == 2894.53
    assert by_category["loan_repayment"]["actual"] == 5000.0
    assert "travel_accommodation" not in by_category
    assert result["covers_total"] == 27375.0
    assert result["upcoming_committed_unpaid"] == 16083.25
    assert result["totals"] == {"budgeted": 41302.78, "spent": 14003.92, "remaining": 27298.86}


def test_safe_to_spend_worked_example(money):
    january(money)
    result = safe_to_spend(money.db, money.user, TODAY)
    assert result["pending_disposable_spend"] == 290.0
    assert result["safe_to_spend"] == 10925.61
    assert result["days_left_in_period"] == 19
    assert result["budget_available"] is True


def test_page_and_external_api_return_the_same_figures(money):
    january(money)
    http = client(money)
    page = http.get("/api/budget/comparison", params={"year": 2027, "month": 1})
    external = http.get("/api/external/budget/comparison", params={"period": "2027-01"})
    assert page.status_code == external.status_code == 200
    assert page.json() == external.json()
    assert page.json()["spent"] == 14003.92
    assert http.get("/api/budget/safe-to-spend").json() == http.get("/api/external/budget/safe-to-spend").json()


@pytest.mark.parametrize("period", ["2026-10-15", "junk", "2026", "2026-13", "1900-01"])
def test_external_comparison_rejects_a_bad_period(money, period):
    response = client(money).get("/api/external/budget/comparison", params={"period": period})
    assert (response.status_code, response.json()["detail"]) == (400, "period must be YYYY-MM")


def test_page_comparison_needs_both_parts_of_the_period(money):
    assert client(money).get("/api/budget/comparison", params={"year": 2027}).status_code == 400


# --- Extra money in ------------------------------------------------------------


def test_uncovered_outside_credits_are_extra_money_and_not_budget(money):
    money.plan(2027, 1, ("groceries", 1000.0), ("bills", 500.0, {"allocation_tier": "fixed"}))
    for category in ("refund", "reimbursements", "other_income", "investment_income", None):
        money.credit(10.0, category)
    money.credit(50000.0, "salary")
    money.credit(700.0, "transfers")
    money.credit(8.0, "investment_income", account=money.savings)
    result = figures(money)
    assert result["budget"] == 1500.0
    assert result["extra_money_in"] == 50.0
    assert result["tiers"]["disposable"]["remaining"] == 1050.0
    assert result["tiers"]["fixed"]["remaining"] == 500.0
    assert result["left_to_spend"] == 1550.0


def test_payout_larger_than_its_debit_leaves_the_rest_as_extra_money(money):
    payout = money.credit(550.0, "transfers")
    money.cover(payout, money.debit(483.19, "shopping_clothing"), 483.19)
    result = figures(money)
    assert (result["extra_money_in"], result["spent"]) == (66.81, 0.0)


def test_windfall_moved_to_savings_is_not_extra_money(money):
    windfall = money.credit(3000.0, "other_income")
    move = money.debit(2500.0, "transfers")
    money.cover(windfall, move, 2500.0)
    result = figures(money)
    assert (result["extra_money_in"], result["spent"], result["covers_total"]) == (500.0, 0.0, 2500.0)


def test_cover_counts_in_the_debits_period_and_leaves_the_credits_period(money):
    debit = money.debit(300.0, "groceries", day="2027-01-10")
    credit = money.credit(300.0, "refund", day="2027-01-25")
    money.cover(credit, debit, 200.0)
    first, second = figures(money), figures(money, 2027, 2)
    assert (first["spent"], first["covers_total"], first["extra_money_in"]) == (100.0, 200.0, 0.0)
    assert (second["spent"], second["covers_total"], second["extra_money_in"]) == (0.0, 0.0, 100.0)


def test_credit_repaying_a_frozen_purchase_is_still_extra_money(money):
    old = money.debit(300.0, "groceries", day="2026-12-10")
    credit = money.credit(300.0, "refund")
    money.cover(credit, old, 300.0)
    result = figures(money)
    assert result["extra_money_in"] == 300.0
    assert result["credits"][0]["expenses"][0]["frozen"] is True


def test_one_credit_covers_petrol_and_groceries(money):
    credit = money.credit(500.0, "reimbursements")
    money.cover(credit, money.debit(300.0, "transport"), 300.0)
    money.cover(credit, money.debit(400.0, "groceries"), 200.0)
    result = figures(money)
    assert result["extra_money_in"] == 0.0
    assert rows(result)["groceries"]["actual"] == 200.0
    assert "transport" not in rows(result)


# --- Spent ---------------------------------------------------------------------


def test_only_daily_spending_and_loan_payments_count(money):
    money.debit(100.0, "groceries")
    money.debit(900.0, "transfers")
    money.debit(50.0, "bills", account=money.savings)
    money.debit(640.32, "loan_repayment", account=money.savings)
    money.debit(536.45, "loan_repayment", account=money.loan)
    money.debit(70.0, "bills", account=money.loan)
    result = figures(money)
    assert result["spent"] == 740.32
    assert result["spent_by_category"] == {"groceries": 100.0, "loan_repayment": 640.32}


def test_unbudgeted_and_uncategorised_spending_gets_a_row(money):
    money.plan(2027, 1, ("groceries", 1000.0))
    irregular, unknown = money.debit(404.89, "irregular"), money.debit(20.0)
    money.debit(5.0, "other_income")
    result = figures(money)
    assert rows(result)["irregular"]["actual"] == 404.89
    assert rows(result)["irregular"]["transaction_ids"] == [irregular.id]
    assert rows(result)["uncategorized"]["actual"] == 25.0
    assert unknown.id in rows(result)["uncategorized"]["transaction_ids"]
    assert result["tiers"]["disposable"]["spent"] == 429.89


def test_hidden_and_pending_rows_do_not_count(money):
    money.debit(100.0, "groceries", hidden=True)
    money.debit(100.0, "groceries", status="PENDING")
    money.credit(100.0, "refund", hidden=True)
    result = figures(money)
    assert (result["spent"], result["extra_money_in"]) == (0.0, 0.0)


def test_splits_share_a_cover_by_size_and_skip_transfers(money):
    debit = money.debit(500.0, "irregular")
    money.split(debit, ("entertainment", 300.0), ("donations", 100.0), ("transfers", 100.0))
    money.cover(money.credit(250.0, "refund"), debit, 250.0)
    assert figures(money)["spent_by_category"] == {"entertainment": 150.0, "donations": 50.0}


def test_mixed_category_is_shared_between_tiers(money):
    money.plan(2027, 1, ("bills", 750.0, {"allocation_tier": "fixed"}), ("bills", 250.0))
    money.debit(400.0, "bills")
    result = figures(money)
    assert rows(result)["bills"]["tier"] == "mixed"
    assert (result["tiers"]["fixed"]["spent"], result["tiers"]["disposable"]["spent"]) == (300.0, 100.0)


def test_lines_without_a_tier_use_the_category_default():
    line = models.BudgetCategory(transaction_category="donations", amount=5.0, type="needs")
    assert tier_shares([line])[1]["donations"] == {"fixed": 0.0, "disposable": 1.0}
    assert tier_shares([])[1]["donations"] == {"fixed": 0.0, "disposable": 1.0}
    assert tier_shares([])[1]["bills"] == {"fixed": 1.0, "disposable": 0.0}


def test_period_override_moves_a_row_once(money):
    money.debit(80.0, "groceries", budget_period_override="2027-02")
    assert figures(money)["spent"] == 0.0
    assert figures(money, 2027, 2)["spent"] == 80.0


# --- Waiting to be covered -----------------------------------------------------


def test_waiting_debit_stays_out_until_the_marker_is_cleared(money):
    money.plan(2027, 1, ("groceries", 1000.0))
    debit = money.debit(300.0, "groceries", waiting_for_cover=True, waiting_for_cover_note="Keean owes R500")
    money.cover(money.credit(100.0, "reimbursements"), debit, 100.0)
    result = figures(money)
    assert (result["spent"], result["waiting_for_cover_total"], result["covers_total"]) == (0.0, 200.0, 100.0)
    item = result["waiting_for_cover"][0]
    assert (item["covered_amount"], item["uncovered_amount"], item["note"]) == (100.0, 200.0, "Keean owes R500")
    debit.waiting_for_cover = False
    money.db.commit()
    assert figures(money)["spent"] == 200.0


def test_waiting_hold_is_not_subtracted_from_safe_to_spend(money):
    money.plan(2027, 1, ("groceries", 1000.0))
    pending(money, "a", 100.0, "groceries")
    pending(money, "b", 250.0, "groceries", waiting_for_cover=True)
    result = safe_to_spend(money.db, money.user, TODAY)
    assert (result["pending_disposable_spend"], result["safe_to_spend"]) == (100.0, 900.0)
    assert result["waiting_for_cover_total"] == 250.0


def test_extra_money_in_is_safe_to_spend(money):
    money.plan(2027, 1, ("groceries", 1000.0))
    money.credit(150.0, "refund")
    assert safe_to_spend(money.db, money.user, TODAY)["safe_to_spend"] == 1150.0


# --- Saved periods -------------------------------------------------------------


def saved(money, **changes):
    page = {
        "period": {"year": 2026, "month": 10, "from_date": "2026-09-20", "to_date": "2026-10-19", "custom": False},
        "budgeted": 1000.0, "available": 1100.0, "total_spent": 700.0, "remaining": 400.0,
        "tiers": {
            "fixed": {"budgeted": 400.0, "spent": 300.0, "remaining": 100.0},
            "disposable": {"budgeted": 600.0, "spent": 350.0, "remaining": 250.0},
        },
        "rows": [
            {"category_key": "groceries", "label": "Groceries", "tier": "disposable", "budgeted": 600.0,
             "actual": 350.0, "remaining": 250.0},
        ],
        "gross_by_category": {"groceries": 700.0},
        "credits": [],
        **changes,
    }
    return money.add(
        models.FrozenBudgetPeriod(
            user_id=money.user.id, period_end_year=2026, period_end_month=10, is_baseline=False,
            payload=page, api_response=json.loads("{}"),
        )
    )


def test_saved_period_ignores_later_changes(money):
    saved(money)
    money.plan(2026, 10, ("groceries", 5.0))
    money.debit(999.0, "groceries", day="2026-10-01")
    result = figures(money, 2026, 10)
    assert result["frozen"] is True
    assert (result["budget"], result["extra_money_in"], result["spent"], result["left_to_spend"]) == (
        1000.0, 100.0, 700.0, 400.0,
    )
    assert rows(result)["groceries"]["actual"] == 350.0
    assert result["is_current"] is False


def test_saved_periods_reject_new_dates_and_moved_rows(money):
    http = client(money)
    body = {"period_start_date": "2026-09-21", "period_end_date": "2026-10-19"}
    assert http.patch("/api/budget/period/2026/10/dates", json=body).status_code == 400
    old, new = money.debit(1.0, day="2026-10-01"), money.debit(1.0)
    for row, period in ((old, "2027-01"), (new, "2026-12")):
        with pytest.raises(HTTPException):
            set_period_override(money.db, money.user, row.id, period)
    assert set_period_override(money.db, money.user, new.id, "2027-02").budget_period_override == "2027-02"
    assert set_period_override(money.db, money.user, new.id, None).budget_period_override is None
    with pytest.raises(HTTPException):
        set_period_override(money.db, money.user, new.id, "2027-13")


# --- Custom dates --------------------------------------------------------------


def test_custom_dates_keep_the_inherited_budget(money):
    january(money)
    http = client(money)
    body = {"period_start_date": "2027-02-20", "period_end_date": "2027-03-18"}
    response = http.patch("/api/budget/period/2027/3/dates", json=body)
    assert response.status_code == 200, response.text
    assert figures(money, 2027, 3)["budget"] == 41302.78


def test_custom_end_date_in_another_month_uses_the_requested_plan(money):
    money.plan(2027, 2, ("groceries", 200.0))
    money.plan(2027, 3, ("groceries", 300.0), period_start_date=date(2027, 2, 20), period_end_date=date(2027, 2, 27))
    assert figures(money, 2027, 3)["budget"] == 300.0


# --- The migration check -------------------------------------------------------


def gate(money):
    with money.engine.connect() as conn:
        return budget_gate.check_live_periods(conn, TODAY)


def test_gate_passes_on_the_worked_example(money):
    january(money)
    assert gate(money) == 1


def test_gate_allows_only_the_intended_differences(money):
    january(money)
    money.debit(70.0, "bills", account=money.loan)
    money.debit(50.0, "bills", account=money.savings)
    money.debit(40.0, "other_income")
    money.debit(30.0, "groceries", waiting_for_cover=True)
    money.credit(20.0, "refund")
    assert gate(money) == 1


def test_gate_stops_on_any_other_difference(money, monkeypatch):
    january(money)
    real = budget_gate.calculate

    def wrong(*args, **kwargs):
        result = real(*args, **kwargs)
        next(row for row in result["rows"] if row["category_key"] == "groceries")["actual"] += 0.5
        return result

    monkeypatch.setattr(budget_gate, "calculate", wrong)
    with pytest.raises(budget_gate.FiguresDiffer, match="groceries actual"):
        gate(money)


def test_the_new_period_starts_at_midnight_in_south_africa(money, monkeypatch):
    """At 00:30 on the 20th the server's UTC clock still says the 19th."""
    from app import utils

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2027, 1, 19, 22, 30, tzinfo=timezone.utc)

    monkeypatch.setattr(utils, "datetime", Clock)
    assert period_figures(money.db, money.user, 2027, 2)["is_current"] is True
    assert period_figures(money.db, money.user, 2027, 1)["is_current"] is False
