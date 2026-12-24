"""Unit tests for Google Sheets portfolio cash accounting."""
import sys
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app import models  # noqa: E402
from app.history import calculate_portfolio_value  # noqa: E402
from app.portfolio_cash import (  # noqa: E402
    PortfolioCashError,
    adjust_cash,
    apply_buy_cash,
    apply_sell_cash,
    cash_balance_of,
    credit_tfsa_contribution,
    fund_cash,
    reverse_trade_cash,
    withdraw_cash,
)


def create_test_session():
    engine = create_engine("sqlite:///:memory:")
    models.Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine)
    return SessionLocal()


def create_portfolio(db, cash=0.0, is_tfsa=True):
    user = models.User(username="cash-user", hashed_password="hashed")
    db.add(user)
    db.commit()
    db.refresh(user)
    portfolio = models.InvestmentPortfolio(
        user_id=user.id,
        name="TFSA" if is_tfsa else "USD",
        slug="tfsa" if is_tfsa else "usd",
        is_default_tfsa=is_tfsa,
        cash_balance=cash,
        currency_code="ZAR" if is_tfsa else "USD",
    )
    db.add(portfolio)
    db.commit()
    db.refresh(portfolio)
    holding = models.ETFHolding(
        user_id=user.id,
        portfolio_id=portfolio.id,
        jse_ticker="JSE:STX500",
        etf_name="Satrix S&P 500",
        region="United States",
        shares=10,
        cost_basis=1000,
        current_price=100,
    )
    db.add(holding)
    db.commit()
    db.refresh(holding)
    return user, portfolio, holding


def test_keep_as_cash_sell_credits_net_proceeds():
    db = create_test_session()
    user, portfolio, holding = create_portfolio(db, cash=0)
    tx = models.ETFTransaction(
        user_id=user.id,
        portfolio_id=portfolio.id,
        holding_id=holding.id,
        transaction_type="SELL",
        shares=2,
        price_per_share=100,
        total_value=200,
        fees=8,
        proceeds_destination="cash",
        transaction_date=datetime.utcnow(),
    )
    db.add(tx)
    db.flush()
    apply_sell_cash(db, portfolio, tx)
    db.commit()
    assert cash_balance_of(portfolio) == pytest.approx(192)


def test_withdraw_sell_does_not_change_cash():
    db = create_test_session()
    user, portfolio, holding = create_portfolio(db, cash=50)
    tx = models.ETFTransaction(
        user_id=user.id,
        portfolio_id=portfolio.id,
        holding_id=holding.id,
        transaction_type="SELL",
        shares=2,
        price_per_share=100,
        total_value=200,
        fees=8,
        proceeds_destination="withdraw",
        transaction_date=datetime.utcnow(),
    )
    db.add(tx)
    db.flush()
    apply_sell_cash(db, portfolio, tx)
    db.commit()
    assert cash_balance_of(portfolio) == pytest.approx(50)


def test_default_sell_destination_is_cash():
    db = create_test_session()
    user, portfolio, holding = create_portfolio(db, cash=0)
    tx = models.ETFTransaction(
        user_id=user.id,
        portfolio_id=portfolio.id,
        holding_id=holding.id,
        transaction_type="SELL",
        shares=1,
        price_per_share=100,
        total_value=100,
        fees=0,
        proceeds_destination=None,
        transaction_date=datetime.utcnow(),
    )
    db.add(tx)
    db.flush()
    apply_sell_cash(db, portfolio, tx)
    assert tx.proceeds_destination == "cash"
    assert cash_balance_of(portfolio) == pytest.approx(100)


def test_buy_spends_cash_including_fees():
    db = create_test_session()
    user, portfolio, holding = create_portfolio(db, cash=250)
    tx = models.ETFTransaction(
        user_id=user.id,
        portfolio_id=portfolio.id,
        holding_id=holding.id,
        transaction_type="BUY",
        shares=2,
        price_per_share=100,
        total_value=200,
        fees=10,
        transaction_date=datetime.utcnow(),
    )
    db.add(tx)
    db.flush()
    apply_buy_cash(db, portfolio, tx)
    assert cash_balance_of(portfolio) == pytest.approx(40)


def test_buy_blocked_when_cash_is_short():
    db = create_test_session()
    user, portfolio, holding = create_portfolio(db, cash=50)
    tx = models.ETFTransaction(
        user_id=user.id,
        portfolio_id=portfolio.id,
        holding_id=holding.id,
        transaction_type="BUY",
        shares=1,
        price_per_share=100,
        total_value=100,
        fees=0,
        transaction_date=datetime.utcnow(),
    )
    db.add(tx)
    db.flush()
    with pytest.raises(PortfolioCashError, match="Not enough cash"):
        apply_buy_cash(db, portfolio, tx)


def test_tfsa_contribution_increases_cash():
    db = create_test_session()
    user, portfolio, _holding = create_portfolio(db, cash=0)
    credit_tfsa_contribution(
        db, portfolio, user_id=user.id, amount=500, deposit_id=None
    )
    assert cash_balance_of(portfolio) == pytest.approx(500)


def test_fund_does_not_require_tfsa_limits():
    db = create_test_session()
    user, portfolio, _holding = create_portfolio(db, cash=10)
    fund_cash(db, portfolio, user_id=user.id, amount=15)
    assert cash_balance_of(portfolio) == pytest.approx(25)


def test_withdraw_and_adjust_enforce_non_negative_cash():
    db = create_test_session()
    user, portfolio, _holding = create_portfolio(db, cash=20)
    with pytest.raises(PortfolioCashError, match="more cash"):
        withdraw_cash(db, portfolio, user_id=user.id, amount=25)
    with pytest.raises(PortfolioCashError, match="negative"):
        adjust_cash(db, portfolio, user_id=user.id, new_balance=-1)
    adjust_cash(db, portfolio, user_id=user.id, new_balance=12.5)
    assert cash_balance_of(portfolio) == pytest.approx(12.5)


def test_portfolio_value_includes_cash():
    db = create_test_session()
    user, portfolio, _holding = create_portfolio(db, cash=75)
    total, _breakdown = calculate_portfolio_value(db, user.id, portfolio_id=portfolio.id)
    assert total == pytest.approx(1075)


def test_legacy_sell_without_cash_movement_does_not_create_cash_on_reverse():
    db = create_test_session()
    user, portfolio, holding = create_portfolio(db, cash=0)
    tx = models.ETFTransaction(
        user_id=user.id,
        portfolio_id=portfolio.id,
        holding_id=holding.id,
        transaction_type="SELL",
        shares=1,
        price_per_share=100,
        total_value=100,
        transaction_date=datetime.utcnow(),
    )
    db.add(tx)
    db.flush()
    reverse_trade_cash(db, portfolio, tx)
    assert cash_balance_of(portfolio) == pytest.approx(0)


def test_delete_keep_as_cash_sell_blocked_when_cash_already_spent():
    db = create_test_session()
    user, portfolio, holding = create_portfolio(db, cash=0)
    sell = models.ETFTransaction(
        user_id=user.id,
        portfolio_id=portfolio.id,
        holding_id=holding.id,
        transaction_type="SELL",
        shares=2,
        price_per_share=100,
        total_value=200,
        fees=0,
        proceeds_destination="cash",
        transaction_date=datetime.utcnow(),
    )
    db.add(sell)
    db.flush()
    apply_sell_cash(db, portfolio, sell)
    buy = models.ETFTransaction(
        user_id=user.id,
        portfolio_id=portfolio.id,
        holding_id=holding.id,
        transaction_type="BUY",
        shares=2,
        price_per_share=100,
        total_value=200,
        fees=0,
        transaction_date=datetime.utcnow(),
    )
    db.add(buy)
    db.flush()
    apply_buy_cash(db, portfolio, buy)
    with pytest.raises(PortfolioCashError, match="negative"):
        reverse_trade_cash(db, portfolio, sell)
