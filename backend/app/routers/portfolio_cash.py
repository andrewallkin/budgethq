import logging
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import auth, database, history, models
from ..portfolio_cash import (
    USER_CASH_ACTIONS,
    PortfolioCashError,
    adjust_cash,
    cash_balance_of,
    fund_cash,
    reverse_user_cash_movement,
    withdraw_cash,
)
from ..portfolio_service import resolve_user_portfolio
from ..utils import get_sast_now

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/investments", tags=["portfolio-cash"])


class CashAmountRequest(BaseModel):
    amount: float
    movement_date: Optional[str] = None


class CashAdjustRequest(BaseModel):
    cash_balance: float
    movement_date: Optional[str] = None


def _parse_movement_date(raw: Optional[str]) -> datetime:
    if not raw:
        return get_sast_now()
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return get_sast_now()


def _portfolio_or_404(db: Session, user_id: int, portfolio_id: int) -> models.InvestmentPortfolio:
    return resolve_user_portfolio(db, user_id, portfolio_id=portfolio_id)


def _snapshot_portfolio_cash(db: Session, user_id: int, portfolio_id: int) -> None:
    try:
        history.record_manual_portfolio_snapshot(
            db, user_id, portfolio_id, snapshot_type="manual"
        )
    except Exception as exc:
        logger.warning("Failed to snapshot portfolio after cash change: %s", exc)


def _movement_payload(movement: models.PortfolioCashMovement) -> dict:
    return {
        "id": movement.id,
        "portfolio_id": movement.portfolio_id,
        "movement_type": movement.movement_type,
        "amount": movement.amount,
        "cash_balance_after": movement.cash_balance_after,
        "movement_date": (movement.movement_date.isoformat() + "Z") if movement.movement_date else None,
        "created_at": (movement.created_at.isoformat() + "Z") if movement.created_at else None,
        "etf_transaction_id": movement.etf_transaction_id,
        "tfsa_deposit_id": movement.tfsa_deposit_id,
    }


@router.get("/{portfolio_id}/cash")
async def get_portfolio_cash(
    portfolio_id: int,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    portfolio = _portfolio_or_404(db, current_user.id, portfolio_id)
    return {
        "portfolio_id": portfolio.id,
        "cash_balance": cash_balance_of(portfolio),
        "currency_code": portfolio.currency_code or "ZAR",
    }


@router.get("/{portfolio_id}/cash/movements")
async def list_portfolio_cash_movements(
    portfolio_id: int,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    portfolio = _portfolio_or_404(db, current_user.id, portfolio_id)
    movements = (
        db.query(models.PortfolioCashMovement)
        .filter(
            models.PortfolioCashMovement.user_id == current_user.id,
            models.PortfolioCashMovement.portfolio_id == portfolio.id,
        )
        .order_by(models.PortfolioCashMovement.created_at.desc())
        .all()
    )
    return [_movement_payload(m) for m in movements]


@router.post("/{portfolio_id}/cash/fund")
async def fund_portfolio_cash(
    portfolio_id: int,
    request: CashAmountRequest,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    portfolio = _portfolio_or_404(db, current_user.id, portfolio_id)
    try:
        movement = fund_cash(
            db,
            portfolio,
            user_id=current_user.id,
            amount=request.amount,
            movement_date=_parse_movement_date(request.movement_date),
        )
        db.commit()
        db.refresh(portfolio)
        db.refresh(movement)
    except PortfolioCashError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _snapshot_portfolio_cash(db, current_user.id, portfolio.id)
    logger.info("Portfolio cash funded", extra={"user_id": current_user.id, "portfolio_id": portfolio.id})
    return {"cash_balance": cash_balance_of(portfolio), "movement": _movement_payload(movement)}


@router.post("/{portfolio_id}/cash/withdraw")
async def withdraw_portfolio_cash(
    portfolio_id: int,
    request: CashAmountRequest,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    portfolio = _portfolio_or_404(db, current_user.id, portfolio_id)
    try:
        movement = withdraw_cash(
            db,
            portfolio,
            user_id=current_user.id,
            amount=request.amount,
            movement_date=_parse_movement_date(request.movement_date),
        )
        db.commit()
        db.refresh(portfolio)
        db.refresh(movement)
    except PortfolioCashError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _snapshot_portfolio_cash(db, current_user.id, portfolio.id)
    logger.info("Portfolio cash withdrawn", extra={"user_id": current_user.id, "portfolio_id": portfolio.id})
    return {"cash_balance": cash_balance_of(portfolio), "movement": _movement_payload(movement)}


@router.post("/{portfolio_id}/cash/adjust")
async def adjust_portfolio_cash(
    portfolio_id: int,
    request: CashAdjustRequest,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    portfolio = _portfolio_or_404(db, current_user.id, portfolio_id)
    try:
        movement = adjust_cash(
            db,
            portfolio,
            user_id=current_user.id,
            new_balance=request.cash_balance,
            movement_date=_parse_movement_date(request.movement_date),
        )
        db.commit()
        db.refresh(portfolio)
        db.refresh(movement)
    except PortfolioCashError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _snapshot_portfolio_cash(db, current_user.id, portfolio.id)
    logger.info("Portfolio cash adjusted", extra={"user_id": current_user.id, "portfolio_id": portfolio.id})
    return {"cash_balance": cash_balance_of(portfolio), "movement": _movement_payload(movement)}


@router.delete("/{portfolio_id}/cash/movements/{movement_id}")
async def delete_portfolio_cash_movement(
    portfolio_id: int,
    movement_id: int,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    portfolio = _portfolio_or_404(db, current_user.id, portfolio_id)
    movement = (
        db.query(models.PortfolioCashMovement)
        .filter(
            models.PortfolioCashMovement.id == movement_id,
            models.PortfolioCashMovement.user_id == current_user.id,
            models.PortfolioCashMovement.portfolio_id == portfolio.id,
        )
        .first()
    )
    if not movement:
        raise HTTPException(status_code=404, detail="Cash movement not found")
    if movement.movement_type not in USER_CASH_ACTIONS:
        raise HTTPException(
            status_code=400,
            detail="Delete the related buy, sell, or contribution instead",
        )
    try:
        reverse_user_cash_movement(db, portfolio, movement)
        db.commit()
        db.refresh(portfolio)
    except PortfolioCashError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _snapshot_portfolio_cash(db, current_user.id, portfolio.id)
    return {"cash_balance": cash_balance_of(portfolio)}
