"""Issue #126: periods before 2027-01 are saved once, exactly as the old page showed them."""
import json
from datetime import date, datetime
from pathlib import Path

import pytest
import sqlalchemy as sa

from .money_db import MoneyDb

from app import models
from app.frozen_periods import capture_frozen_periods, is_before_live, periods_to_save
from app.legacy_budget_figures import LegacyPeriod, page_figures

FIXTURE = Path(__file__).parent / "fixtures" / "old_page_period.json"


def _load_fixture(money):
    data = json.loads(FIXTURE.read_text())
    budget = money.add(models.Budget(user_id=1, salary=0, period_end_year=2026, period_end_month=10))
    for line in data["lines"]:
        money.add(models.BudgetCategory(budget_id=budget.id, **line))
    for item in data["transactions"]:
        item["transaction_date"] = datetime.fromisoformat(item["transaction_date"])
        money.add(models.BankTransaction(user_id=1, investec_uuid=str(item["id"]), **item))
    for link in data["links"]:
        money.add(
            models.TransactionLink(
                id=link["id"],
                user_id=1,
                debit_transaction_id=link["debit"],
                credit_transaction_id=link["credit"],
                amount=link["amount"],
                link_type="offset",
            )
        )
    for split in data["splits"]:
        money.add(models.TransactionSplit(user_id=1, **split))
    return data["expected"]


def test_saved_figures_equal_what_the_old_page_showed():
    money = MoneyDb()
    expected = _load_fixture(money)
    with money.engine.connect() as conn:
        page = page_figures(LegacyPeriod(conn, 1, 2026, 10))

    for key in ("budgeted", "available", "total_spent", "remaining", "spent_in_budget", "goal_save_funded"):
        assert page[key] == pytest.approx(expected[key]), key
    for tier in ("fixed", "disposable"):
        assert page["tiers"][tier]["budgeted"] == pytest.approx(expected[f"{tier}_budgeted"])
        assert page["tiers"][tier]["spent"] == pytest.approx(expected[f"{tier}_spent"])
    shown = {key for key, value in expected["budget_by_category"].items() if key != "uncategorized" and value > 0}
    assert {row["category_key"] for row in page["rows"]} == shown
    for row in page["rows"]:
        assert row["budgeted"] == pytest.approx(expected["budget_by_category"][row["category_key"]])
        assert row["actual"] == pytest.approx(expected["net_by_category"][row["category_key"]])
    credits = {item["id"]: item for item in page["credits"]}
    assert set(credits) == {item["id"] for item in expected["credits"]}
    for item in expected["credits"]:
        assert credits[item["id"]]["status"] == item["status"]
        assert credits[item["id"]]["still_open"] == pytest.approx(item["still_open"])


def test_every_period_up_to_the_baseline_is_saved():
    assert periods_to_save(date(2026, 9, 1))[0] == (2026, 6)
    assert periods_to_save(date(2026, 5, 16))[0] == (2026, 5)
    assert periods_to_save(None)[-1] == (2027, 1)
    assert is_before_live(2026, 12) and not is_before_live(2027, 1)


def test_capture_saves_each_period_once_and_marks_the_baseline():
    money = MoneyDb()
    money.plan(2026, 6, ("groceries", 1000))
    money.debit(400, "groceries", day="2026-10-02")
    with money.engine.begin() as conn:
        assert capture_frozen_periods(conn) == 8
    rows = {(r.period_end_year, r.period_end_month): r for r in money.db.query(models.FrozenBudgetPeriod)}
    assert [key for key, row in rows.items() if row.is_baseline] == [(2027, 1)]
    october = rows[(2026, 10)]
    assert october.payload["total_spent"] == 400
    assert october.api_response["comparison"]["totals"]["spent"] == 400
    assert rows[(2026, 11)].payload["total_spent"] == 0

    # A second capture can't replace what was saved.
    with pytest.raises(sa.exc.IntegrityError), money.engine.begin() as conn:
        capture_frozen_periods(conn)
