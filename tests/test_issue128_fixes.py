"""Issue #128: paging returns every row once, and every cover has the offset type."""
import contextlib
import importlib.util
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from .money_db import MoneyDb, january

from app import auth, database, models  # noqa: E402
from app.budget_figures import period_figures  # noqa: E402
from app.mcp import external_tools  # noqa: E402
from app.routers import external_budget, investec  # noqa: E402

MIGRATION = Path(__file__).resolve().parent.parent / "backend" / "alembic" / "versions" / "062_offset_link_types.py"


@pytest.fixture
def money():
    return MoneyDb()


def client(money):
    app = FastAPI()
    app.include_router(investec.router)
    app.include_router(external_budget.router, prefix="/api")
    app.dependency_overrides[database.get_db] = lambda: money.db
    for dependency in (auth.get_current_user, auth.get_user_from_external_api_key):
        app.dependency_overrides[dependency] = lambda: money.user
    return TestClient(app)


@pytest.mark.parametrize("source", ["external", "website", "mcp"])
def test_paging_returns_rows_with_the_same_date_once(money, monkeypatch, source):
    older = money.debit(10, "groceries", day="2026-12-27")
    same_day = [money.debit(10, "groceries", day="2026-12-28") for _ in range(7)]
    newer = money.debit(10, "groceries", day="2026-12-29")
    monkeypatch.setattr(external_tools, "require_mcp_user", lambda: money.user)
    monkeypatch.setattr(external_tools, "SessionLocal", lambda: contextlib.nullcontext(money.db))

    def page(offset):
        if source == "mcp":
            return external_tools.list_transactions(limit=3, offset=offset)["transactions"]
        prefix = "/api/external" if source == "external" else investec.router.prefix
        response = client(money).get(f"{prefix}/transactions", params={"limit": 3, "offset": offset})
        assert response.status_code == 200
        return response.json()["transactions"]

    ids = [row["id"] for offset in (0, 3, 6) for row in page(offset)]
    # The exact order matters: it proves the id breaks ties, not the database's whim.
    assert ids == [newer.id, *(row.id for row in reversed(same_day)), older.id]


def run_migration(money, monkeypatch, direction):
    spec = importlib.util.spec_from_file_location("migration_062", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with money.engine.begin() as conn:
        monkeypatch.setattr(module, "op", SimpleNamespace(get_bind=lambda: conn))
        getattr(module, direction)()
    money.db.expire_all()


def covers(money):
    return {
        link.id: (link.link_type, link.amount, link.debit_transaction_id, link.credit_transaction_id)
        for link in money.db.query(models.TransactionLink)
    }


def test_migration_makes_every_cover_offset_and_downgrade_restores_them(money, monkeypatch):
    rows = january(money)
    before = covers(money)
    figures = period_figures(money.db, money.user, 2027, 1, date(2026, 12, 31))
    assert sorted(cover[0] for cover in before.values()) == ["offset", "offset", "pass_through", "pass_through"]

    run_migration(money, monkeypatch, "upgrade")

    assert covers(money) == {link_id: ("offset", *cover[1:]) for link_id, cover in before.items()}
    assert period_figures(money.db, money.user, 2027, 1, date(2026, 12, 31)) == figures
    body = client(money).get(f"/api/external/transactions/{rows['loan_gift'].id}").json()
    assert body["uncovered_amount"] == 0
    assert [link["link_type"] for link in body["linked_credits"]] == ["offset", "offset"]

    run_migration(money, monkeypatch, "downgrade")
    assert covers(money) == before
