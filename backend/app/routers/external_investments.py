"""External API for Google Sheets investment accounts.

All routes live under /api/external/investments. Reads accept either bhq_ key;
writes require the full-access key. Playwright/Sygnia accounts are excluded.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import auth, database, history, models
from ..external_sheets import (
    find_holding_by_ticker,
    normalize_ticker,
    request_hash,
    resolve_sheets_portfolio,
    serialize_sheets_portfolio,
    with_ticker_alias,
)
from ..fx_service import get_fx_rates_cached
from ..logic import calculate_rebalancing
from ..portfolio_service import ensure_default_tfsa_portfolio
from . import analytics, etf, etf_transactions, investments, portfolio_cash, sheets, tfsa
from .etf import ETFHoldingCreate, ETFHoldingUpdate
from .etf_transactions import ETFTransactionCreate
from .investments import InvestmentCreateRequest, InvestmentUpdateRequest, _fx_public_snapshot
from .portfolio_cash import CashAdjustRequest, CashAmountRequest
from .sheets import AddETFToSheetRequest
from .tfsa import TFSAContributionData

router = APIRouter(prefix="/external/investments", tags=["external"])

READ = auth.get_user_from_external_api_key
WRITE = auth.get_user_from_external_api_key_write


class ExternalHoldingCreate(BaseModel):
    ticker: Optional[str] = None
    jse_ticker: Optional[str] = None
    etf_name: str
    region: str
    shares: float = 0
    target_percentage: float = 0.0
    cost_basis: Optional[float] = None
    instrument_type: Optional[str] = "etf"


class ExternalTransactionCreate(BaseModel):
    holding_id: Optional[int] = None
    ticker: Optional[str] = None
    jse_ticker: Optional[str] = None
    etf_name: Optional[str] = None
    region: Optional[str] = None
    instrument_type: Optional[str] = "stock"
    transaction_type: str
    shares: Optional[float] = None
    price_per_share: Optional[float] = None
    transaction_date: Optional[str] = None
    total_cost_basis: Optional[float] = None
    new_shares: Optional[float] = None
    fees: Optional[float] = 0
    proceeds_destination: Optional[str] = None


class ExternalRebalanceRequest(BaseModel):
    threshold: float = Field(default=5.0, ge=0)


class ExternalAddTickerRequest(BaseModel):
    ticker: Optional[str] = None
    jse_ticker: Optional[str] = None
    etf_name: str


def _ticker_from(*values: Optional[str]) -> str:
    for value in values:
        ticker = normalize_ticker(value)
        if ticker:
            return ticker
    return ""


def _holding_or_404(
    db: Session,
    user_id: int,
    portfolio_id: int,
    holding_id: int,
) -> models.ETFHolding:
    holding = (
        db.query(models.ETFHolding)
        .filter(
            models.ETFHolding.id == holding_id,
            models.ETFHolding.user_id == user_id,
            models.ETFHolding.portfolio_id == portfolio_id,
        )
        .first()
    )
    if not holding:
        raise HTTPException(status_code=404, detail="Holding not found")
    return holding


PENDING_IDEMPOTENCY = {"_pending": True}


def _idempotency_replay(existing, hashed: str):
    if existing.request_hash != hashed:
        raise HTTPException(
            status_code=409,
            detail="Idempotency-Key was reused with a different request body",
        )
    payload = existing.response_json or {}
    if payload.get("_pending"):
        raise HTTPException(
            status_code=409,
            detail="A trade with this Idempotency-Key is already in progress",
        )
    return payload


def _alias_holdings(rows):
    if isinstance(rows, list):
        return [with_ticker_alias(dict(row)) for row in rows]
    if isinstance(rows, dict):
        return with_ticker_alias(dict(rows))
    return rows


@router.get("/portfolios")
async def list_external_sheets_portfolios(
    current_user: models.User = Depends(READ),
    db: Session = Depends(database.get_db),
):
    ensure_default_tfsa_portfolio(db, current_user.id)
    portfolios = (
        db.query(models.InvestmentPortfolio)
        .filter(
            models.InvestmentPortfolio.user_id == current_user.id,
            models.InvestmentPortfolio.is_active.is_(True),
        )
        .order_by(
            models.InvestmentPortfolio.is_default_tfsa.desc(),
            models.InvestmentPortfolio.name.asc(),
        )
        .all()
    )
    accounts = []
    for portfolio in portfolios:
        sheet = (
            db.query(models.UserSheet)
            .filter(
                models.UserSheet.user_id == current_user.id,
                models.UserSheet.portfolio_id == portfolio.id,
            )
            .first()
        )
        if sheet is None and not portfolio.is_default_tfsa:
            continue
        accounts.append(serialize_sheets_portfolio(db, current_user.id, portfolio))
    return {"count": len(accounts), "portfolios": accounts}


@router.post("/portfolios")
async def create_external_sheets_portfolio(
    request: InvestmentCreateRequest,
    current_user: models.User = Depends(WRITE),
    db: Session = Depends(database.get_db),
):
    created = await investments.create_investment(request, current_user, db)
    portfolio = resolve_sheets_portfolio(db, current_user.id, str(created["id"]))
    return serialize_sheets_portfolio(db, current_user.id, portfolio)


@router.get("/portfolios/{portfolio}")
async def get_external_sheets_portfolio(
    portfolio: str,
    current_user: models.User = Depends(READ),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    return serialize_sheets_portfolio(db, current_user.id, resolved)


@router.patch("/portfolios/{portfolio}")
async def patch_external_sheets_portfolio(
    portfolio: str,
    request: InvestmentUpdateRequest,
    current_user: models.User = Depends(WRITE),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    await investments.patch_investment(resolved.id, request, current_user, db)
    db.refresh(resolved)
    return serialize_sheets_portfolio(db, current_user.id, resolved)


@router.delete("/portfolios/{portfolio}")
async def delete_external_sheets_portfolio(
    portfolio: str,
    confirm: bool = Query(default=False),
    current_user: models.User = Depends(WRITE),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    return await investments.delete_investment(resolved.id, confirm, current_user, db)


@router.get("/fx-rates")
async def get_external_investment_fx_rates(
    current_user: models.User = Depends(READ),
):
    _ = current_user
    return _fx_public_snapshot(get_fx_rates_cached())


@router.get("/prices/last-sync")
async def get_external_price_last_sync(
    current_user: models.User = Depends(READ),
):
    return await sheets.get_last_price_sync(current_user)


@router.get("/tfsa/contributions")
async def get_external_tfsa_contributions(
    current_user: models.User = Depends(READ),
    db: Session = Depends(database.get_db),
):
    return await tfsa.get_tfsa_contributions(current_user, db)


@router.post("/tfsa/contributions")
async def save_external_tfsa_contributions(
    data: TFSAContributionData,
    current_user: models.User = Depends(WRITE),
    db: Session = Depends(database.get_db),
):
    return await tfsa.save_tfsa_contributions(data, current_user, db)


@router.get("/portfolios/{portfolio}/holdings")
async def list_external_holdings(
    portfolio: str,
    ticker: Optional[str] = Query(default=None),
    include_closed: bool = Query(default=False),
    current_user: models.User = Depends(READ),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    if ticker:
        holding = find_holding_by_ticker(db, current_user.id, resolved.id, ticker)
        if not holding:
            raise HTTPException(status_code=404, detail="Holding not found")
        rows = await etf.get_etf_holdings(resolved.id, current_user, db)
        matched = [row for row in rows if row["id"] == holding.id]
        if matched:
            return _alias_holdings(matched)
        return _alias_holdings([{
            "id": holding.id,
            "jse_ticker": holding.jse_ticker,
            "etf_name": holding.etf_name,
            "region": holding.region,
            "shares": holding.shares,
            "target_percentage": holding.target_percentage,
            "current_price": holding.current_price,
            "total_value": (holding.shares * holding.current_price) if holding.current_price else None,
            "portfolio_id": holding.portfolio_id,
            "cost_basis": holding.cost_basis,
            "instrument_type": holding.instrument_type or "etf",
            "price_updated_at": holding.price_updated_at.isoformat() if holding.price_updated_at else None,
            "closed": True,
        }])

    rows = await etf.get_etf_holdings(resolved.id, current_user, db)
    if include_closed:
        listed_ids = {row["id"] for row in rows}
        extras = (
            db.query(models.ETFHolding)
            .filter(
                models.ETFHolding.user_id == current_user.id,
                models.ETFHolding.portfolio_id == resolved.id,
            )
            .all()
        )
        for holding in extras:
            if holding.id in listed_ids:
                continue
            rows.append({
                "id": holding.id,
                "jse_ticker": holding.jse_ticker,
                "etf_name": holding.etf_name,
                "region": holding.region,
                "shares": holding.shares,
                "target_percentage": holding.target_percentage,
                "current_price": holding.current_price,
                "total_value": (holding.shares * holding.current_price) if holding.current_price else None,
                "portfolio_id": holding.portfolio_id,
                "cost_basis": holding.cost_basis,
                "instrument_type": holding.instrument_type or "etf",
                "price_updated_at": holding.price_updated_at.isoformat() if holding.price_updated_at else None,
                "closed": True,
            })
    return _alias_holdings(rows)


@router.post("/portfolios/{portfolio}/holdings")
async def create_external_holding(
    portfolio: str,
    payload: ExternalHoldingCreate,
    current_user: models.User = Depends(WRITE),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    ticker = _ticker_from(payload.ticker, payload.jse_ticker)
    if not ticker:
        raise HTTPException(status_code=400, detail="ticker is required")
    if resolved.is_default_tfsa and not ticker.startswith("JSE:"):
        raise HTTPException(status_code=400, detail='TFSA tickers must start with "JSE:"')
    if payload.shares not in (0, 0.0):
        raise HTTPException(
            status_code=400,
            detail="Register the holding with shares=0, then POST a BUY transaction",
        )
    existing = find_holding_by_ticker(db, current_user.id, resolved.id, ticker)
    if existing:
        ticker = existing.jse_ticker
    created = await etf.create_etf_holding(
        ETFHoldingCreate(
            jse_ticker=ticker,
            etf_name=payload.etf_name,
            region=payload.region,
            shares=payload.shares,
            target_percentage=payload.target_percentage,
            cost_basis=payload.cost_basis,
            instrument_type=payload.instrument_type,
        ),
        resolved.id,
        current_user,
        db,
    )
    return _alias_holdings(created)


@router.put("/portfolios/{portfolio}/holdings/{holding_id}")
async def update_external_holding(
    portfolio: str,
    holding_id: int,
    update: ETFHoldingUpdate,
    current_user: models.User = Depends(WRITE),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    _holding_or_404(db, current_user.id, resolved.id, holding_id)
    updated = await etf.update_etf_holding(holding_id, update, resolved.id, current_user, db)
    return _alias_holdings(updated)


@router.delete("/portfolios/{portfolio}/holdings/{holding_id}")
async def delete_external_holding(
    portfolio: str,
    holding_id: int,
    delete_from_sheet: bool = Query(default=True),
    current_user: models.User = Depends(WRITE),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    _holding_or_404(db, current_user.id, resolved.id, holding_id)
    return await etf.delete_etf_holding(
        holding_id, delete_from_sheet, resolved.id, current_user, db
    )


@router.put("/portfolios/{portfolio}/holdings/{holding_id}/cost-basis")
async def update_external_cost_basis(
    portfolio: str,
    holding_id: int,
    data: dict,
    current_user: models.User = Depends(WRITE),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    _holding_or_404(db, current_user.id, resolved.id, holding_id)
    return await analytics.update_etf_cost_basis(holding_id, data, resolved.id, current_user, db)


@router.get("/portfolios/{portfolio}/holdings/{holding_id}/price-history")
async def get_external_holding_price_history(
    portfolio: str,
    holding_id: int,
    range: str = Query(default="1m"),
    current_user: models.User = Depends(READ),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    holding = _holding_or_404(db, current_user.id, resolved.id, holding_id)
    return await analytics.get_etf_price_history(holding.jse_ticker, range, current_user, db)


@router.get("/portfolios/{portfolio}/transactions")
async def list_external_transactions(
    portfolio: str,
    holding_id: Optional[int] = Query(default=None),
    current_user: models.User = Depends(READ),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    rows = await etf_transactions.get_etf_transactions(
        holding_id, resolved.id, current_user, db
    )
    return _alias_holdings(rows)


async def _ensure_holding_for_trade(
    db: Session,
    current_user: models.User,
    portfolio: models.InvestmentPortfolio,
    payload: ExternalTransactionCreate,
) -> models.ETFHolding:
    if payload.holding_id is not None:
        return _holding_or_404(db, current_user.id, portfolio.id, payload.holding_id)

    ticker = _ticker_from(payload.ticker, payload.jse_ticker)
    if not ticker:
        raise HTTPException(status_code=400, detail="holding_id or ticker is required")

    existing = find_holding_by_ticker(db, current_user.id, portfolio.id, ticker)
    if existing:
        return existing

    if payload.transaction_type != "BUY":
        raise HTTPException(status_code=404, detail="Holding not found")
    if portfolio.is_default_tfsa and not ticker.startswith("JSE:"):
        raise HTTPException(status_code=400, detail='TFSA tickers must start with "JSE:"')
    if not payload.etf_name or not payload.region:
        raise HTTPException(
            status_code=400,
            detail="etf_name and region are required to register a new ticker",
        )
    created = await etf.create_etf_holding(
        ETFHoldingCreate(
            jse_ticker=ticker,
            etf_name=payload.etf_name,
            region=payload.region,
            shares=0,
            target_percentage=0,
            instrument_type=payload.instrument_type or "stock",
        ),
        portfolio.id,
        current_user,
        db,
    )
    return _holding_or_404(db, current_user.id, portfolio.id, created["id"])


@router.post("/portfolios/{portfolio}/transactions")
async def create_external_transaction(
    portfolio: str,
    payload: ExternalTransactionCreate,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    current_user: models.User = Depends(WRITE),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    body = payload.model_dump()
    hashed = request_hash({"portfolio_id": resolved.id, **body})

    reservation = None
    if idempotency_key:
        existing = (
            db.query(models.ExternalInvestmentIdempotency)
            .filter(
                models.ExternalInvestmentIdempotency.user_id == current_user.id,
                models.ExternalInvestmentIdempotency.idempotency_key == idempotency_key,
            )
            .first()
        )
        if existing:
            return _idempotency_replay(existing, hashed)
        reservation = models.ExternalInvestmentIdempotency(
            user_id=current_user.id,
            idempotency_key=idempotency_key,
            request_hash=hashed,
            response_json=dict(PENDING_IDEMPOTENCY),
        )
        db.add(reservation)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            existing = (
                db.query(models.ExternalInvestmentIdempotency)
                .filter(
                    models.ExternalInvestmentIdempotency.user_id == current_user.id,
                    models.ExternalInvestmentIdempotency.idempotency_key == idempotency_key,
                )
                .first()
            )
            if existing:
                return _idempotency_replay(existing, hashed)
            raise HTTPException(status_code=409, detail="Could not reserve Idempotency-Key")
        db.refresh(reservation)

    try:
        holding = await _ensure_holding_for_trade(db, current_user, resolved, payload)
        result = await etf_transactions.create_etf_transaction(
            ETFTransactionCreate(
                holding_id=holding.id,
                transaction_type=payload.transaction_type,
                shares=payload.shares,
                price_per_share=payload.price_per_share,
                transaction_date=payload.transaction_date,
                total_cost_basis=payload.total_cost_basis,
                new_shares=payload.new_shares,
                fees=payload.fees,
                proceeds_destination=payload.proceeds_destination,
            ),
            resolved.id,
            current_user,
            db,
        )
    except Exception:
        if reservation is not None:
            db.rollback()
            pending = (
                db.query(models.ExternalInvestmentIdempotency)
                .filter(
                    models.ExternalInvestmentIdempotency.user_id == current_user.id,
                    models.ExternalInvestmentIdempotency.idempotency_key == idempotency_key,
                )
                .first()
            )
            if pending is not None and (pending.response_json or {}).get("_pending"):
                db.delete(pending)
                db.commit()
        raise

    result = _alias_holdings(result)
    if reservation is not None:
        reservation.response_json = result
        db.commit()
    return result


@router.delete("/portfolios/{portfolio}/transactions/{transaction_id}")
async def delete_external_transaction(
    portfolio: str,
    transaction_id: int,
    current_user: models.User = Depends(WRITE),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    return await etf_transactions.delete_etf_transaction(
        transaction_id, resolved.id, current_user, db
    )


@router.get("/portfolios/{portfolio}/cash")
async def get_external_cash(
    portfolio: str,
    current_user: models.User = Depends(READ),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    return await portfolio_cash.get_portfolio_cash(resolved.id, current_user, db)


@router.get("/portfolios/{portfolio}/cash/movements")
async def list_external_cash_movements(
    portfolio: str,
    current_user: models.User = Depends(READ),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    return await portfolio_cash.list_portfolio_cash_movements(resolved.id, current_user, db)


@router.post("/portfolios/{portfolio}/cash/fund")
async def fund_external_cash(
    portfolio: str,
    request: CashAmountRequest,
    current_user: models.User = Depends(WRITE),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    return await portfolio_cash.fund_portfolio_cash(resolved.id, request, current_user, db)


@router.post("/portfolios/{portfolio}/cash/withdraw")
async def withdraw_external_cash(
    portfolio: str,
    request: CashAmountRequest,
    current_user: models.User = Depends(WRITE),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    return await portfolio_cash.withdraw_portfolio_cash(resolved.id, request, current_user, db)


@router.post("/portfolios/{portfolio}/cash/adjust")
async def adjust_external_cash(
    portfolio: str,
    request: CashAdjustRequest,
    current_user: models.User = Depends(WRITE),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    return await portfolio_cash.adjust_portfolio_cash(resolved.id, request, current_user, db)


@router.delete("/portfolios/{portfolio}/cash/movements/{movement_id}")
async def delete_external_cash_movement(
    portfolio: str,
    movement_id: int,
    current_user: models.User = Depends(WRITE),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    return await portfolio_cash.delete_portfolio_cash_movement(
        resolved.id, movement_id, current_user, db
    )


@router.post("/portfolios/{portfolio}/prices/sync")
async def sync_external_prices(
    portfolio: str,
    current_user: models.User = Depends(WRITE),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    return await sheets.sync_etf_prices(resolved.id, current_user)


@router.get("/portfolios/{portfolio}/prices")
async def get_external_sheet_prices(
    portfolio: str,
    current_user: models.User = Depends(READ),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    rows = await sheets.get_sheet_prices(resolved.id, current_user)
    return _alias_holdings(rows)


@router.post("/portfolios/{portfolio}/prices/add-ticker")
async def add_external_ticker_to_sheet(
    portfolio: str,
    request: ExternalAddTickerRequest,
    current_user: models.User = Depends(WRITE),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    ticker = _ticker_from(request.ticker, request.jse_ticker)
    if not ticker:
        raise HTTPException(status_code=400, detail="ticker is required")
    return await sheets.add_etf_to_sheet(
        AddETFToSheetRequest(jse_ticker=ticker, etf_name=request.etf_name),
        resolved.id,
        current_user,
    )


@router.get("/portfolios/{portfolio}/history")
async def get_external_portfolio_history(
    portfolio: str,
    range: str = Query(default="1m"),
    current_user: models.User = Depends(READ),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    return await analytics.get_portfolio_history(range, resolved.id, current_user, db)


@router.get("/portfolios/{portfolio}/attribution")
async def get_external_attribution(
    portfolio: str,
    current_user: models.User = Depends(READ),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    rows = history.get_holding_attribution(db, current_user.id, portfolio_id=resolved.id)
    return _alias_holdings(rows)


@router.get("/portfolios/{portfolio}/growth-breakdown")
async def get_external_growth_breakdown(
    portfolio: str,
    current_user: models.User = Depends(READ),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    return history.get_growth_breakdown(db, current_user.id, portfolio_id=resolved.id)


@router.get("/portfolios/{portfolio}/daily-summary")
async def get_external_daily_summaries(
    portfolio: str,
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    current_user: models.User = Depends(READ),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    query = db.query(models.DailyPortfolioSummary).filter(
        models.DailyPortfolioSummary.user_id == current_user.id,
        models.DailyPortfolioSummary.portfolio_id == resolved.id,
    )
    if start_date:
        try:
            query = query.filter(models.DailyPortfolioSummary.date >= date.fromisoformat(start_date))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid start_date format. Use YYYY-MM-DD")
    if end_date:
        try:
            query = query.filter(models.DailyPortfolioSummary.date <= date.fromisoformat(end_date))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid end_date format. Use YYYY-MM-DD")
    summaries = query.order_by(models.DailyPortfolioSummary.date).all()
    return [
        {
            "date": str(s.date),
            "opening_value": s.opening_value,
            "closing_value": s.closing_value,
            "high_value": s.high_value,
            "low_value": s.low_value,
            "total_contributions": s.total_contributions,
            "contributions_today": s.contributions_today,
            "total_growth": s.total_growth,
            "daily_change": s.daily_change,
            "daily_change_percent": s.daily_change_percent,
        }
        for s in summaries
    ]


@router.get("/portfolios/{portfolio}/monthly-summary")
async def get_external_monthly_summaries(
    portfolio: str,
    year: Optional[int] = Query(default=None),
    current_user: models.User = Depends(READ),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    query = db.query(models.MonthlyPortfolioSummary).filter(
        models.MonthlyPortfolioSummary.user_id == current_user.id,
        models.MonthlyPortfolioSummary.portfolio_id == resolved.id,
    )
    if year:
        query = query.filter(models.MonthlyPortfolioSummary.year == year)
    summaries = query.order_by(
        models.MonthlyPortfolioSummary.year,
        models.MonthlyPortfolioSummary.month,
    ).all()
    return [
        {
            "year": s.year,
            "month": s.month,
            "opening_value": s.opening_value,
            "closing_value": s.closing_value,
            "high_value": s.high_value,
            "low_value": s.low_value,
            "average_value": s.average_value,
            "total_contributions": s.total_contributions,
            "contributions_this_month": s.contributions_this_month,
            "total_growth": s.total_growth,
            "monthly_change": s.monthly_change,
            "monthly_change_percent": s.monthly_change_percent,
        }
        for s in summaries
    ]


@router.get("/portfolios/{portfolio}/performance")
async def get_external_performance(
    portfolio: str,
    range: str = Query(default="6m"),
    current_user: models.User = Depends(READ),
    db: Session = Depends(database.get_db),
):
    if range not in ["1m", "3m", "6m", "1y", "all"]:
        raise HTTPException(status_code=400, detail="Invalid range. Use: 1m, 3m, 6m, 1y, all")
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    holdings = (
        db.query(models.ETFHolding)
        .filter(
            models.ETFHolding.user_id == current_user.id,
            models.ETFHolding.portfolio_id == resolved.id,
            models.ETFHolding.shares > 0,
        )
        .all()
    )
    ranked = []
    for holding in holdings:
        series = history.get_etf_price_history(db, holding.jse_ticker, range)
        start_price = series[0]["price"] if series else None
        end_price = series[-1]["price"] if series else holding.current_price
        change_pct = None
        if start_price and end_price and start_price > 0:
            change_pct = round(((end_price - start_price) / start_price) * 100, 2)
        ranked.append({
            "holding_id": holding.id,
            "ticker": holding.jse_ticker,
            "jse_ticker": holding.jse_ticker,
            "name": holding.etf_name,
            "shares": holding.shares,
            "start_price": start_price,
            "end_price": end_price,
            "price_change_percent": change_pct,
            "points": len(series),
        })
    ranked.sort(
        key=lambda row: row["price_change_percent"] if row["price_change_percent"] is not None else float("-inf"),
        reverse=True,
    )
    return {
        "portfolio_id": resolved.id,
        "slug": resolved.slug,
        "range": range,
        "currency_code": resolved.currency_code or "ZAR",
        "holdings": ranked,
        "best": ranked[0] if ranked else None,
    }


@router.post("/portfolios/{portfolio}/rebalance")
async def rebalance_external_portfolio(
    portfolio: str,
    request: ExternalRebalanceRequest = ExternalRebalanceRequest(),
    current_user: models.User = Depends(READ),
    db: Session = Depends(database.get_db),
):
    resolved = resolve_sheets_portfolio(db, current_user.id, portfolio)
    holdings = await etf.get_etf_holdings(resolved.id, current_user, db)
    etfs = [
        {
            "ETF": h["etf_name"],
            "Region": h["region"],
            "Target_Percentage": h["target_percentage"],
            "Current_Value": h["total_value"] or 0,
        }
        for h in holdings
    ]
    actions, over, under = calculate_rebalancing(etfs, request.threshold)
    by_name = {h["etf_name"]: h for h in holdings}
    enriched = []
    for action in actions:
        sell = by_name.get(action["sell_etf"])
        buy = by_name.get(action["buy_etf"])
        sell_price = (sell or {}).get("current_price") or 0
        buy_price = (buy or {}).get("current_price") or 0
        enriched.append({
            **action,
            "sell_ticker": (sell or {}).get("jse_ticker"),
            "buy_ticker": (buy or {}).get("jse_ticker"),
            "sell_holding_id": (sell or {}).get("id"),
            "buy_holding_id": (buy or {}).get("id"),
            "sell_shares": round(action["amount"] / sell_price, 4) if sell_price else None,
            "buy_shares": round(action["amount"] / buy_price, 4) if buy_price else None,
        })
    return {
        "portfolio_id": resolved.id,
        "threshold": request.threshold,
        "currency_code": resolved.currency_code or "ZAR",
        "actions": enriched,
        "over_allocated": over,
        "under_allocated": under,
    }
