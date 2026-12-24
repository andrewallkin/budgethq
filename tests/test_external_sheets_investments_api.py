"""HTTP tests for Google Sheets external investment routes."""
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app import auth, database
from app.routers import external_investments


def _client(db, *, write=True):
    app = FastAPI()
    app.include_router(external_investments.router, prefix="/api")

    def override_get_db():
        yield db

    app.dependency_overrides[database.get_db] = override_get_db

    async def override_user():
        return MagicMock(id=1)

    app.dependency_overrides[auth.get_user_from_external_api_key] = override_user
    if write:
        app.dependency_overrides[auth.get_user_from_external_api_key_write] = override_user
    else:
        async def forbid_write():
            raise HTTPException(status_code=403, detail="This endpoint requires the full-access API key")

        app.dependency_overrides[auth.get_user_from_external_api_key_write] = forbid_write
    return TestClient(app)


def test_list_portfolios_returns_sheets_accounts_only():
    db = MagicMock()
    tfsa = MagicMock(
        id=1,
        name="TFSA",
        slug="tfsa",
        is_default_tfsa=True,
        target_allocation_enabled=True,
        currency_code="ZAR",
        cash_balance=10,
        created_at=None,
        is_active=True,
    )
    usd = MagicMock(
        id=2,
        name="US",
        slug="usd-account",
        is_default_tfsa=False,
        target_allocation_enabled=False,
        currency_code="USD",
        cash_balance=0,
        created_at=None,
        is_active=True,
    )
    db.query.return_value.filter.return_value.order_by.return_value.all.return_value = [tfsa, usd]

    with patch("app.routers.external_investments.ensure_default_tfsa_portfolio"), patch(
        "app.routers.external_investments.serialize_sheets_portfolio",
        side_effect=lambda db, user_id, portfolio: {
            "id": portfolio.id,
            "slug": portfolio.slug,
            "name": portfolio.name,
        },
    ):
        response = _client(db).get("/api/external/investments/portfolios")

    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 2
    assert body["portfolios"][0]["slug"] == "tfsa"
    assert body["portfolios"][0]["id"] == 1


def test_write_route_rejects_read_only_key():
    db = MagicMock()
    response = _client(db, write=False).post(
        "/api/external/investments/portfolios",
        json={"name": "US Account", "currency_code": "USD"},
    )
    assert response.status_code == 403


def test_rebalance_is_available_to_read_only_callers():
    db = MagicMock()
    portfolio = MagicMock(id=1, slug="tfsa", currency_code="ZAR")
    with patch(
        "app.routers.external_investments.resolve_sheets_portfolio", return_value=portfolio
    ), patch(
        "app.routers.external_investments.etf.get_etf_holdings",
        return_value=[
            {
                "id": 5,
                "etf_name": "Satrix 40",
                "jse_ticker": "JSE:STX40",
                "region": "South Africa",
                "target_percentage": 100,
                "total_value": 1000,
                "current_price": 50,
            }
        ],
    ):
        response = _client(db, write=False).post(
            "/api/external/investments/portfolios/tfsa/rebalance",
            json={"threshold": 5},
        )

    assert response.status_code == 200
    assert response.json()["portfolio_id"] == 1
