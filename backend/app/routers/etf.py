import csv
import io
import logging
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel
from sqlalchemy import or_
from sqlalchemy.orm import Session

from .. import auth, database, history, models
from ..portfolio_cash import (
    PortfolioCashError,
    apply_buy_cash,
    ensure_cash_for_buy,
    holding_buy_cost,
    reverse_holding_trade_cash,
)
from ..portfolio_service import resolve_user_portfolio
from ..sheets_service import get_sheets_service
from ..utils import get_sast_now

logger = logging.getLogger(__name__)


def _normalize_instrument_type(raw: Optional[str]) -> str:
    v = (raw or "etf").strip().lower()
    if v not in ("etf", "stock"):
        raise HTTPException(status_code=400, detail='instrument_type must be "etf" or "stock"')
    return v


class ETFHoldingCreate(BaseModel):
    jse_ticker: str
    etf_name: str
    region: str
    shares: float
    target_percentage: float = 0.0
    cost_basis: Optional[float] = None
    instrument_type: Optional[str] = "etf"


class ETFHoldingUpdate(BaseModel):
    shares: Optional[float] = None
    target_percentage: Optional[float] = None
    region: Optional[str] = None
    instrument_type: Optional[str] = None


router = APIRouter(prefix="/etf", tags=["etf-holdings"])

@router.get("/holdings")
async def get_etf_holdings(
    portfolio_id: Optional[int] = Query(default=None),
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    portfolio = resolve_user_portfolio(db, current_user.id, portfolio_id=portfolio_id)
    holdings = db.query(models.ETFHolding).filter(
        models.ETFHolding.user_id == current_user.id,
        models.ETFHolding.portfolio_id == portfolio.id,
        or_(models.ETFHolding.shares > 0, models.ETFHolding.target_percentage > 0)
    ).all()

    result = []
    for h in holdings:
        total_value = (h.shares * h.current_price) if h.current_price else None

        # Calculate gain/loss
        gain_loss_percentage = None
        gain_loss_amount = None
        if total_value is not None and h.cost_basis > 0:
            gain_loss_amount = total_value - h.cost_basis
            gain_loss_percentage = (gain_loss_amount / h.cost_basis) * 100

        result.append({
            "id": h.id,
            "jse_ticker": h.jse_ticker,
            "etf_name": h.etf_name,
            "region": h.region,
            "shares": h.shares,
            "target_percentage": h.target_percentage,
            "current_price": h.current_price,
            "total_value": total_value,
            "portfolio_id": h.portfolio_id,
            "cost_basis": h.cost_basis,
            "gain_loss_percentage": gain_loss_percentage,
            "gain_loss_amount": gain_loss_amount,
            "instrument_type": h.instrument_type or "etf",
            "price_updated_at": (h.price_updated_at.isoformat()) if h.price_updated_at else None
        })

    return result

@router.post("/holdings")
async def create_etf_holding(
    holding: ETFHoldingCreate,
    portfolio_id: Optional[int] = Query(default=None),
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    portfolio = resolve_user_portfolio(db, current_user.id, portfolio_id=portfolio_id)
    wanted = (holding.jse_ticker or "").strip().upper()
    holding.jse_ticker = wanted
    existing = None
    for row in db.query(models.ETFHolding).filter(
        models.ETFHolding.user_id == current_user.id,
        models.ETFHolding.portfolio_id == portfolio.id,
    ).all():
        if (row.jse_ticker or "").strip().upper() == wanted:
            existing = row
            break

    if existing:
        # If it exists but has 0 shares, allow re-adding it (reactivate)
        if existing.shares > 0:
            raise HTTPException(
                status_code=400,
                detail=f"Holding for {holding.jse_ticker} already exists with {existing.shares} shares. Use transaction system to buy more shares."
            )
        # If shares == 0, we'll update it below instead of creating new

    sheets_service = get_sheets_service(current_user.id, portfolio.id)
    current_price = None
    price_updated_at = None

    if sheets_service.is_available():
        current_price = sheets_service.get_price_for_ticker(holding.jse_ticker)
        if current_price:
            price_updated_at = get_sast_now()

    # Handle existing holding with 0 shares (reactivate it)
    if existing and existing.shares == 0:
        existing.shares = holding.shares
        existing.target_percentage = holding.target_percentage
        existing.region = holding.region
        existing.etf_name = holding.etf_name  # Update name in case it changed
        existing.instrument_type = _normalize_instrument_type(holding.instrument_type)
        existing.current_price = current_price
        existing.price_updated_at = price_updated_at

        intended_cost_basis = 0.0
        if holding.cost_basis is not None:
            if holding.cost_basis < 0:
                raise HTTPException(status_code=400, detail="cost_basis must be non-negative")
            intended_cost_basis = float(holding.cost_basis)
        elif existing.shares and existing.current_price:
            intended_cost_basis = existing.shares * existing.current_price

        if existing.shares > 0:
            existing.cost_basis = 0.0
        elif holding.cost_basis is not None:
            existing.cost_basis = float(holding.cost_basis)
        else:
            existing.cost_basis = 0.0

        buy_cost = holding_buy_cost(existing.shares, existing.current_price, intended_cost_basis)
        if existing.shares > 0:
            if buy_cost <= 0:
                db.rollback()
                raise HTTPException(
                    status_code=400,
                    detail="Enter a cost basis or sync prices before adding shares.",
                )
            try:
                ensure_cash_for_buy(portfolio, buy_cost)
            except PortfolioCashError as exc:
                db.rollback()
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        # Re-add to Google Sheet if not already there
        sheet_added = False
        if sheets_service.is_available() and not sheets_service.check_ticker_exists(holding.jse_ticker):
            sheet_added = sheets_service.add_etf_to_sheet(holding.jse_ticker, holding.etf_name)

        db.flush()

        transaction_created = False
        new_transaction = None
        if existing.shares > 0:
            price_per_share = 0.0
            total_tx_value = 0.0
            if intended_cost_basis > 0:
                price_per_share = intended_cost_basis / existing.shares
                total_tx_value = intended_cost_basis
            elif existing.current_price and existing.current_price > 0:
                price_per_share = existing.current_price
                total_tx_value = existing.shares * existing.current_price

            new_transaction = models.ETFTransaction(
                user_id=current_user.id,
                portfolio_id=portfolio.id,
                holding_id=existing.id,
                transaction_type="BUY",
                shares=existing.shares,
                price_per_share=price_per_share,
                total_value=total_tx_value,
                fees=0,
                transaction_date=get_sast_now(),
            )
            db.add(new_transaction)
            db.flush()
            try:
                apply_buy_cash(db, portfolio, new_transaction)
            except PortfolioCashError as exc:
                db.rollback()
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            transaction_created = True

        db.commit()
        db.refresh(existing)
        if new_transaction is not None:
            db.refresh(new_transaction)
            try:
                history.record_transaction_snapshot(db, current_user.id, new_transaction.id)
            except Exception as e:
                logger.warning("Failed to record transaction snapshot for reactivated holding: %s", e)
            db.refresh(existing)

        total_value = (existing.shares * existing.current_price) if existing.current_price else None

        return {
            "id": existing.id,
            "jse_ticker": existing.jse_ticker,
            "etf_name": existing.etf_name,
            "region": existing.region,
            "shares": existing.shares,
            "target_percentage": existing.target_percentage,
            "current_price": existing.current_price,
            "total_value": total_value,
            "cost_basis": existing.cost_basis,
            "instrument_type": existing.instrument_type or "etf",
            "price_updated_at": (existing.price_updated_at.isoformat() + "Z") if existing.price_updated_at else None,
            "reactivated": True,
            "sheet_added": sheet_added,
            "transaction_created": transaction_created,
        }

    new_holding = models.ETFHolding(
        user_id=current_user.id,
        portfolio_id=portfolio.id,
        jse_ticker=holding.jse_ticker,
        etf_name=holding.etf_name,
        region=holding.region,
        shares=holding.shares,
        target_percentage=holding.target_percentage,
        current_price=current_price,
        price_updated_at=price_updated_at,
        instrument_type=_normalize_instrument_type(holding.instrument_type),
    )

    # Calculate intended cost_basis (for transaction calculation)
    # We'll reset cost_basis to 0 before creating transaction, then let transaction update it
    intended_cost_basis = 0.0
    if holding.cost_basis is not None:
        if holding.cost_basis < 0:
            raise HTTPException(status_code=400, detail="cost_basis must be non-negative")
        intended_cost_basis = float(holding.cost_basis)
    elif new_holding.shares and new_holding.current_price:
        intended_cost_basis = new_holding.shares * new_holding.current_price

    # Initialize cost_basis to 0 - it will be set correctly by the transaction snapshot
    # This prevents double-counting when update_cost_basis_for_transaction adds the transaction value
    new_holding.cost_basis = 0.0

    buy_cost = holding_buy_cost(new_holding.shares, new_holding.current_price, intended_cost_basis)
    if new_holding.shares > 0:
        if buy_cost <= 0:
            raise HTTPException(
                status_code=400,
                detail="Enter a cost basis or sync prices before adding shares.",
            )
        try:
            ensure_cash_for_buy(portfolio, buy_cost)
        except PortfolioCashError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    db.add(new_holding)
    db.flush()
    logger.info(
        "ETF holding created",
        extra={"user_id": current_user.id, "holding_id": new_holding.id, "jse_ticker": holding.jse_ticker},
    )
    # If shares > 0, create a BUY transaction record (mandatory for audit trail)
    transaction_created = False
    new_transaction = None
    if new_holding.shares > 0:
        # Calculate price_per_share and total_value for the transaction
        # Use intended_cost_basis if available, otherwise use current_price
        price_per_share = 0.0
        total_value = 0.0
        
        if intended_cost_basis > 0:
            # Use intended_cost_basis to calculate price_per_share
            price_per_share = intended_cost_basis / new_holding.shares
            total_value = intended_cost_basis
        elif new_holding.current_price and new_holding.current_price > 0:
            # Fallback to current_price
            price_per_share = new_holding.current_price
            total_value = new_holding.shares * new_holding.current_price
        # Else: use 0 values as final fallback (transaction still created for audit trail)
        
        # Create BUY transaction record
        new_transaction = models.ETFTransaction(
            user_id=current_user.id,
            portfolio_id=portfolio.id,
            holding_id=new_holding.id,
            transaction_type="BUY",
            shares=new_holding.shares,
            price_per_share=price_per_share,
            total_value=total_value,
            fees=0,
            transaction_date=get_sast_now()
        )
        
        db.add(new_transaction)
        db.flush()
        try:
            apply_buy_cash(db, portfolio, new_transaction)
        except PortfolioCashError as exc:
            db.rollback()
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        transaction_created = True

    db.commit()
    db.refresh(new_holding)
    if new_transaction is not None:
        db.refresh(new_transaction)
        # Record transaction snapshot for historical tracking
        # This will also update cost_basis via update_cost_basis_for_transaction
        # Since cost_basis starts at 0, it will be set to total_value correctly
        try:
            history.record_transaction_snapshot(db, current_user.id, new_transaction.id)
        except Exception as e:
            # Don't fail the holding creation if snapshot fails
            print(f"Warning: Failed to record transaction snapshot: {e}")
        
        # Refresh holding to get updated cost_basis after transaction snapshot
        db.refresh(new_holding)

    total_value = (new_holding.shares * new_holding.current_price) if new_holding.current_price else None

    return {
        "id": new_holding.id,
        "jse_ticker": new_holding.jse_ticker,
        "etf_name": new_holding.etf_name,
        "region": new_holding.region,
        "shares": new_holding.shares,
        "target_percentage": new_holding.target_percentage,
        "current_price": new_holding.current_price,
        "total_value": total_value,
        "cost_basis": new_holding.cost_basis,
        "instrument_type": new_holding.instrument_type or "etf",
        "price_updated_at": (new_holding.price_updated_at.isoformat() + "Z") if new_holding.price_updated_at else None,
        "transaction_created": transaction_created
    }

@router.put("/holdings/{holding_id}")
async def update_etf_holding(
    holding_id: int,
    update: ETFHoldingUpdate,
    portfolio_id: Optional[int] = Query(default=None),
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    portfolio = resolve_user_portfolio(db, current_user.id, portfolio_id=portfolio_id)
    holding = db.query(models.ETFHolding).filter(
        models.ETFHolding.id == holding_id,
        models.ETFHolding.user_id == current_user.id,
        models.ETFHolding.portfolio_id == portfolio.id,
    ).first()

    if not holding:
        raise HTTPException(status_code=404, detail="Holding not found")

    if update.shares is not None:
        holding.shares = update.shares
    if update.target_percentage is not None:
        holding.target_percentage = update.target_percentage
    if update.region is not None:
        holding.region = update.region
    if update.instrument_type is not None:
        holding.instrument_type = _normalize_instrument_type(update.instrument_type)

    db.commit()
    db.refresh(holding)

    total_value = (holding.shares * holding.current_price) if holding.current_price else None

    return {
        "id": holding.id,
        "jse_ticker": holding.jse_ticker,
        "etf_name": holding.etf_name,
        "region": holding.region,
        "shares": holding.shares,
        "target_percentage": holding.target_percentage,
        "current_price": holding.current_price,
        "total_value": total_value,
        "price_updated_at": (holding.price_updated_at.isoformat() + "Z") if holding.price_updated_at else None,
        "instrument_type": holding.instrument_type or "etf",
    }

@router.delete("/holdings/{holding_id}")
async def delete_etf_holding(
    holding_id: int,
    delete_from_sheet: bool = True,
    portfolio_id: Optional[int] = Query(default=None),
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    portfolio = resolve_user_portfolio(db, current_user.id, portfolio_id=portfolio_id)
    holding = db.query(models.ETFHolding).filter(
        models.ETFHolding.id == holding_id,
        models.ETFHolding.user_id == current_user.id,
        models.ETFHolding.portfolio_id == portfolio.id,
    ).first()

    if not holding:
        raise HTTPException(status_code=404, detail="Holding not found")

    jse_ticker = holding.jse_ticker

    try:
        reverse_holding_trade_cash(db, portfolio, holding_id)
        db.flush()
    except PortfolioCashError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Delete associated transactions first
    db.query(models.ETFTransaction).filter(
        models.ETFTransaction.holding_id == holding_id,
        models.ETFTransaction.portfolio_id == portfolio.id,
    ).delete()

    db.delete(holding)
    db.commit()
    logger.info(
        "ETF holding deleted",
        extra={"user_id": current_user.id, "holding_id": holding_id, "jse_ticker": holding.jse_ticker},
    )
    # Also delete from Google Sheet if requested (user-specific sheet)
    sheet_deleted = False
    if delete_from_sheet:
        sheets_service = get_sheets_service(current_user.id, portfolio.id)
        if sheets_service.is_available():
            sheet_deleted = sheets_service.delete_etf_from_sheet(jse_ticker)

    return {
        "status": "success",
        "message": f"Holding {holding_id} deleted",
        "sheet_deleted": sheet_deleted
    }

@router.post("/bulk-import")
async def bulk_import_holdings(
    file: UploadFile = File(...),
    portfolio_id: Optional[int] = Query(default=None),
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """
    Bulk import ETF holdings from a CSV file (UPSERT mode).

    - If holding exists: Updates shares, target_percentage, and region
    - If holding doesn't exist: Creates new holding
    - Google Sheets: Adds ticker if not present, skips if exists
    - Cash is unchanged: import is a holdings snapshot, same as share-count adjust

    Required columns: ticker (CSV header `ticker` or `jse_ticker`), etf_name, region, shares (target_percentage required when portfolio tracks allocation).
    Optional column: instrument_type (etf or stock); defaults to etf.

    For portfolios with target allocation off, omit target_percentage (each row defaults to 0%).
    """
    if not file.filename.endswith('.csv'):
        raise HTTPException(status_code=400, detail="File must be a CSV")

    content = await file.read()
    decoded = content.decode('utf-8')
    reader = csv.DictReader(io.StringIO(decoded))

    portfolio = resolve_user_portfolio(db, current_user.id, portfolio_id=portfolio_id)
    strict_targets = portfolio.is_default_tfsa or bool(portfolio.target_allocation_enabled)

    required_columns = {'jse_ticker', 'etf_name', 'region', 'shares'}
    if strict_targets:
        required_columns.add('target_percentage')

    raw_fields = set(reader.fieldnames or [])
    has_ticker_col = 'jse_ticker' in raw_fields or 'ticker' in raw_fields

    missing_labels = []
    for col in sorted(required_columns):
        if col == 'jse_ticker':
            if not has_ticker_col:
                missing_labels.append('ticker')
        elif col not in raw_fields:
            missing_labels.append(col)

    if missing_labels:
        raise HTTPException(
            status_code=400,
            detail=f"Missing required columns: {', '.join(missing_labels)}"
        )

    sheets_service = get_sheets_service(current_user.id, portfolio.id)
    prices_map = {}
    sheets_available = sheets_service.is_available()

    if sheets_available:
        all_prices = sheets_service.get_all_etf_prices()
        prices_map = {p['jse_ticker']: p['current_price'] for p in all_prices}

    created_count = 0
    updated_count = 0
    failed_count = 0
    errors = []
    added_to_sheet = 0

    for row_num, row in enumerate(reader, start=2):
        try:
            jse_ticker = (row.get('jse_ticker') or row.get('ticker') or '').strip()
            etf_name = row['etf_name'].strip()
            if not jse_ticker:
                errors.append(f"Row {row_num}: Ticker is required")
                failed_count += 1
                continue

            # Check if already exists in database
            existing = db.query(models.ETFHolding).filter(
                models.ETFHolding.user_id == current_user.id,
                models.ETFHolding.portfolio_id == portfolio.id,
                models.ETFHolding.jse_ticker == jse_ticker
            ).first()

            # Add to Google Sheet if not already there
            if sheets_available:
                if not sheets_service.check_ticker_exists(jse_ticker):
                    try:
                        if sheets_service.add_etf_to_sheet(jse_ticker, etf_name):
                            added_to_sheet += 1
                            # Refresh prices after adding
                            all_prices = sheets_service.get_all_etf_prices()
                            prices_map = {p['jse_ticker']: p['current_price'] for p in all_prices}
                    except Exception as sheet_err:
                        errors.append(f"Row {row_num}: Added to DB but failed to add to sheet - {str(sheet_err)}")

            # Handle empty shares (for ETFs you plan to buy)
            shares_str = row['shares'].strip()
            shares = float(shares_str) if shares_str else 0.0
            tgt_cell = row.get('target_percentage', '') or ''
            tgt_str = str(tgt_cell).strip()
            target_pct = float(tgt_str) if tgt_str else 0.0
            region = row['region'].strip()

            inst_raw = row.get("instrument_type") or row.get("Instrument_Type")
            inst_type = _normalize_instrument_type(inst_raw) if inst_raw and str(inst_raw).strip() else "etf"

            if shares < 0:
                errors.append(f"Row {row_num}: Shares cannot be negative")
                failed_count += 1
                continue

            current_price = prices_map.get(jse_ticker)
            price_updated_at = get_sast_now() if current_price else None

            # Calculate cost_basis as shares × current_price (initialize at current value)
            cost_basis = (shares * current_price) if (shares and current_price) else 0

            if existing:
                # UPDATE existing holding
                existing.shares = shares
                existing.target_percentage = target_pct
                existing.region = region
                existing.etf_name = etf_name  # Update name in case it changed
                if inst_raw and str(inst_raw).strip():
                    existing.instrument_type = inst_type
                if current_price:
                    existing.current_price = current_price
                    existing.price_updated_at = price_updated_at
                # Update cost_basis to match new share count (reset to current value)
                existing.cost_basis = cost_basis
                updated_count += 1
            else:
                # CREATE new holding
                new_holding = models.ETFHolding(
                    user_id=current_user.id,
                    portfolio_id=portfolio.id,
                    jse_ticker=jse_ticker,
                    etf_name=etf_name,
                    region=region,
                    shares=shares,
                    target_percentage=target_pct,
                    current_price=current_price,
                    price_updated_at=price_updated_at,
                    cost_basis=cost_basis,
                    instrument_type=inst_type,
                )
                db.add(new_holding)
                created_count += 1

        except ValueError as e:
            errors.append(f"Row {row_num}: Invalid number format - {str(e)}")
            failed_count += 1
        except Exception as e:
            errors.append(f"Row {row_num}: {str(e)}")
            failed_count += 1

    db.commit()

    if created_count + updated_count > 0:
        try:
            history.record_manual_portfolio_snapshot(
                db,
                current_user.id,
                portfolio.id,
                snapshot_type="manual",
            )
        except Exception as e:
            logger.warning("bulk-import portfolio snapshot failed: %s", e)

    return {
        "created": created_count,
        "updated": updated_count,
        "failed": failed_count,
        "errors": errors,
        "added_to_sheet": added_to_sheet
    }
