"""The budget figures as they were calculated before issue #126.

Used only by migrations: to save what the Budget Analysis page and the API
showed for each frozen period, and to check that the new calculation agrees.

Everything is read with plain SQL tables, not the ORM models, because the
models already include columns that later migrations add. Don't change the
calculations here: they record how the old page and API worked.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace

import sqlalchemy as sa

from .budget_period import get_period_dates_for_end_month
from .budget_plans import choose_plan
from .payslip_budget import monthly_budget_income
from .transaction_categories import category_label
from .utils import sast_today

EPSILON = 0.009
EXPENSE_CATEGORIES = [
    "groceries",
    "household_home",
    "dining_takeaways",
    "shopping_clothing",
    "travel_accommodation",
    "entertainment",
    "health_wellness",
    "bills",
    "subscriptions",
    "transport",
    "savings",
    "loan_repayment",
    "donations",
    "irregular",
]
COMPARISON_CATEGORIES = [*EXPENSE_CATEGORIES, "uncategorized"]
FIXED_DEFAULTS = {"bills", "subscriptions", "savings", "loan_repayment"}


def _table(name: str, /, **columns) -> sa.TableClause:
    return sa.table(name, *(sa.column(key, kind) for key, kind in columns.items()))


USERS = _table("users", id=sa.Integer, budget_period_start_day=sa.Integer)
BUDGETS = _table(
    "budgets",
    id=sa.Integer,
    user_id=sa.Integer,
    salary=sa.Float,
    period_end_year=sa.Integer,
    period_end_month=sa.Integer,
    period_start_date=sa.Date,
    period_end_date=sa.Date,
)
LINES = _table(
    "budget_categories",
    id=sa.Integer,
    budget_id=sa.Integer,
    type=sa.String,
    name=sa.String,
    amount=sa.Float,
    transaction_category=sa.String,
    excluded=sa.Boolean,
    allocation_tier=sa.String,
    position=sa.Integer,
)
ACCOUNTS = _table("investec_accounts", id=sa.Integer, user_id=sa.Integer, is_primary=sa.Boolean)
TRANSACTIONS = _table(
    "bank_transactions",
    id=sa.Integer,
    user_id=sa.Integer,
    account_id=sa.Integer,
    transaction_type=sa.String,
    status=sa.String,
    description=sa.String,
    amount=sa.Float,
    transaction_date=sa.DateTime,
    category=sa.String,
    hidden=sa.Boolean,
    funded_by_manual_account_id=sa.Integer,
    funded_by_investec_account_id=sa.Integer,
    funded_amount=sa.Float,
    budget_period_override=sa.String,
)
LINKS = _table(
    "transaction_links",
    id=sa.Integer,
    user_id=sa.Integer,
    debit_transaction_id=sa.Integer,
    credit_transaction_id=sa.Integer,
    amount=sa.Float,
    link_type=sa.String,
)
SPLITS = _table(
    "transaction_splits",
    id=sa.Integer,
    user_id=sa.Integer,
    transaction_id=sa.Integer,
    amount=sa.Float,
    category=sa.String,
    funded_by_manual_account_id=sa.Integer,
    funded_by_investec_account_id=sa.Integer,
)
PAYSLIPS = _table(
    "monthly_payslips", id=sa.Integer, user_id=sa.Integer, year=sa.Integer, month=sa.Integer, net_pay=sa.Float
)
PAYSLIP_EXTRAS = _table(
    "payslip_additional_income", payslip_id=sa.Integer, description=sa.String, amount=sa.Float
)


def _rows(conn, query) -> list[SimpleNamespace]:
    return [SimpleNamespace(**row._mapping) for row in conn.execute(query)]


def user_ids_with_transactions(conn) -> list[int]:
    query = sa.select(TRANSACTIONS.c.user_id).where(TRANSACTIONS.c.user_id.isnot(None)).distinct()
    return sorted(row[0] for row in conn.execute(query))


def earliest_transaction_date(conn, user_id: int) -> date | None:
    value = conn.execute(
        sa.select(sa.func.min(TRANSACTIONS.c.transaction_date, type_=sa.DateTime)).where(
            TRANSACTIONS.c.user_id == user_id
        )
    ).scalar()
    return value.date() if value else None


class LegacyPeriod:
    """One user's stored data for one budget period."""

    def __init__(self, conn, user_id: int, year: int, month: int):
        self.year, self.month = year, month
        raw_day = conn.execute(sa.select(USERS.c.budget_period_start_day).where(USERS.c.id == user_id)).scalar()
        start_day = raw_day if raw_day and 1 <= raw_day <= 31 else 1
        budgets = _rows(conn, sa.select(BUDGETS).where(BUDGETS.c.user_id == user_id).order_by(BUDGETS.c.id))

        own = next((b for b in budgets if (b.period_end_year, b.period_end_month) == (year, month)), None)
        self.custom_dates = bool(own and own.period_start_date and own.period_end_date)
        if self.custom_dates:
            self.from_date, self.to_date = own.period_start_date, own.period_end_date
        else:
            self.from_date, self.to_date = get_period_dates_for_end_month(year, month, start_day)

        self.lines = self._plan_lines(conn, budgets, year, month, start_day)
        # The old comparison API looked up the plan by the period's last date.
        self.api_lines = self._plan_lines(conn, budgets, self.to_date.year, self.to_date.month, start_day)
        self.has_income = self._has_income(conn, user_id, budgets)

        everything = _rows(conn, sa.select(TRANSACTIONS).where(TRANSACTIONS.c.user_id == user_id))
        by_id = {txn.id: txn for txn in everything}
        self.links = _rows(conn, sa.select(LINKS).where(LINKS.c.user_id == user_id).order_by(LINKS.c.id))
        for link in self.links:
            link.debit = by_id.get(link.debit_transaction_id)
            link.credit = by_id.get(link.credit_transaction_id)
        self.splits: dict[int, list] = {}
        for split in _rows(conn, sa.select(SPLITS).where(SPLITS.c.user_id == user_id).order_by(SPLITS.c.id)):
            self.splits.setdefault(split.transaction_id, []).append(split)

        key = f"{year}-{month:02d}"
        start = datetime.combine(self.from_date, datetime.min.time())
        end = datetime.combine(self.to_date + timedelta(days=1), datetime.min.time())

        def belongs(txn) -> bool:
            if txn.hidden or txn.status == "PENDING":
                return False
            if txn.budget_period_override:
                return txn.budget_period_override == key
            return txn.transaction_date is not None and start <= txn.transaction_date < end

        self.transactions = [txn for txn in everything if belongs(txn)]

    @staticmethod
    def _plan_lines(conn, budgets, year, month, start_day) -> list:
        choice = choose_plan(
            [(b.period_end_year, b.period_end_month) for b in budgets], year, month, start_day, sast_today()
        )
        source = next(
            (
                b
                for b in budgets
                if (b.period_end_year, b.period_end_month) == (choice.source_year, choice.source_month)
            ),
            None,
        )
        if source is None:
            return []
        query = (
            sa.select(LINES)
            .where(LINES.c.budget_id == source.id)
            .order_by(LINES.c.type, LINES.c.position.is_(None), LINES.c.position, LINES.c.id)
        )
        return [line for line in _rows(conn, query) if not line.excluded]

    @staticmethod
    def _has_income(conn, user_id, budgets) -> bool:
        payslips = _rows(
            conn,
            sa.select(PAYSLIPS)
            .where(PAYSLIPS.c.user_id == user_id)
            .order_by(PAYSLIPS.c.year.desc(), PAYSLIPS.c.month.desc()),
        )
        if not payslips:
            return any(b.salary for b in budgets)
        for payslip in payslips:
            payslip.additional_income = _rows(
                conn, sa.select(PAYSLIP_EXTRAS).where(PAYSLIP_EXTRAS.c.payslip_id == payslip.id)
            )
        income = monthly_budget_income(payslips)
        return bool(income and income.amount > 0)


def _gross(txn) -> float:
    return abs(float(txn.amount or 0.0))


def _is_funded(row) -> bool:
    return bool(row.funded_by_manual_account_id or row.funded_by_investec_account_id)


def _funded_amount(txn) -> float:
    if not _is_funded(txn):
        return 0.0
    if txn.funded_amount is None:
        return _gross(txn)
    return min(_gross(txn), max(0.0, float(txn.funded_amount)))


def _sum_links(links, attribute: str) -> dict[int, float]:
    totals: dict[int, float] = {}
    for link in links:
        key = getattr(link, attribute)
        totals[key] = totals.get(key, 0.0) + link.amount
    return totals


def _line_amounts(lines) -> dict[str, dict[str, float]]:
    amounts: dict[str, dict[str, float]] = {}
    for line in lines:
        tiers = amounts.setdefault(line.transaction_category or "uncategorized", {"fixed": 0.0, "disposable": 0.0})
        tiers[line.allocation_tier or "disposable"] += float(line.amount or 0.0)
    return amounts


def _shares(amounts, category: str) -> dict[str, float]:
    tiers = amounts.get(category)
    total = tiers["fixed"] + tiers["disposable"] if tiers else 0.0
    if total <= 0:
        fixed = 1.0 if category in FIXED_DEFAULTS else 0.0
        return {"fixed": fixed, "disposable": 1.0 - fixed}
    return {tier: tiers[tier] / total for tier in ("fixed", "disposable")}


def _tier_name(shares) -> str:
    if shares["fixed"] > 0 and shares["disposable"] > 0:
        return "mixed"
    return "fixed" if shares["fixed"] > 0 else "disposable"


def _iso(value) -> str | None:
    return value.isoformat() if value else None


def _period_payload(period: LegacyPeriod) -> dict:
    return {
        "year": period.year,
        "month": period.month,
        "from_date": period.from_date.isoformat(),
        "to_date": period.to_date.isoformat(),
    }


def page_figures(period: LegacyPeriod) -> dict:
    """Port of `buildBudgetAnalysis`, the calculation the page ran in the browser."""
    amounts = _line_amounts(period.lines)
    monthly = {
        key: sum(amounts.get(key, {"fixed": 0.0, "disposable": 0.0}).values()) for key in COMPARISON_CATEGORIES
    }
    linked_on_debit = _sum_links(period.links, "debit_transaction_id")
    linked_on_credit = _sum_links(period.links, "credit_transaction_id")
    debits = {txn.id: txn for txn in period.transactions if txn.transaction_type == "DEBIT"}

    def budgeted_category(category) -> bool:
        return category in EXPENSE_CATEGORIES and monthly[category] > EPSILON

    def counts(txn) -> bool:
        if period.splits.get(txn.id) or not txn.category:
            return True
        if txn.category not in EXPENSE_CATEGORIES:
            return False
        return txn.category not in ("savings", "loan_repayment") or budgeted_category(txn.category)

    net: dict[str, float] = dict.fromkeys(EXPENSE_CATEGORIES, 0.0)
    gross_by_category: dict[str, float] = dict.fromkeys(COMPARISON_CATEGORIES, 0.0)
    total_spent = spent_in_budget = funded_total = 0.0
    for txn in debits.values():
        if not counts(txn):
            continue
        splits = period.splits.get(txn.id)
        if splits:
            for split in splits:
                amount = abs(float(split.amount or 0.0))
                category = split.category or "uncategorized"
                if _is_funded(split):
                    funded_total += amount
                    continue
                gross_by_category[category] = gross_by_category.get(category, 0.0) + amount
                total_spent += amount
                if budgeted_category(category) or category == "uncategorized":
                    net[category] = net.get(category, 0.0) + amount
                    if budgeted_category(category):
                        spent_in_budget += amount
            continue
        gross = _gross(txn)
        funded = _funded_amount(txn)
        funded_total += funded
        category = txn.category or "uncategorized"
        gross_by_category[category] += gross
        total_spent += gross
        if budgeted_category(category):
            value = max(0.0, gross - linked_on_debit.get(txn.id, 0.0) - funded)
            net[category] += value
            spent_in_budget += value

    refunds = reimbursements = savings_funding = 0.0
    credits = []
    for txn in period.transactions:
        if txn.transaction_type != "CREDIT":
            continue
        allocated = linked_on_credit.get(txn.id, 0.0)
        linked = [link for link in period.links if link.credit_transaction_id == txn.id]
        if txn.category not in ("refund", "reimbursements") and not (txn.category == "transfers" and linked):
            continue
        amount = _gross(txn)
        if txn.category == "refund":
            refunds += amount
        elif txn.category == "reimbursements":
            reimbursements += amount
        else:
            savings_funding += allocated
        status = "partial"
        if allocated <= EPSILON:
            status = "unlinked"
        elif allocated + EPSILON >= amount:
            status = "full"
        credits.append(
            {
                "id": txn.id,
                "description": txn.description or "Credit",
                "date": _iso(txn.transaction_date),
                "kind": txn.category,
                "amount": amount,
                "allocated": allocated,
                "still_open": max(0.0, amount - allocated),
                "status": status,
                "expenses": [_page_expense(link, debits, linked_on_debit) for link in linked],
            }
        )
    credits.sort(key=lambda item: (item["date"] or "", item["id"]), reverse=True)

    budgeted = sum(monthly[key] for key in EXPENSE_CATEGORIES)
    available = budgeted + refunds + reimbursements + savings_funding
    tiers = {name: {"budgeted": 0.0, "spent": 0.0} for name in ("fixed", "disposable")}
    for key in EXPENSE_CATEGORIES:
        shares = _shares(amounts, key)
        tier = _tier_name(shares)
        for name in ("fixed", "disposable"):
            if tier == "mixed":
                tiers[name]["budgeted"] += amounts[key][name]
                tiers[name]["spent"] += net[key] * shares[name]
            elif tier == name:
                tiers[name]["budgeted"] += monthly[key]
                tiers[name]["spent"] += net[key]
    tiers["disposable"]["spent"] += net.get("uncategorized", 0.0)
    for values in tiers.values():
        values["remaining"] = values["budgeted"] - values["spent"]

    return {
        "period": {**_period_payload(period), "custom": period.custom_dates},
        "budgeted": budgeted,
        "available": available,
        "total_spent": total_spent,
        "remaining": available - total_spent,
        "spent_in_budget": spent_in_budget,
        "refunds": refunds,
        "reimbursements": reimbursements,
        "savings_funding": savings_funding,
        "goal_save_funded": funded_total,
        "tiers": tiers,
        "rows": [
            {
                "category_key": key,
                "label": category_label(key),
                "tier": _tier_name(_shares(amounts, key)),
                "budgeted": monthly[key],
                "actual": net[key],
                "remaining": monthly[key] - net[key],
            }
            for key in EXPENSE_CATEGORIES
            if monthly[key] > 0
        ],
        "gross_by_category": {key: value for key, value in gross_by_category.items() if value > 0},
        "credits": credits,
    }


def _page_expense(link, debits, linked_on_debit) -> dict:
    debit = debits.get(link.debit_transaction_id)
    total = _gross(link.debit) if link.debit else 0.0
    covered = linked_on_debit.get(link.debit_transaction_id, 0.0) if debit else link.amount
    fully_covered = total > 0 and covered + EPSILON >= total
    still_open = None if debit is None else (0.0 if fully_covered else max(0.0, total - covered))
    return {
        "link_id": link.id,
        "transaction_id": link.debit_transaction_id,
        "description": (link.debit.description if link.debit else None) or "Expense",
        "category": link.debit.category if link.debit else None,
        "link_amount": link.amount,
        "debit_total": total,
        "fully_covered": fully_covered,
        "still_open": still_open,
    }


def _api_actuals(transactions, period: LegacyPeriod, use_funding: bool) -> dict[str, float]:
    totals: dict[str, float] = dict.fromkeys(COMPARISON_CATEGORIES, 0.0)
    linked = _sum_links(period.links, "debit_transaction_id")
    for txn in transactions:
        if txn.transaction_type != "DEBIT":
            continue
        covered = linked.get(txn.id, 0.0)
        splits = period.splits.get(txn.id)
        if splits:
            unfunded = [split for split in splits if not (use_funding and _is_funded(split))]
            unfunded_total = sum(abs(split.amount or 0.0) for split in unfunded)
            offset = min(covered, unfunded_total)
            for split in unfunded:
                if split.category == "transfers":
                    continue  # never spending, but it still used up part of the covers
                amount = abs(split.amount or 0.0)
                category = split.category if split.category in totals else "uncategorized"
                totals[category] += amount - (offset * amount / unfunded_total if unfunded_total else 0.0)
            continue
        category = txn.category or "uncategorized"
        if category in totals:
            funded = _funded_amount(txn) if use_funding else 0.0
            totals[category] += max(0.0, _gross(txn) - covered - funded)
    return totals


def _api_offsets(transactions, period: LegacyPeriod) -> dict[str, float]:
    allocated = _sum_links(period.links, "credit_transaction_id")
    unlinked = {"refund": 0.0, "reimbursements": 0.0}
    for txn in transactions:
        if txn.transaction_type == "CREDIT" and txn.category in unlinked:
            left = _gross(txn) - allocated.get(txn.id, 0.0)
            if left > 1e-9:
                unlinked[txn.category] += left
    refund_total = savings_total = pass_through = 0.0
    for link in period.links:
        if link.link_type == "pass_through":
            pass_through += link.amount
        elif link.credit is not None and link.credit.category == "transfers":
            savings_total += link.amount
        else:
            refund_total += link.amount
    funded = 0.0
    for txn in transactions:
        if txn.transaction_type != "DEBIT":
            continue
        splits = period.splits.get(txn.id)
        if splits:
            funded += sum(abs(split.amount or 0.0) for split in splits if _is_funded(split))
        else:
            funded += _funded_amount(txn)
    return {
        "unlinked_refund_total": unlinked["refund"],
        "unlinked_reimbursement_total": unlinked["reimbursements"],
        "linked_offset_total": refund_total + savings_total,
        "linked_refund_reimbursement_offset_total": refund_total,
        "linked_savings_funding_total": savings_total,
        "linked_pass_through_total": pass_through,
        "goal_save_funded_total": funded,
    }


def _api_tiers(rows, amounts) -> dict:
    tiers = {
        name: {"budgeted": 0.0, "spent": 0.0, "remaining": 0.0, "rows": []} for name in ("fixed", "disposable")
    }
    for row in rows:
        shares = _shares(amounts, row["category_key"])
        mixed = _tier_name(shares) == "mixed"
        for name, bucket in tiers.items():
            if shares[name] <= 0:
                continue
            part = row
            if mixed:
                budgeted = amounts[row["category_key"]][name]
                actual = row["actual"] * shares[name]
                part = {**row, "budgeted": budgeted, "actual": actual, "remaining": budgeted - actual}
            bucket["rows"].append(dict(part))
            bucket["budgeted"] += part["budgeted"]
            bucket["spent"] += part["actual"]
            bucket["remaining"] += part["remaining"]
    return tiers


def api_comparison(
    period: LegacyPeriod, transactions=None, lines=None, use_funding: bool = True
) -> dict:
    """What `GET /api/external/budget/comparison` returned."""
    transactions = period.transactions if transactions is None else transactions
    amounts = _line_amounts(period.api_lines if lines is None else lines)
    budgeted = {key: sum(amounts.get(key, {"x": 0.0}).values()) for key in COMPARISON_CATEGORIES}
    actual = _api_actuals(transactions, period, use_funding)
    offsets = _api_offsets(transactions, period)
    has_budget = period.has_income or any(value > 0 for value in budgeted.values())
    if not has_budget:
        offsets = dict.fromkeys(offsets, 0.0)
        return {
            "period": {**_period_payload(period), "year": period.to_date.year, "month": period.to_date.month},
            "rows": [],
            "totals": {"budgeted": 0.0, "spent": 0.0, "remaining": 0.0},
            "refunds": offsets,
            "tiers": _api_tiers([], amounts),
        }

    rows = [
        {
            "category_key": key,
            "label": category_label(key),
            "budgeted": budgeted[key],
            "actual": actual[key],
            "remaining": budgeted[key] - actual[key],
        }
        for key in COMPARISON_CATEGORIES
        if budgeted[key] != 0 or actual[key] != 0
    ]
    total_budgeted = (
        sum(budgeted[key] for key in EXPENSE_CATEGORIES)
        + offsets["unlinked_refund_total"]
        + offsets["unlinked_reimbursement_total"]
    )
    total_spent = sum(actual.values())
    return {
        "period": {**_period_payload(period), "year": period.to_date.year, "month": period.to_date.month},
        "rows": rows,
        "totals": {"budgeted": total_budgeted, "spent": total_spent, "remaining": total_budgeted - total_spent},
        "refunds": offsets,
        "tiers": _api_tiers(rows, amounts),
    }


def api_safe_to_spend(period: LegacyPeriod) -> dict:
    """What `GET /api/external/budget/safe-to-spend` returned, before pending holds.

    Pending holds change through the day, so they are left out of the saved copy.
    """
    comparison = api_comparison(period, lines=period.lines)
    disposable, fixed = comparison["tiers"]["disposable"], comparison["tiers"]["fixed"]
    return {
        "disposable_budget": disposable["budgeted"],
        "posted_disposable_spend": disposable["spent"],
        "pending_disposable_spend": 0.0,
        "upcoming_committed_unpaid": max(0.0, fixed["budgeted"] - fixed["spent"]),
        "safe_to_spend": disposable["budgeted"] - disposable["spent"],
    }
