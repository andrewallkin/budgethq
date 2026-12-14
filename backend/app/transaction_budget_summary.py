"""Budget vs actual spending summary for transaction exports."""

from dataclasses import dataclass
from typing import Iterable, List, Optional

from sqlalchemy.orm import Session

from . import models
from .budget_plans import load_resolved_plan
from .payslip_budget import monthly_budget_income_for_user
from .transaction_categories import EARNINGS_CATEGORIES, category_label
from .transaction_links import (
    apply_linked_offsets_to_spending,
    compute_offset_totals,
    load_user_transaction_links,
)

COMPARISON_CATEGORIES = [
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
    "irregular",
    "uncategorized",
]


@dataclass
class BudgetComparisonRow:
    category_key: str
    label: str
    budgeted: float
    actual: float
    remaining: float


@dataclass
class BudgetComparisonSummary:
    rows: List[BudgetComparisonRow]
    total_budgeted: float
    total_spent: float
    remaining: float
    unlinked_refund_total: float
    unlinked_reimbursement_total: float
    linked_offset_total: float
    linked_refund_reimbursement_offset_total: float
    linked_savings_funding_total: float
    reimbursements_total: float

    @property
    def refund_credit_total(self) -> float:
        """Backward-compatible alias for unlinked refund envelope boost."""
        return self.unlinked_refund_total

    @property
    def unlinked_offset_total(self) -> float:
        return self.unlinked_refund_total + self.unlinked_reimbursement_total


def _empty_category_totals() -> dict[str, float]:
    return {key: 0.0 for key in COMPARISON_CATEGORIES + ["income", "transfers"]}


def get_budgeted_amounts_by_category(
    db: Session,
    user_id: int,
    year: Optional[int] = None,
    month: Optional[int] = None,
) -> dict[str, float]:
    """Sum non-excluded budget line items by transaction_category for one period."""
    totals = _empty_category_totals()
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if user is None:
        return totals

    plan = load_resolved_plan(db, user, year, month)
    income = monthly_budget_income_for_user(db, user_id)
    if income:
        totals["income"] = income.amount
    elif plan.legacy_salary:
        totals["income"] = plan.legacy_salary

    for item in plan.lines:
        if item.excluded:
            continue
        cat = item.transaction_category or "uncategorized"
        if cat in totals:
            totals[cat] += item.amount or 0.0

    return totals


def compute_actual_spending(
    transactions: Iterable,
    links: Optional[Iterable] = None,
) -> dict[str, float]:
    """Aggregate debit spending per category, optionally netting linked offsets."""
    totals = _empty_category_totals()

    for txn in transactions:
        if getattr(txn, "hidden", False):
            continue
        if not txn.category:
            if txn.transaction_type == "DEBIT":
                totals["uncategorized"] += abs(txn.amount)
        elif txn.category in EARNINGS_CATEGORIES:
            if txn.transaction_type == "CREDIT":
                totals["income"] += txn.amount
        elif txn.category in totals:
            if txn.transaction_type == "DEBIT":
                totals[txn.category] += abs(txn.amount)

    if links is not None:
        totals = apply_linked_offsets_to_spending(totals, transactions, links)

    return totals


def build_budget_comparison(
    db: Session,
    user_id: int,
    transactions: Iterable,
    year: Optional[int] = None,
    month: Optional[int] = None,
) -> Optional[BudgetComparisonSummary]:
    """Build budget vs actual rows matching Budget Analysis comparison table."""
    transaction_list = list(transactions)
    links = load_user_transaction_links(db, user_id)

    budgeted = get_budgeted_amounts_by_category(db, user_id, year, month)
    actual = compute_actual_spending(transaction_list, links)

    has_budget = any(budgeted[cat] > 0 for cat in COMPARISON_CATEGORIES) or budgeted["income"] > 0
    if not has_budget:
        return None

    rows = []
    for cat in COMPARISON_CATEGORIES:
        budget_amount = budgeted[cat]
        actual_amount = actual[cat]
        if budget_amount == 0 and actual_amount == 0:
            continue
        rows.append(
            BudgetComparisonRow(
                category_key=cat,
                label=category_label(cat),
                budgeted=budget_amount,
                actual=actual_amount,
                remaining=budget_amount - actual_amount,
            )
        )

    total_budgeted = (
        sum(budgeted[cat] for cat in COMPARISON_CATEGORIES)
        - budgeted["uncategorized"]
    )
    total_spent = sum(actual[cat] for cat in COMPARISON_CATEGORIES)

    offsets = compute_offset_totals(transaction_list, links)

    unlinked_offset_total = offsets.unlinked_refund_total + offsets.unlinked_reimbursement_total
    total_budgeted_display = total_budgeted + unlinked_offset_total

    return BudgetComparisonSummary(
        rows=rows,
        total_budgeted=total_budgeted_display,
        total_spent=total_spent,
        remaining=total_budgeted_display - total_spent,
        unlinked_refund_total=offsets.unlinked_refund_total,
        unlinked_reimbursement_total=offsets.unlinked_reimbursement_total,
        linked_offset_total=offsets.linked_offset_total,
        linked_refund_reimbursement_offset_total=offsets.linked_refund_reimbursement_offset_total,
        linked_savings_funding_total=offsets.linked_savings_funding_total,
        reimbursements_total=offsets.reimbursements_total,
    )
