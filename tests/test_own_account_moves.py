"""Loan payments and moves between the user's own accounts (issue #126, phase 4)."""
from datetime import date
from unittest.mock import MagicMock

import pytest
import sqlalchemy as sa
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from .money_db import MoneyDb, january

from app import auth, database, investec_reconcile, investec_sync, models  # noqa: E402
from app.account_types import set_investec_account_type  # noqa: E402
from app.budget_figures import period_figures  # noqa: E402
from app.loan_payments_upgrade import REVISION, UpgradeError, _check, upgrade_data  # noqa: E402
from app.money_model_log import revert  # noqa: E402
from app.own_account_moves import classify_moves, pair_moves, set_receiving_account, unclear_moves  # noqa: E402
from app.utils import sast_today  # noqa: E402
from app.routers import external_budget, external_investec, external_manual_accounts, investec, manual_accounts  # noqa: E402
from app.transaction_mutations import set_transaction_category  # noqa: E402

TODAY = date(2026, 12, 31)


@pytest.fixture
def money():
    return MoneyDb()


def classify(money):
    changed = classify_moves(money.db, money.user)
    money.db.commit()
    return changed


def spent(money):
    return period_figures(money.db, money.user, 2027, 1, TODAY)["spent"]


def client(money):
    app = FastAPI()
    app.include_router(investec.router)
    for module in (external_manual_accounts, manual_accounts, external_investec, external_budget):
        app.include_router(module.router, prefix="/api")
    app.dependency_overrides[database.get_db] = lambda: money.db
    for dependency in (
        auth.get_current_user,
        auth.get_user_from_external_api_key,
        auth.get_user_from_external_api_key_write,
    ):
        app.dependency_overrides[dependency] = lambda: money.user
    return TestClient(app)


def unclear(money, account=None):
    return unclear_moves(money.db, money.user, (account or money.daily).id, date(2026, 12, 20), TODAY)


@pytest.mark.parametrize("source", ["daily", "savings", "emergency"])
def test_payment_from_any_account_into_a_loan_counts_once(money, source):
    debit = money.debit(640.32, "groceries", account=getattr(money, source), user_corrected=True)
    credit = money.credit(640.32, None, day="2026-12-29", account=money.loan)
    classify(money)
    assert (debit.category, debit.category_source) == ("loan_repayment", "account")
    assert (debit.receiving_account_id, debit.receiving_account_source) == (money.loan.id, "auto")
    assert credit.category == "transfers"
    assert spent(money) == 640.32
    assert classify(money) == 0


def test_payday_sweep_is_not_ambiguous_and_can_be_covered(money):
    sweep = money.debit(5000, "savings", account=money.savings)
    arrival = money.credit(5000, None)
    payment = money.debit(5000, None)
    money.credit(5000, None, account=money.loan)
    classify(money)
    assert (sweep.category, arrival.category, payment.category) == ("transfers", "transfers", "loan_repayment")
    assert sweep.receiving_account_id == money.daily.id
    assert unclear(money) == []
    assert spent(money) == 5000
    money.cover(arrival, payment, 5000)
    assert spent(money) == 0


def test_pairing_needs_the_same_cents_one_day_and_another_account(money):
    late = money.debit(100, None)
    money.credit(100, None, day="2026-12-30", account=money.loan)
    cents = money.debit(200, None)
    money.credit(200.01, None, account=money.loan)
    same = money.debit(300, None)
    money.credit(300, None)
    card = money.debit(400, None, transaction_category="CardPurchases")
    money.credit(400, None, account=money.loan)
    hidden = money.debit(500, None, hidden=True)
    money.credit(500, None, account=money.loan)
    classify(money)
    assert {row.receiving_account_id for row in (late, cents, same, card, hidden)} == {None}


def test_loan_interest_and_credits_never_count(money):
    money.debit(700, None, account=money.loan, transaction_category="FeesAndInterest")
    money.credit(1000, None, account=money.loan)
    classify(money)
    assert spent(money) == 0


def test_two_payments_for_one_credit_are_flagged_and_resolvable(money):
    first, second = money.debit(1000, "groceries"), money.debit(1000, "groceries")
    credit = money.credit(1000, None, account=money.loan)
    classify(money)
    assert first.category == second.category == "groceries"
    flagged = unclear(money)
    assert [item["transaction_id"] for item in flagged] == [first.id, second.id]
    assert [item["transaction_id"] for item in flagged[0]["candidates"]] == [credit.id]
    set_receiving_account(money.db, money.user, second.id, money.loan.id)
    assert (first.category, second.category) == ("groceries", "loan_repayment")
    assert unclear(money) == []
    set_receiving_account(money.db, money.user, second.id, None)
    assert second.category is None
    assert first.category == "loan_repayment"  # now the only payment that fits


def test_credits_on_two_accounts_are_flagged(money):
    debit = money.debit(1000, None)
    money.credit(1000, None, account=money.loan)
    money.credit(1000, None, account=money.savings)
    classify(money)
    assert debit.receiving_account_id is None
    assert len(unclear(money)[0]["candidates"]) == 2


def test_description_has_no_effect(money):
    rows = [money.debit(50, None), money.credit(50, None, account=money.loan)]
    before = pair_moves(rows)
    for row in rows:
        row.description = "SOMETHING ELSE"
    assert pair_moves(rows) == before == ({rows[0].id: rows[1].id}, {})


def test_credit_arriving_in_a_later_sync_and_a_corrected_one(money):
    rule = money.add(
        models.CategorizationRule(
            user_id=money.user.id, pattern="vf", category="bills", is_active=True, priority=1, usage_count=0
        )
    )
    debit = money.debit(900, "bills", description="vf", category_source="rule", applied_rule_id=rule.id)
    classify(money)
    assert debit.category == "bills"
    credit = money.credit(900, None, day="2026-12-29", account=money.loan)
    classify(money)
    assert debit.category == "loan_repayment"
    credit.hidden = True
    classify(money)
    assert (debit.category, debit.category_source, debit.applied_rule_id) == ("bills", "rule", rule.id)
    assert debit.receiving_account_id is None and credit.category == "transfers"


def test_manual_category_stays_on_a_move_to_savings(money):
    chosen = money.debit(4000, "savings", user_corrected=True)
    plain = money.debit(300, "groceries")
    for amount in (4000, 300):
        money.credit(amount, None, account=money.savings)
    classify(money)
    assert (chosen.category, plain.category) == ("savings", "transfers")
    assert chosen.receiving_account_id == plain.receiving_account_id == money.savings.id


def test_saved_periods_are_left_alone(money):
    debit = money.debit(640.32, "transfers", day="2026-12-10", account=money.savings)
    money.credit(640.32, None, day="2026-12-10", account=money.loan)
    assert classify(money) == 0
    with pytest.raises(HTTPException):
        set_receiving_account(money.db, money.user, debit.id, money.loan.id)


def test_loan_payment_rejects_another_category(money):
    debit = money.debit(50, None)
    money.credit(50, None, account=money.loan)
    classify(money)
    with pytest.raises(HTTPException, match="receiving account"):
        set_transaction_category(money.db, money.user.id, debit.id, "groceries")


def test_new_loan_account_without_a_budget_line_is_unbudgeted(money):
    account = money.add(
        models.InvestecAccount(user_id=money.user.id, investec_account_id="new", account_name="Other", is_active=True)
    )
    money.debit(75, None)
    money.credit(75, None, account=account)
    classify(money)
    assert spent(money) == 0
    set_investec_account_type(money.db, money.user, account, "loan")
    money.db.commit()
    row = period_figures(money.db, money.user, 2027, 1, TODAY)["rows"][0]
    assert (row["category_key"], row["budgeted"], row["actual"]) == ("loan_repayment", 0, 75)


def test_march_plan_counts_the_loan_and_tfsa_once_each(money):
    fixed = {"allocation_tier": "fixed"}
    money.plan(2027, 3, ("loan_repayment", 1000, fixed), ("savings", 4000, fixed))
    money.debit(1000, None, day="2027-02-22")
    money.credit(1000, None, day="2027-02-22", account=money.loan)
    money.debit(4000, "savings", day="2027-02-22")
    classify(money)
    result = period_figures(money.db, money.user, 2027, 3, date(2027, 3, 1))
    assert result["tiers"]["fixed"]["spent"] == result["spent"] == 5000


# --- Routes ---------------------------------------------------------------------


def test_account_types_through_both_apis(money):
    for account in (money.daily, money.savings):
        account.account_number = "1"
    http = client(money)
    url = f"/api/investec/accounts/{money.savings.id}"
    response = http.patch(url, json={"account_type": "loan"})
    assert response.json().get("account_type") == "loan", response.text
    listed = http.get("/api/external/investec/account-settings").json()["accounts"]
    assert {row["account_id"]: row["account_type"] for row in listed}[money.savings.id] == "loan"
    external = f"/api/external/investec/account-settings/{money.savings.id}"
    assert http.patch(external, json={"account_type": "savings"}).json()["account_type"] == "savings"
    assert http.patch(external, json={"account_type": "other"}).status_code == 400
    assert http.patch(external, json={}).status_code == 400
    assert http.patch(f"/api/investec/accounts/{money.daily.id}", json={"account_type": "loan"}).status_code == 400
    assert http.patch(url, json={"is_primary": True}).status_code == 400
    assert http.patch(url, json={"is_primary": True, "account_type": "transactional"}).status_code == 200


def test_manual_account_needs_a_type(money):
    http = client(money)
    assert http.post("/api/manual-accounts", json={"name": "Jar"}).status_code == 422
    made = http.post("/api/manual-accounts", json={"name": "Jar", "account_type": "savings"}).json()
    assert made["account_type"] == "savings"
    changed = http.patch(f"/api/manual-accounts/{made['id']}", json={"account_type": "loan"})
    assert changed.json()["account_type"] == "loan"


def test_receiving_account_routes(money):
    http = client(money)
    debit = money.debit(80, None)
    for url in (
        f"/api/investec/transactions/{debit.id}/receiving-account",
        f"/api/external/transactions/{debit.id}/receiving-account",
    ):
        body = http.patch(url, json={"account_id": money.loan.id}).json()
        assert (body["category"], body["receiving_account_id"]) == ("loan_repayment", money.loan.id)
        body = http.patch(url, json={"automatic": True}).json()
        assert (body["category"], body["receiving_account_source"]) == (None, None)
        assert http.patch(url, json={"account_id": money.daily.id}).status_code == 400
        assert http.patch(url, json={"account_id": 999}).status_code == 404
    assert http.patch(url, json={}).status_code == 400


# --- Migration 061 ---------------------------------------------------------------


def snapshot(money):
    with money.engine.connect() as conn:
        return {
            name: [tuple(row) for row in conn.execute(sa.select(table).order_by(table.c.id))]
            for name, table in models.Base.metadata.tables.items()
            if name in ("bank_transactions", "budget_categories", "categorization_rules")
        }


def test_upgrade_matches_the_agreed_figures_and_reverts(money):
    january(money)
    money.clear_types()
    money.add(
        models.CategorizationRule(
            id=78, user_id=money.user.id, pattern="vf", category="bills", is_active=True, priority=1, usage_count=0
        )
    )
    before = snapshot(money)
    with money.engine.begin() as conn:
        assert upgrade_data(conn, TODAY) == 1
    money.db.expire_all()
    result = period_figures(money.db, money.user, 2027, 1, TODAY)
    assert (result["budget"], result["spent"], result["left_to_spend"]) == (40602.78, 14003.92, 26598.86)
    assert result["tiers"]["fixed"]["budgeted"] == 23477.78
    assert money.db.get(models.CategorizationRule, 78).is_active is False
    assert [account.account_type for account in money.db.query(models.InvestecAccount)] == [None] * 4
    with money.engine.begin() as conn:
        revert(conn, REVISION)
    assert snapshot(money) == before


def test_upgrade_leaves_other_users_rules_and_lines(money):
    money.plan(2027, 1, ("bills", 700, {"name": "VF - Interest"}))
    money.debit(5, "bills")
    with money.engine.begin() as conn:
        assert upgrade_data(conn, TODAY) == 0


def test_upgrade_stops_if_the_line_is_inherited_from_an_older_plan(money):
    money.plan(2026, 12, ("bills", 700, {"name": "VF - Interest"}))
    money.debit(21000, "loan_repayment", id=1415)
    with money.engine.connect() as conn, pytest.raises(UpgradeError, match="still shows"):
        upgrade_data(conn, TODAY)


def test_upgrade_stops_on_an_unexplained_change():
    old = {(2027, 1): {"spent": 10.0, "budget": 100.0}}
    with pytest.raises(UpgradeError, match="Spent"):
        _check(old, {(2027, 1): {"spent": 20.0, "budget": 100.0}}, [])
    with pytest.raises(UpgradeError, match="Budget"):
        _check(old, {(2027, 1): {"spent": 10.0, "budget": 90.0}}, [700.0])


# --- Accounts without a type --------------------------------------------------------


def test_no_type_is_ever_worked_out_from_a_name(money):
    """Names that used to be guessed as loans stay unset, however the account is made."""
    http = client(money)
    made = http.post("/api/external/manual-accounts", json={"name": "Home loan finance credit"}).json()
    assert made["account_type"] is None
    account = money.add(
        models.InvestecAccount(
            user_id=money.user.id,
            investec_account_id="x",
            account_name="Instalment Sale Loan Account",
            product_name="Vehicle Finance",
            account_number="1",
            is_active=True,
        )
    )
    debit = money.debit(75, None)
    money.credit(75, None, account=account)
    classify(money)
    assert account.account_type is None
    assert debit.category == "transfers"
    assert spent(money) == 0
    flagged = period_figures(money.db, money.user, 2027, 1, TODAY)["accounts_without_type"]
    assert [(row["source"], row["account_id"]) for row in flagged] == [("investec", account.id), ("manual", made["id"])]


def test_sync_stores_new_accounts_without_a_type(money, monkeypatch):
    service = MagicMock()
    service.return_value.list_accounts.return_value = [
        {"accountId": "new-loan", "accountNumber": "9", "accountName": "Mr A", "productName": "Instalment Sale Loan Account"}
    ]
    service.return_value.get_account_balance.return_value = {"currentBalance": 1, "availableBalance": 1}
    monkeypatch.setattr(investec_sync, "InvestecService", service)
    monkeypatch.setattr(investec_sync, "decrypt_api_key", lambda value: value)
    money.user.investec_client_id = money.user.investec_client_secret = money.user.investec_api_key = "k"
    investec_sync._sync_user_accounts(money.db, money.user)
    stored = money.db.query(models.InvestecAccount).filter_by(investec_account_id="new-loan").one()
    assert stored.account_type is None


@pytest.mark.parametrize("through", ["website", "api"])
def test_setting_the_type_after_deploying_sorts_out_the_loan_payments(money, through):
    rows = january(money)
    money.clear_types()
    interest = money.debit(418.54, "loan_repayment", account=money.loan, day="2026-12-30", transaction_category="FeesAndInterest")
    classify(money)
    # Until then an existing category stays, so nothing already counted disappears.
    assert rows["loan_extra"].category == "loan_repayment"
    assert spent(money) == pytest.approx(14422.46)
    http = client(money)
    money.loan.account_number = "1"
    path = "/api/investec/accounts/" if through == "website" else "/api/external/investec/account-settings/"
    response = http.patch(f"{path}{money.loan.id}", json={"account_type": "loan"})
    assert response.json()["account_type"] == "loan"
    assert spent(money) == 14003.92
    assert rows["loan_extra"].receiving_account_id == rows["loan_gift"].receiving_account_id == money.loan.id
    assert interest.category == "loan_repayment"


@pytest.mark.parametrize("live,expected", [(500.0, True), (450.0, False)])
def test_reconcile_is_not_in_sync_when_the_latest_balance_differs(money, monkeypatch, live, expected):
    clean = {"in_sync": True, "missing_from_budgethq": [], "extra_in_budgethq": [], "running_balance_mismatches": []}
    monkeypatch.setattr(investec_reconcile, "compare_feed", lambda *args, **kwargs: dict(clean))
    monkeypatch.setattr(
        investec_reconcile, "_latest_balance", lambda *args: {"matches": live == 500.0, "investec_balance": live}
    )
    monkeypatch.setattr(investec_reconcile, "InvestecService", MagicMock())
    monkeypatch.setattr(investec_reconcile, "decrypt_api_key", lambda value: value)
    money.user.investec_client_id = money.user.investec_client_secret = money.user.investec_api_key = "k"
    money.clear_types()
    today = sast_today().isoformat()
    result = investec_reconcile.reconcile_account(money.db, money.user, money.daily.id, today, today)
    assert result["in_sync"] is expected
    assert len(result["accounts_without_type"]) == 4
