"""Cash ledger for Google Sheets investment portfolios."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

from . import models
from .utils import get_sast_now

CASH_EPSILON = 0.005
PROCEEDS_CASH = "cash"
PROCEEDS_WITHDRAW = "withdraw"

MOVEMENT_FUND = "FUND"
MOVEMENT_WITHDRAW = "WITHDRAW"
MOVEMENT_ADJUST = "ADJUST"
MOVEMENT_CONTRIBUTION = "CONTRIBUTION"
MOVEMENT_SELL_PROCEEDS = "SELL_PROCEEDS"
MOVEMENT_BUY_SPEND = "BUY_SPEND"

USER_CASH_ACTIONS = {MOVEMENT_FUND, MOVEMENT_WITHDRAW, MOVEMENT_ADJUST}


class PortfolioCashError(ValueError):
    """Raised when a cash movement is invalid."""


def money(value: Optional[float]) -> float:
    return round(float(value or 0.0), 2)


def cash_balance_of(portfolio: models.InvestmentPortfolio) -> float:
    return money(getattr(portfolio, "cash_balance", 0.0))


def _ensure_non_negative(balance: float) -> float:
    rounded = money(balance)
    if rounded < -CASH_EPSILON:
        raise PortfolioCashError("Cash balance cannot be negative")
    return 0.0 if abs(rounded) < CASH_EPSILON else rounded


def apply_cash_balance(portfolio: models.InvestmentPortfolio, delta: float) -> float:
    """Apply a signed cash delta without writing a ledger row."""
    new_balance = _ensure_non_negative(cash_balance_of(portfolio) + float(delta))
    portfolio.cash_balance = new_balance
    return new_balance


def apply_cash_delta(
    db: Session,
    portfolio: models.InvestmentPortfolio,
    *,
    user_id: int,
    movement_type: str,
    delta: float,
    movement_date: Optional[datetime] = None,
    etf_transaction_id: Optional[int] = None,
    tfsa_deposit_id: Optional[int] = None,
    stored_amount: Optional[float] = None,
) -> models.PortfolioCashMovement:
    """Apply a signed cash delta and record the movement."""
    new_balance = apply_cash_balance(portfolio, delta)
    amount = stored_amount if stored_amount is not None else abs(money(delta))
    movement = models.PortfolioCashMovement(
        user_id=user_id,
        portfolio_id=portfolio.id,
        movement_type=movement_type,
        amount=money(amount) if movement_type != MOVEMENT_ADJUST else money(delta),
        cash_balance_after=new_balance,
        movement_date=movement_date or get_sast_now(),
        created_at=get_sast_now(),
        etf_transaction_id=etf_transaction_id,
        tfsa_deposit_id=tfsa_deposit_id,
    )
    db.add(movement)
    return movement


def fund_cash(
    db: Session,
    portfolio: models.InvestmentPortfolio,
    *,
    user_id: int,
    amount: float,
    movement_date: Optional[datetime] = None,
) -> models.PortfolioCashMovement:
    amount = money(amount)
    if amount <= 0:
        raise PortfolioCashError("Fund amount must be positive")
    return apply_cash_delta(
        db,
        portfolio,
        user_id=user_id,
        movement_type=MOVEMENT_FUND,
        delta=amount,
        movement_date=movement_date,
        stored_amount=amount,
    )


def withdraw_cash(
    db: Session,
    portfolio: models.InvestmentPortfolio,
    *,
    user_id: int,
    amount: float,
    movement_date: Optional[datetime] = None,
) -> models.PortfolioCashMovement:
    amount = money(amount)
    if amount <= 0:
        raise PortfolioCashError("Withdraw amount must be positive")
    if amount - cash_balance_of(portfolio) > CASH_EPSILON:
        raise PortfolioCashError("Cannot withdraw more cash than the account has")
    return apply_cash_delta(
        db,
        portfolio,
        user_id=user_id,
        movement_type=MOVEMENT_WITHDRAW,
        delta=-amount,
        movement_date=movement_date,
        stored_amount=amount,
    )


def adjust_cash(
    db: Session,
    portfolio: models.InvestmentPortfolio,
    *,
    user_id: int,
    new_balance: float,
    movement_date: Optional[datetime] = None,
) -> models.PortfolioCashMovement:
    target = money(new_balance)
    if target < 0:
        raise PortfolioCashError("Adjusted cash balance cannot be negative")
    delta = money(target - cash_balance_of(portfolio))
    if abs(delta) < CASH_EPSILON:
        raise PortfolioCashError("Cash balance is already at that amount")
    return apply_cash_delta(
        db,
        portfolio,
        user_id=user_id,
        movement_type=MOVEMENT_ADJUST,
        delta=delta,
        movement_date=movement_date,
        stored_amount=delta,
    )


def credit_tfsa_contribution(
    db: Session,
    portfolio: models.InvestmentPortfolio,
    *,
    user_id: int,
    amount: float,
    deposit_id: Optional[int],
    movement_date: Optional[datetime] = None,
) -> models.PortfolioCashMovement:
    amount = money(amount)
    if amount <= 0:
        raise PortfolioCashError("Contribution amount must be positive")
    return apply_cash_delta(
        db,
        portfolio,
        user_id=user_id,
        movement_type=MOVEMENT_CONTRIBUTION,
        delta=amount,
        movement_date=movement_date,
        tfsa_deposit_id=deposit_id,
        stored_amount=amount,
    )


def contribution_movement_for_deposit(
    db: Session, deposit_id: int
) -> Optional[models.PortfolioCashMovement]:
    return (
        db.query(models.PortfolioCashMovement)
        .filter(
            models.PortfolioCashMovement.tfsa_deposit_id == deposit_id,
            models.PortfolioCashMovement.movement_type == MOVEMENT_CONTRIBUTION,
        )
        .first()
    )


def reverse_contribution_for_deposit(
    db: Session,
    portfolio: models.InvestmentPortfolio,
    deposit: models.TFSADeposit,
) -> None:
    movement = contribution_movement_for_deposit(db, deposit.id)
    if not movement:
        return
    apply_cash_balance(portfolio, -money(movement.amount))
    db.delete(movement)


def adjust_contribution_amount(
    db: Session,
    portfolio: models.InvestmentPortfolio,
    deposit: models.TFSADeposit,
    new_amount: float,
) -> None:
    movement = contribution_movement_for_deposit(db, deposit.id)
    if not movement:
        return
    delta = money(new_amount) - money(movement.amount)
    if abs(delta) < CASH_EPSILON:
        return
    new_balance = apply_cash_balance(portfolio, delta)
    movement.amount = money(new_amount)
    movement.cash_balance_after = new_balance


def validate_trade_fees(fees: Optional[float], gross: float, *, is_sell: bool) -> float:
    fee_amount = money(fees or 0.0)
    if fee_amount < 0:
        raise PortfolioCashError("Fees cannot be negative")
    if is_sell and fee_amount - money(gross) > CASH_EPSILON:
        raise PortfolioCashError("Sell fees cannot exceed sale proceeds")
    return fee_amount


def normalize_proceeds_destination(raw: Optional[str]) -> str:
    destination = (raw or PROCEEDS_CASH).strip().lower()
    if destination not in (PROCEEDS_CASH, PROCEEDS_WITHDRAW):
        raise PortfolioCashError("Sell destination must be 'cash' or 'withdraw'")
    return destination


def apply_buy_cash(
    db: Session,
    portfolio: models.InvestmentPortfolio,
    transaction: models.ETFTransaction,
) -> None:
    fees = validate_trade_fees(transaction.fees, transaction.total_value or 0.0, is_sell=False)
    transaction.fees = fees
    buy_cost = money((transaction.total_value or 0.0) + fees)
    if buy_cost - cash_balance_of(portfolio) > CASH_EPSILON:
        raise PortfolioCashError(
            "Not enough cash in this account. Fund, contribute, or adjust cash first."
        )
    apply_cash_delta(
        db,
        portfolio,
        user_id=transaction.user_id,
        movement_type=MOVEMENT_BUY_SPEND,
        delta=-buy_cost,
        movement_date=transaction.transaction_date,
        etf_transaction_id=transaction.id,
        stored_amount=buy_cost,
    )


def apply_sell_cash(
    db: Session,
    portfolio: models.InvestmentPortfolio,
    transaction: models.ETFTransaction,
) -> None:
    fees = validate_trade_fees(transaction.fees, transaction.total_value or 0.0, is_sell=True)
    destination = normalize_proceeds_destination(transaction.proceeds_destination)
    transaction.fees = fees
    transaction.proceeds_destination = destination
    if destination != PROCEEDS_CASH:
        return
    net_proceeds = money((transaction.total_value or 0.0) - fees)
    apply_cash_delta(
        db,
        portfolio,
        user_id=transaction.user_id,
        movement_type=MOVEMENT_SELL_PROCEEDS,
        delta=net_proceeds,
        movement_date=transaction.transaction_date,
        etf_transaction_id=transaction.id,
        stored_amount=net_proceeds,
    )


def movement_for_transaction(
    db: Session, transaction_id: int
) -> Optional[models.PortfolioCashMovement]:
    return (
        db.query(models.PortfolioCashMovement)
        .filter(
            models.PortfolioCashMovement.etf_transaction_id == transaction_id,
            models.PortfolioCashMovement.movement_type.in_(
                (MOVEMENT_BUY_SPEND, MOVEMENT_SELL_PROCEEDS)
            ),
        )
        .first()
    )


def reverse_trade_cash(
    db: Session,
    portfolio: models.InvestmentPortfolio,
    transaction: models.ETFTransaction,
) -> None:
    movement = movement_for_transaction(db, transaction.id)
    if not movement:
        return
    if movement.movement_type == MOVEMENT_BUY_SPEND:
        delta = money(movement.amount)
    elif movement.movement_type == MOVEMENT_SELL_PROCEEDS:
        delta = -money(movement.amount)
    else:
        return
    apply_cash_balance(portfolio, delta)
    db.delete(movement)


def reverse_holding_trade_cash(
    db: Session,
    portfolio: models.InvestmentPortfolio,
    holding_id: int,
) -> None:
    transactions = (
        db.query(models.ETFTransaction)
        .filter(
            models.ETFTransaction.holding_id == holding_id,
            models.ETFTransaction.portfolio_id == portfolio.id,
        )
        .all()
    )
    movements = []
    net_delta = 0.0
    for transaction in transactions:
        movement = movement_for_transaction(db, transaction.id)
        if not movement:
            continue
        movements.append(movement)
        if movement.movement_type == MOVEMENT_BUY_SPEND:
            net_delta += money(movement.amount)
        elif movement.movement_type == MOVEMENT_SELL_PROCEEDS:
            net_delta -= money(movement.amount)
    if movements:
        apply_cash_balance(portfolio, net_delta)
        for movement in movements:
            db.delete(movement)


def reverse_user_cash_movement(
    db: Session,
    portfolio: models.InvestmentPortfolio,
    movement: models.PortfolioCashMovement,
) -> None:
    if movement.movement_type not in USER_CASH_ACTIONS:
        raise PortfolioCashError("Only fund, withdraw, and cash adjust movements can be deleted here")
    if movement.movement_type == MOVEMENT_FUND:
        delta = -money(movement.amount)
    elif movement.movement_type == MOVEMENT_WITHDRAW:
        delta = money(movement.amount)
    else:
        delta = -money(movement.amount)
    apply_cash_balance(portfolio, delta)
    db.delete(movement)


def holding_buy_cost(
    shares: Optional[float],
    price: Optional[float],
    cost_basis: Optional[float],
) -> float:
    if cost_basis is not None and float(cost_basis) > 0:
        return money(cost_basis)
    if shares and price:
        return money(float(shares) * float(price))
    return 0.0


def ensure_cash_for_buy(portfolio: models.InvestmentPortfolio, buy_cost: float) -> None:
    if money(buy_cost) - cash_balance_of(portfolio) > CASH_EPSILON:
        raise PortfolioCashError(
            "Not enough cash in this account. Fund, contribute, or adjust cash first."
        )


def default_tfsa_portfolio(db: Session, user_id: int) -> Optional[models.InvestmentPortfolio]:
    return (
        db.query(models.InvestmentPortfolio)
        .filter(
            models.InvestmentPortfolio.user_id == user_id,
            models.InvestmentPortfolio.is_default_tfsa.is_(True),
            models.InvestmentPortfolio.is_active.is_(True),
        )
        .first()
    )
