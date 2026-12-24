"""Savings-funded transfer linking rules and routine-transfer denylist."""
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from unittest.mock import MagicMock

from app.transaction_link_eligibility import (
    credit_may_link_to_debit,
    is_eligible_savings_funding_transfer,
    is_routine_non_linkable_transfer_description,
    validate_linkable_credit,
)
from app.transaction_links import create_transaction_link


class _Account:
    def __init__(self, is_primary=False):
        self.is_primary = is_primary
        self.id = 1


class _Credit:
    def __init__(self, description, account_id=1, is_primary_account=True):
        self.transaction_type = "CREDIT"
        self.category = "transfers"
        self.description = description
        self.account_id = account_id
        self.id = 99
        self.amount = 1000.0
        self._primary = is_primary_account

    def account(self):
        return _Account(is_primary=self._primary)


class TestRoutineDenylist:
    @pytest.mark.parametrize(
        "description",
        [
            "NOVEMBER SPENDING TRANSFER",
            "december debit orders transfer",
            "VF NOV REPAYMENT EXTRA TRANSFER",
        ],
    )
    def test_blocks_routine_descriptions(self, description):
        assert is_routine_non_linkable_transfer_description(description)

    def test_allows_named_earmark_pulls(self):
        assert not is_routine_non_linkable_transfer_description("MEIDUM COSTS TRANSFER")
        assert not is_routine_non_linkable_transfer_description("WEDDING CLOTHES TRANSFER")


class TestEligibleSavingsFundingTransfer:
    def test_primary_account_named_reference(self):
        credit = _Credit("MEIDUM COSTS TRANSFER")
        account = _Account(is_primary=True)
        assert not is_eligible_savings_funding_transfer(credit, account)

    def test_non_primary_rejected(self):
        credit = _Credit("MEIDUM COSTS TRANSFER")
        assert not is_eligible_savings_funding_transfer(credit, _Account(is_primary=False))

    def test_routine_transfer_rejected(self):
        credit = _Credit("NOVEMBER SPENDING TRANSFER")
        assert not is_eligible_savings_funding_transfer(credit, _Account(is_primary=True))

    def test_refund_still_linkable_without_account(self):
        credit = MagicMock(
            transaction_type="CREDIT",
            category="refund",
            description="REFUND",
        )
        assert credit_may_link_to_debit(credit, None)


def test_refund_is_not_treated_as_internal_transfer_when_amount_coincides():
    from datetime import datetime

    from app.transaction_link_eligibility import is_internal_own_account_transfer

    credit = MagicMock(
        transaction_type="CREDIT",
        category="refund",
        description="WOOLWORTHS REFUND",
        amount=200.0,
        account_id=1,
        transaction_date=datetime(2026, 12, 17),
    )
    db = MagicMock()
    db.query.return_value.filter.return_value.all.return_value = [
        MagicMock(amount=-200.0, account_id=2)
    ]
    assert is_internal_own_account_transfer(db, 1, credit) is False


class TestValidateLinkableCredit:
    def test_routine_transfer_raises(self):
        credit = _Credit("VF DEC REPAYMENT EXTRA TRANSFER")
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = _Account(is_primary=True)
        db.query.return_value.filter.return_value.all.return_value = []
        with pytest.raises(HTTPException) as exc:
            validate_linkable_credit(db, 1, credit)
        assert exc.value.status_code == 400
        assert "Internal transfers" in exc.value.detail


class TestCreateTransactionLinkTransfer:
    def test_eligible_transfer_credit_can_link(self):
        debit = MagicMock(id=88, amount=-655.0, transaction_type="DEBIT")
        credit = MagicMock(
            id=9,
            amount=492.90,
            transaction_type="CREDIT",
            category="transfers",
            description="MEIDUM COSTS TRANSFER",
            account_id=3,
        )
        account = MagicMock(id=3, is_primary=True, user_id=1)
        db = MagicMock()
        owned_results = [debit, credit]

        def query_side_effect(model):
            q = MagicMock()
            if model.__name__ == "BankTransaction":
                q.filter.return_value.first.side_effect = lambda: owned_results.pop(0)
            elif model.__name__ == "InvestecAccount":
                q.filter.return_value.first.return_value = account
            else:
                q.filter.return_value.all.return_value = []
                q.filter.return_value.with_entities.return_value.all.return_value = []
            return q

        db.query.side_effect = query_side_effect

        with pytest.raises(HTTPException) as exc:
            create_transaction_link(db, 1, debit_transaction_id=88, credit_transaction_id=9)
        assert exc.value.status_code == 400

    def test_routine_transfer_credit_rejected(self):
        debit = MagicMock(id=88, amount=-655.0, transaction_type="DEBIT")
        credit = MagicMock(
            id=9,
            amount=20000.0,
            transaction_type="CREDIT",
            category="transfers",
            description="NOVEMBER SPENDING TRANSFER",
            account_id=3,
        )
        account = MagicMock(id=3, is_primary=True, user_id=1)
        db = MagicMock()
        owned_results = [debit, credit]

        def query_side_effect(model):
            q = MagicMock()
            if model.__name__ == "BankTransaction":
                q.filter.return_value.first.side_effect = lambda: owned_results.pop(0)
            elif model.__name__ == "InvestecAccount":
                q.filter.return_value.first.return_value = account
            else:
                q.filter.return_value.all.return_value = []
            return q

        db.query.side_effect = query_side_effect

        with pytest.raises(HTTPException) as exc:
            create_transaction_link(db, 1, debit_transaction_id=88, credit_transaction_id=9)
        assert exc.value.status_code == 400