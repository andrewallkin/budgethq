"""Unit tests for holding share-count adjustments."""
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app import models  # noqa: E402
from app.etf_share_adjustment import (  # noqa: E402
    ShareAdjustmentError,
    apply_share_count_adjustment,
    reverse_share_count_adjustment,
    share_delta,
)
from app.history import update_cost_basis_for_transaction  # noqa: E402


def create_test_session():
    engine = create_engine("sqlite:///:memory:")
    models.Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine)
    return SessionLocal()


def create_holding(db, shares=100.0, cost_basis=10000.0):
    user = models.User(username="adjust-user", hashed_password="hashed")
    db.add(user)
    db.commit()
    db.refresh(user)

    portfolio = models.InvestmentPortfolio(
        user_id=user.id,
        name="TFSA",
        slug="tfsa",
        is_default_tfsa=True,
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
        shares=shares,
        cost_basis=cost_basis,
        current_price=132.93,
    )
    db.add(holding)
    db.commit()
    db.refresh(holding)
    return holding


def test_share_delta_is_positive_when_new_total_is_higher():
    assert share_delta(82.4377, 82.4512) == pytest.approx(0.0135)


def test_share_delta_is_negative_when_new_total_is_lower():
    assert share_delta(114.6275, 114.6200) == pytest.approx(-0.0075)


def test_apply_adjustment_rejects_zero_current_shares():
    db = create_test_session()
    holding = create_holding(db, shares=0.0, cost_basis=0.0)

    with pytest.raises(ShareAdjustmentError, match="Buy"):
        apply_share_count_adjustment(holding, 1.25)


def test_apply_adjustment_rejects_unchanged_share_count():
    db = create_test_session()
    holding = create_holding(db, shares=82.4377)

    with pytest.raises(ShareAdjustmentError, match="different"):
        apply_share_count_adjustment(holding, 82.4377)


def test_apply_adjustment_rejects_negative_new_total():
    db = create_test_session()
    holding = create_holding(db)

    with pytest.raises(ShareAdjustmentError, match="negative"):
        apply_share_count_adjustment(holding, -0.1)


def test_apply_adjustment_sets_holding_shares_to_the_new_total():
    db = create_test_session()
    holding = create_holding(db, shares=82.4377, cost_basis=10000.0)

    result = apply_share_count_adjustment(holding, 82.4512)

    assert holding.shares == pytest.approx(82.4512)
    assert result["delta"] == pytest.approx(0.0135)
    assert result["shares_before"] == pytest.approx(82.4377)


def test_adjust_up_scales_cost_basis_with_share_count():
    db = create_test_session()
    holding = create_holding(db, shares=100.0, cost_basis=10000.0)
    apply_share_count_adjustment(holding, 100.25)

    transaction = models.ETFTransaction(
        user_id=holding.user_id,
        portfolio_id=holding.portfolio_id,
        holding_id=holding.id,
        transaction_type="ADJUST",
        shares=0.25,
        price_per_share=0,
        total_value=25.0,
    )
    db.add(transaction)
    db.commit()
    db.refresh(transaction)

    update_cost_basis_for_transaction(db, holding.id, transaction.id)

    assert holding.cost_basis == pytest.approx(10025.0)


def test_adjust_down_scales_cost_basis_with_share_count():
    db = create_test_session()
    holding = create_holding(db, shares=100.0, cost_basis=10000.0)
    apply_share_count_adjustment(holding, 99.9)

    transaction = models.ETFTransaction(
        user_id=holding.user_id,
        portfolio_id=holding.portfolio_id,
        holding_id=holding.id,
        transaction_type="ADJUST",
        shares=-0.1,
        price_per_share=0,
        total_value=-10.0,
    )
    db.add(transaction)
    db.commit()
    db.refresh(transaction)

    update_cost_basis_for_transaction(db, holding.id, transaction.id)

    assert holding.cost_basis == pytest.approx(9990.0)


def test_adjust_keeps_zero_cost_basis_at_zero():
    db = create_test_session()
    holding = create_holding(db, shares=50.0, cost_basis=0.0)
    apply_share_count_adjustment(holding, 50.5)

    transaction = models.ETFTransaction(
        user_id=holding.user_id,
        portfolio_id=holding.portfolio_id,
        holding_id=holding.id,
        transaction_type="ADJUST",
        shares=0.5,
        price_per_share=0,
        total_value=0.0,
    )
    db.add(transaction)
    db.commit()
    db.refresh(transaction)

    update_cost_basis_for_transaction(db, holding.id, transaction.id)

    assert holding.cost_basis == pytest.approx(0.0)


def test_reverse_adjustment_restores_shares_and_cost_basis():
    db = create_test_session()
    holding = create_holding(db, shares=100.25, cost_basis=10025.0)

    reverse_share_count_adjustment(holding, signed_delta=0.25, cost_basis_delta=25.0)

    assert holding.shares == pytest.approx(100.0)
    assert holding.cost_basis == pytest.approx(10000.0)


def test_reverse_adjustment_from_zero_restores_previous_shares_and_cost_basis():
    db = create_test_session()
    holding = create_holding(db, shares=0.0, cost_basis=0.0)

    reverse_share_count_adjustment(holding, signed_delta=-82.4377, cost_basis_delta=-10000.0)

    assert holding.shares == pytest.approx(82.4377)
    assert holding.cost_basis == pytest.approx(10000.0)


def test_reverse_adjustment_rejects_share_count_that_would_go_negative():
    db = create_test_session()
    holding = create_holding(db, shares=0.1, cost_basis=10.0)

    with pytest.raises(ShareAdjustmentError, match="negative"):
        reverse_share_count_adjustment(holding, signed_delta=0.25, cost_basis_delta=25.0)
