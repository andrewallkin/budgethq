"""An in-memory database and small builders for the budget figure tests."""
import sys
from datetime import date, datetime
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app import models  # noqa: E402


class MoneyDb:
    """One user with Daily, Emergency Fund, Normal Savings and Vehicle Finance."""

    def __init__(self, start_day=20):
        self.engine = sa.create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
        models.Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine, expire_on_commit=False)()
        self.user = self.add(models.User(username="tester", budget_period_start_day=start_day))
        names = ["Daily", "Emergency Fund", "Normal Savings", "Vehicle Finance"]
        self.daily, self.emergency, self.savings, self.loan = [
            self.add(
                models.InvestecAccount(
                    user_id=self.user.id,
                    investec_account_id=f"acc-{index}",
                    account_name=name,
                    product_name=name,
                    is_primary=index == 1,
                    is_active=True,
                )
            )
            for index, name in enumerate(names, start=1)
        ]

    def add(self, row):
        self.db.add(row)
        self.db.commit()
        return row

    def plan(self, year, month, *lines, **fields):
        """Each line is (category, amount) or (category, amount, overrides)."""
        budget = self.add(
            models.Budget(user_id=self.user.id, salary=0, period_end_year=year, period_end_month=month, **fields)
        )
        for position, line in enumerate(lines):
            category, amount, extra = (*line, {})[:3]
            values = {"type": "needs", "name": category, "allocation_tier": "disposable", "excluded": False, **extra}
            self.add(
                models.BudgetCategory(
                    budget_id=budget.id, amount=amount, transaction_category=category, position=position, **values
                )
            )
        return budget

    def txn(self, kind, amount, category=None, day="2026-12-28", account=None, **fields):
        fields.setdefault("status", "POSTED")
        fields.setdefault("description", category or "row")
        row = models.BankTransaction(
            user_id=self.user.id,
            account_id=(account or self.daily).id,
            transaction_type=kind,
            amount=amount,
            category=category,
            transaction_date=datetime.fromisoformat(day),
            **{"user_corrected": False, "hidden": False, **fields},
        )
        self.db.add(row)
        self.db.flush()
        row.investec_uuid = row.investec_uuid or f"row-{row.id}"
        self.db.commit()
        return row

    def debit(self, amount, category=None, **fields):
        return self.txn("DEBIT", amount, category, **fields)

    def credit(self, amount, category=None, **fields):
        return self.txn("CREDIT", amount, category, **fields)

    def cover(self, credit, debit, amount, link_type="offset"):
        return self.add(
            models.TransactionLink(
                user_id=self.user.id,
                credit_transaction_id=credit.id,
                debit_transaction_id=debit.id,
                amount=amount,
                link_type=link_type,
            )
        )

    def split(self, debit, *parts, **fields):
        for category, amount in parts:
            self.add(
                models.TransactionSplit(
                    user_id=self.user.id, transaction_id=debit.id, category=category, amount=amount, **fields
                )
            )


def as_date(value: str) -> date:
    return date.fromisoformat(value)
