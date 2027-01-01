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
        types = ["transactional", "savings", "savings", "loan"]
        self.daily, self.emergency, self.savings, self.loan = [
            self.add(
                models.InvestecAccount(
                    user_id=self.user.id,
                    investec_account_id=f"acc-{index}",
                    account_name=name,
                    product_name=name,
                    account_type=types[index - 1],
                    is_primary=index == 1,
                    is_active=True,
                )
            )
            for index, name in enumerate(names, start=1)
        ]

    def clear_types(self):
        """As the accounts are straight after migration 061."""
        for account in (self.daily, self.emergency, self.savings, self.loan):
            account.account_type = None
        self.db.commit()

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


def january(money: MoneyDb) -> dict:
    """Issue #126's worked example: 2027-01 as it stood on 31 Dec 2026."""
    fixed = {"allocation_tier": "fixed"}
    money.plan(
        2027,
        1,
        ("loan_repayment", 4000.0, {**fixed, "name": "VF - TFSA diverted", "type": "savings"}),
        ("loan_repayment", 1000.0, {**fixed, "name": "VF - extra"}),
        ("loan_repayment", 3100.0, {**fixed, "name": "VF - Debit Order"}),
        ("savings", 5200.0, {**fixed, "name": "Sygnia", "type": "savings"}),
        ("bills", 700.0, {**fixed, "name": "VF - Interest"}),
        ("bills", 8677.78, {**fixed, "name": "Rent"}),
        ("donations", 500.0, {**fixed, "name": "SPCA Donation"}),
        ("subscriptions", 1000.0, {**fixed, "name": "Subscriptions"}),
        ("household_home", 2000.0, {"name": "Cleaning"}),
        ("groceries", 6000.0, {"name": "Food"}),
        ("dining_takeaways", 9125.0, {"name": "Fun", "type": "wants"}),
        ("savings", 10700.0, {"name": "GoalSaves", "type": "savings", "excluded": True}),
        period_start_date=date(2026, 12, 20),
        period_end_date=date(2027, 1, 19),
    )
    rows = {
        "ski": money.debit(5700.0, "travel_accommodation", day="2026-12-22", id=1410),
        "ski_credit": money.credit(5700.0, "reimbursements", day="2026-12-22", id=1411),
        "gift": money.credit(20500.0, "other_income", day="2026-12-22", id=1412),
        "gift_2": money.credit(500.0, "other_income", day="2026-12-22", id=1413),
        "sweep_in": money.credit(5000.0, "transfers", day="2026-12-21", id=1404),
        "loan_extra": money.debit(5000.0, "loan_repayment", day="2026-12-21", id=1405),
        "loan_extra_in": money.credit(5000.0, "transfers", day="2026-12-21", account=money.loan, id=1407),
        "loan_gift": money.debit(21000.0, "loan_repayment", day="2026-12-22", id=1415),
        "loan_gift_in": money.credit(21000.0, "transfers", day="2026-12-22", account=money.loan, id=1416),
        "bills": money.debit(2894.53, "bills", day="2026-12-28"),
        "luno": money.debit(200.0, "subscriptions", day="2026-12-23", id=1420),
        "cleaning_in": money.credit(900.0, "transfers", day="2026-12-30", id=1473),
        "cleaning": money.debit(1575.0, "household_home", day="2026-12-30", id=1477),
        "payout": money.credit(675.0, "transfers", day="2026-12-30", id=1482),
        "food": money.debit(3009.39, "groceries", day="2026-12-27"),
        "dining": money.debit(2000.0, "dining_takeaways", day="2026-12-29"),
    }
    money.cover(rows["ski_credit"], rows["ski"], 5700.0)
    money.cover(rows["gift"], rows["loan_gift"], 20500.0, "pass_through")
    money.cover(rows["gift_2"], rows["loan_gift"], 500.0, "pass_through")
    money.cover(rows["payout"], rows["cleaning"], 675.0)
    for name, key, amount in (("cafe", "hold-1", 190.0), ("cafe_2", "hold-2", 100.0)):
        rows[name] = pending(money, key, amount, "dining_takeaways")
    return rows


def pending(money: MoneyDb, key: str, amount: float, category=None, **fields):
    money.add(
        models.PendingTransactionAnnotation(
            user_id=money.user.id,
            account_id=money.daily.id,
            pending_key=key,
            transaction_date=datetime(2026, 12, 31),
            category=category,
            status="pending",
            **fields,
        )
    )
    return money.debit(amount, category, day="2026-12-31", status="PENDING", investec_uuid=f"pending:{key}", **fields)
