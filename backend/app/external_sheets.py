"""Helpers for Google Sheets investment accounts on the external API."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from . import models
from .portfolio_service import ensure_default_tfsa_portfolio
from .routers.investments import _portfolio_value


def normalize_ticker(raw: Optional[str]) -> str:
    return (raw or "").strip().upper()


def resolve_sheets_portfolio(
    db: Session,
    user_id: int,
    portfolio_ref: str,
) -> models.InvestmentPortfolio:
    """Resolve an active Google Sheets portfolio by numeric id or slug."""
    ensure_default_tfsa_portfolio(db, user_id)
    ref = (portfolio_ref or "").strip()
    if not ref:
        raise HTTPException(status_code=404, detail="Portfolio not found")

    query = db.query(models.InvestmentPortfolio).filter(
        models.InvestmentPortfolio.user_id == user_id,
        models.InvestmentPortfolio.is_active.is_(True),
    )
    if ref.isdigit():
        portfolio = query.filter(models.InvestmentPortfolio.id == int(ref)).first()
    else:
        portfolio = query.filter(models.InvestmentPortfolio.slug == ref).first()

    if not portfolio:
        raise HTTPException(status_code=404, detail="Portfolio not found")

    sheet = (
        db.query(models.UserSheet)
        .filter(
            models.UserSheet.user_id == user_id,
            models.UserSheet.portfolio_id == portfolio.id,
        )
        .first()
    )
    if sheet is None and not portfolio.is_default_tfsa:
        raise HTTPException(
            status_code=400,
            detail="Not a Google Sheets investment account",
        )
    return portfolio


def sheet_name_for(db: Session, user_id: int, portfolio_id: int) -> Optional[str]:
    sheet = (
        db.query(models.UserSheet)
        .filter(
            models.UserSheet.user_id == user_id,
            models.UserSheet.portfolio_id == portfolio_id,
        )
        .first()
    )
    return sheet.sheet_name if sheet else None


def serialize_sheets_portfolio(
    db: Session,
    user_id: int,
    portfolio: models.InvestmentPortfolio,
) -> dict:
    total_value = _portfolio_value(db, portfolio.id)
    cash_balance = float(portfolio.cash_balance or 0)
    return {
        "id": portfolio.id,
        "name": portfolio.name,
        "slug": portfolio.slug,
        "is_default_tfsa": bool(portfolio.is_default_tfsa),
        "target_allocation_enabled": bool(portfolio.target_allocation_enabled),
        "currency_code": portfolio.currency_code or "ZAR",
        "sheet_name": sheet_name_for(db, user_id, portfolio.id),
        "total_value": total_value,
        "cash_balance": cash_balance,
        "holdings_value": round(total_value - cash_balance, 2),
        "can_delete": (not portfolio.is_default_tfsa),
        "created_at": portfolio.created_at.isoformat() if portfolio.created_at else None,
        "source": "sheets",
        "source_id": "google_sheets",
    }


def with_ticker_alias(payload: dict) -> dict:
    ticker = payload.get("ticker") or payload.get("jse_ticker")
    if ticker:
        payload["ticker"] = ticker
        payload["jse_ticker"] = ticker
    return payload


def find_holding_by_ticker(
    db: Session,
    user_id: int,
    portfolio_id: int,
    ticker: str,
) -> Optional[models.ETFHolding]:
    wanted = normalize_ticker(ticker)
    if not wanted:
        return None
    holdings = (
        db.query(models.ETFHolding)
        .filter(
            models.ETFHolding.user_id == user_id,
            models.ETFHolding.portfolio_id == portfolio_id,
        )
        .all()
    )
    for holding in holdings:
        if normalize_ticker(holding.jse_ticker) == wanted:
            return holding
    return None


def request_hash(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()
