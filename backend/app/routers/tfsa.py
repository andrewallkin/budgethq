import logging
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from pydantic import BaseModel
from typing import List, Optional
from datetime import date, datetime
from .. import models, database, auth, utils

logger = logging.getLogger(__name__)
from ..tax_engine import get_tax_config
from ..portfolio_cash import (
    PortfolioCashError,
    adjust_contribution_amount,
    credit_tfsa_contribution,
    default_tfsa_portfolio,
    reverse_contribution_for_deposit,
)
from ..portfolio_service import ensure_default_tfsa_portfolio
from .. import history


def _snapshot_portfolio_cash(db: Session, user_id: int, portfolio_id: int) -> None:
    try:
        history.record_manual_portfolio_snapshot(
            db, user_id, portfolio_id, snapshot_type="manual"
        )
    except Exception as exc:
        logger.warning("Failed to snapshot portfolio after TFSA cash change: %s", exc)

# TFSA Contribution Models
class TFSADepositBase(BaseModel):
    id: Optional[int] = None
    amount: float
    date: str  # ISO format date string

class TFSAHistoricalContributionBase(BaseModel):
    id: Optional[int] = None
    financial_year: str  # e.g., "2018/19"
    amount: float

class TFSAContributionData(BaseModel):
    historical_contributions: List[TFSAHistoricalContributionBase]
    deposits: List[TFSADepositBase]
    # Optional client-provided financial year start kept for backward compatibility;
    # server will always derive the correct FY from deposit dates / current date.
    financial_year_start: Optional[int] = None
    current_financial_year_start: Optional[int] = None

router = APIRouter(prefix="/tfsa", tags=["tfsa"])


def _parse_deposit_date(raw: Optional[str]) -> Optional[date]:
    deposit_date_str = raw.replace('Z', '').split('T')[0] if raw else None
    return date.fromisoformat(deposit_date_str) if deposit_date_str else None


def _deposit_datetime(deposit_date: Optional[date]) -> Optional[datetime]:
    if not deposit_date:
        return None
    return datetime.combine(deposit_date, datetime.min.time())


@router.get("/contributions")
async def get_tfsa_contributions(
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db)
):
    # Determine current SA financial year start using shared utility
    financial_year_start = utils.get_sa_financial_year_start()

    # Get historical contributions by year
    historical_contributions = db.query(models.TFSAHistoricalContribution).filter(
        models.TFSAHistoricalContribution.user_id == current_user.id
    ).all()

    # Get deposits for current financial year
    deposits = db.query(models.TFSADeposit).filter(
        models.TFSADeposit.user_id == current_user.id,
        models.TFSADeposit.financial_year_start == financial_year_start
    ).all()

    tax_config = get_tax_config(financial_year_start)

    return {
        "historical_contributions": [
            {
                "id": h.id,
                "financial_year": h.financial_year,
                "amount": h.amount
            }
            for h in historical_contributions
        ],
        "financial_year_start": financial_year_start,
        "current_financial_year_label": utils.format_sa_financial_year_label(financial_year_start),
        "annual_limit": tax_config["tfsa_annual_limit"],
        "deposits": [
            {
                "id": d.id,
                "amount": d.amount,
                "date": d.deposit_date.isoformat() if d.deposit_date else None
            }
            for d in deposits
        ]
    }

@router.post("/contributions")
async def save_tfsa_contributions(
    data: TFSAContributionData,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db)
):
    ensure_default_tfsa_portfolio(db, current_user.id)

    # Clear and update historical contributions
    db.query(models.TFSAHistoricalContribution).filter(
        models.TFSAHistoricalContribution.user_id == current_user.id
    ).delete()

    for hist in data.historical_contributions:
        db.add(models.TFSAHistoricalContribution(
            user_id=current_user.id,
            financial_year=hist.financial_year,
            amount=hist.amount
        ))

    tfsa_portfolio = default_tfsa_portfolio(db, current_user.id)

    incoming = []
    fy_starts_seen = set()
    for deposit in data.deposits:
        deposit_date = _parse_deposit_date(deposit.date)
        fy_start = (
            utils.get_sa_financial_year_start(deposit_date)
            if deposit_date
            else utils.get_sa_financial_year_start()
        )
        fy_starts_seen.add(fy_start)
        incoming.append({
            "id": deposit.id,
            "amount": float(deposit.amount or 0),
            "date": deposit_date,
            "fy_start": fy_start,
        })

    if not fy_starts_seen:
        fy_starts_seen.add(utils.get_sa_financial_year_start())

    existing = db.query(models.TFSADeposit).filter(
        models.TFSADeposit.user_id == current_user.id,
        models.TFSADeposit.financial_year_start.in_(list(fy_starts_seen)),
    ).all()
    existing_by_id = {d.id: d for d in existing}
    unmatched_existing = list(existing)
    matched_existing_ids = set()

    try:
        for item in incoming:
            matched = None
            # Client-side temp ids (Date.now()) are not database ids.
            if item["id"] and item["id"] in existing_by_id:
                matched = existing_by_id[item["id"]]
            else:
                for candidate in unmatched_existing:
                    if candidate.id in matched_existing_ids:
                        continue
                    if (
                        float(candidate.amount or 0) == item["amount"]
                        and candidate.deposit_date == item["date"]
                    ):
                        matched = candidate
                        break

            if matched:
                matched_existing_ids.add(matched.id)
                if float(matched.amount or 0) != item["amount"] and tfsa_portfolio:
                    adjust_contribution_amount(db, tfsa_portfolio, matched, item["amount"])
                matched.amount = item["amount"]
                matched.deposit_date = item["date"]
                matched.financial_year_start = item["fy_start"]
            else:
                new_deposit = models.TFSADeposit(
                    user_id=current_user.id,
                    amount=item["amount"],
                    deposit_date=item["date"],
                    financial_year_start=item["fy_start"],
                )
                db.add(new_deposit)
                db.flush()
                if tfsa_portfolio and item["amount"] > 0:
                    credit_tfsa_contribution(
                        db,
                        tfsa_portfolio,
                        user_id=current_user.id,
                        amount=item["amount"],
                        deposit_id=new_deposit.id,
                        movement_date=_deposit_datetime(item["date"]),
                    )

        for leftover in existing:
            if leftover.id in matched_existing_ids:
                continue
            if tfsa_portfolio:
                reverse_contribution_for_deposit(db, tfsa_portfolio, leftover)
            db.delete(leftover)
    except PortfolioCashError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    db.commit()
    if tfsa_portfolio:
        _snapshot_portfolio_cash(db, current_user.id, tfsa_portfolio.id)
    saved_deposits = db.query(models.TFSADeposit).filter(
        models.TFSADeposit.user_id == current_user.id,
        models.TFSADeposit.financial_year_start == utils.get_sa_financial_year_start(),
    ).all()
    logger.info(
        "TFSA contributions saved",
        extra={
            "user_id": current_user.id,
            "historical_count": len(data.historical_contributions),
            "deposit_count": len(data.deposits),
        },
    )
    return {
        "status": "success",
        "deposits": [
            {
                "id": d.id,
                "amount": d.amount,
                "date": d.deposit_date.isoformat() if d.deposit_date else None,
            }
            for d in saved_deposits
        ],
    }
