"""Unit tests for Google Sheets external investment helpers."""
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.external_sheets import (  # noqa: E402
    find_holding_by_ticker,
    normalize_ticker,
    request_hash,
    resolve_sheets_portfolio,
    with_ticker_alias,
)


def test_normalize_ticker_uppercases_google_finance_symbols():
    assert normalize_ticker(" nasdaq:aapl ") == "NASDAQ:AAPL"
    assert normalize_ticker("JSE:STX40") == "JSE:STX40"


def test_with_ticker_alias_sets_both_names():
    payload = with_ticker_alias({"jse_ticker": "NASDAQ:NVDA"})
    assert payload["ticker"] == "NASDAQ:NVDA"
    assert payload["jse_ticker"] == "NASDAQ:NVDA"


def test_request_hash_is_stable_for_equivalent_bodies():
    assert request_hash({"b": 1, "a": 2}) == request_hash({"a": 2, "b": 1})


def test_resolve_sheets_portfolio_rejects_non_sheets_account():
    db = MagicMock()
    query = db.query.return_value
    query.filter.return_value = query
    portfolio = MagicMock(id=9, slug="broker", is_default_tfsa=False, is_active=True)
    query.first.side_effect = [portfolio, None]

    with patch("app.external_sheets.ensure_default_tfsa_portfolio"), pytest.raises(HTTPException) as exc:
        resolve_sheets_portfolio(db, user_id=1, portfolio_ref="broker")

    assert exc.value.status_code == 400
    assert "Google Sheets" in exc.value.detail


def test_find_holding_by_ticker_matches_closed_positions():
    db = MagicMock()
    closed = MagicMock(jse_ticker="NASDAQ:AAPL", shares=0)
    db.query.return_value.filter.return_value.all.return_value = [closed]

    found = find_holding_by_ticker(db, user_id=1, portfolio_id=3, ticker="nasdaq:aapl")
    assert found is closed
