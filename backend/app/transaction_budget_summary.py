"""Budget vs actual spending summary for transaction exports."""

from dataclasses import dataclass
from typing import Iterable, List, Optional

from sqlalchemy.orm import Session

from . import models
from .budget_plans import load_resolved_plan
from .payslip_budget import monthly_budget_income_for_user
from .transaction_categories import EARNINGS_CATEGORIES, category_label
from .transaction_links import load_user_transaction_links

OFFSET_CATEGORIES = {"refund", "reimbursements"}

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
    "donations",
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
    linked_pass_through_total: float
    reimbursements_total: float
    goal_save_funded_total: float = 0.0
    tiers: Optional[dict] = None

    @property
    def refund_credit_total(self) -> float:
        """Backward-compatible alias for unlinked refund envelope boost."""
        return self.unlinked_refund_total

    @property
    def unlinked_offset_total(self) -> float:
        return self.unlinked_refund_total + self.unlinked_reimbursement_total


def _linked_amount_by_credit_id(links: Iterable[models.TransactionLink]) -> dict[int, float]:
    totals: dict[int, float] = {}
    for link in links:
        totals[link.credit_transaction_id] = totals.get(link.credit_transaction_id, 0.0) + link.amount
    return totals


@dataclass
class OffsetTotals:
    unlinked_refund_total: float
    unlinked_reimbursement_total: float
    linked_refund_reimbursement_offset_total: float
    linked_savings_funding_total: float
    linked_pass_through_total: float
    reimbursements_total: float

    @property
    def linked_offset_total(self) -> float:
        return self.linked_refund_reimbursement_offset_total + self.linked_savings_funding_total


def _linked_offset_breakdown(links: Iterable[models.TransactionLink]) -> tuple[float, float, float]:
    refund_reimb = 0.0
    savings_funding = 0.0
    pass_through = 0.0
    for link in links:
        if getattr(link, "link_type", "offset") == "pass_through":
            pass_through += link.amount
            continue
        credit = getattr(link, "credit_transaction", None)
        category = credit.category if credit is not None else None
        if category == "transfers":
            savings_funding += link.amount
        else:
            refund_reimb += link.amount
    return refund_reimb, savings_funding, pass_through


def compute_offset_totals(
    transactions: Iterable,
    links: Iterable[models.TransactionLink],
) -> OffsetTotals:
    """
    Headroom boost applies only to unlinked refund and reimbursement credits.
    Linked savings-funded transfers offset spend but never add budget headroom.
    """
    allocated_by_credit = _linked_amount_by_credit_id(links)
    linked_refund_reimb, linked_savings, linked_pass_through = _linked_offset_breakdown(links)

    unlinked_refund_total = 0.0
    unlinked_reimbursement_total = 0.0
    reimbursements_total = 0.0

    for txn in transactions:
        if txn.transaction_type != "CREDIT" or txn.category not in OFFSET_CATEGORIES:
            continue
        amount = abs(txn.amount)
        if txn.category == "reimbursements":
            reimbursements_total += amount
        unallocated = amount - allocated_by_credit.get(txn.id, 0.0)
        if unallocated <= 1e-9:
            continue
        if txn.category == "refund":
            unlinked_refund_total += unallocated
        elif txn.category == "reimbursements":
            unlinked_reimbursement_total += unallocated

    return OffsetTotals(
        unlinked_refund_total=unlinked_refund_total,
        unlinked_reimbursement_total=unlinked_reimbursement_total,
        linked_refund_reimbursement_offset_total=linked_refund_reimb,
        linked_savings_funding_total=linked_savings,
        linked_pass_through_total=linked_pass_through,
        reimbursements_total=reimbursements_total,
    )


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


def _linked_totals_by_debit(links: Optional[Iterable]) -> dict[int, float]:
    totals: dict[int, float] = {}
    if not links:
        return totals
    for link in links:
        debit_id = getattr(link, "debit_transaction_id", None)
        if debit_id is None:
            continue
        totals[debit_id] = totals.get(debit_id, 0.0) + float(getattr(link, "amount", 0.0) or 0.0)
    return totals


def compute_actual_spending(
    transactions: Iterable,
    links: Optional[Iterable] = None,
    splits_by_txn: Optional[dict] = None,
) -> dict[str, float]:
    """Aggregate debit spending per category, optionally netting linked offsets."""
    totals = _empty_category_totals()
    splits_by_txn = splits_by_txn or {}
    linked_by_debit = _linked_totals_by_debit(links)

    for txn in transactions:
        if getattr(txn, "hidden", False) or getattr(txn, "waiting_for_cover", False):
            continue
        if getattr(txn, "status", None) == "PENDING":
            continue
        splits = splits_by_txn.get(getattr(txn, "id", None), [])
        if splits and txn.transaction_type == "DEBIT":
            for split in splits:
                cat = split.category if split.category in totals else "uncategorized"
                amount = abs(split.amount or 0.0)
                totals[cat] += amount
            continue
        if not txn.category:
            if txn.transaction_type == "DEBIT":
                linked = linked_by_debit.get(getattr(txn, "id", None), 0.0)
                totals["uncategorized"] += max(0.0, abs(txn.amount) - linked)
        elif txn.category in EARNINGS_CATEGORIES:
            if txn.transaction_type == "CREDIT":
                totals["income"] += txn.amount
        elif txn.category in totals:
            if txn.transaction_type == "DEBIT":
                linked = linked_by_debit.get(getattr(txn, "id", None), 0.0)
                totals[txn.category] += max(0.0, abs(txn.amount) - linked)

    if links is not None:
        totals = _apply_split_linked_offsets(totals, transactions, links, splits_by_txn)

    return totals


def _apply_split_linked_offsets(totals, transactions, links, splits_by_txn) -> dict[str, float]:
    """Spread linked offsets across unfunded split amounts."""
    debit_by_id = {
        txn.id: txn
        for txn in transactions
        if txn.transaction_type == "DEBIT" and not getattr(txn, "hidden", False)
    }
    linked_by_debit: dict[int, float] = {}
    for link in links:
        linked_by_debit[link.debit_transaction_id] = linked_by_debit.get(link.debit_transaction_id, 0.0) + link.amount

    adjusted = dict(totals)
    for debit_id, linked in linked_by_debit.items():
        splits = splits_by_txn.get(debit_id) or []
        debit = debit_by_id.get(debit_id)
        if not splits or debit is None or linked <= 0:
            continue
        unfunded = splits
        unfunded_total = sum(abs(split.amount or 0.0) for split in unfunded)
        if unfunded_total <= 0:
            continue
        remaining = min(linked, unfunded_total)
        for split in unfunded:
            share = remaining * (abs(split.amount or 0.0) / unfunded_total)
            cat = split.category if split.category in adjusted else "uncategorized"
            adjusted[cat] = max(0.0, adjusted[cat] - share)
    return adjusted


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
    from .transaction_splits import load_splits_by_transaction

    splits_by_txn = load_splits_by_transaction(db, user_id)
    actual = compute_actual_spending(transaction_list, links, splits_by_txn)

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
        linked_pass_through_total=offsets.linked_pass_through_total,
        reimbursements_total=offsets.reimbursements_total,
        tiers=_build_tiers(db, user_id, rows, year, month),
    )


def build_safe_to_spend(db: Session, user_id: int, transactions, pending_transactions, year=None, month=None) -> dict:
    summary = build_budget_comparison(db, user_id, transactions, year, month)
    disposable = (summary.tiers or {}).get("disposable", {}) if summary else {}
    fixed = (summary.tiers or {}).get("fixed", {}) if summary else {}
    disposable_budget = float(disposable.get("budgeted") or 0.0)
    posted_spend = float(disposable.get("spent") or 0.0)
    shares = _category_tier_shares(db, user_id, year, month)
    pending_spend = 0.0
    for txn in pending_transactions:
        if getattr(txn, "hidden", False) or getattr(txn, "waiting_for_cover", False) or txn.transaction_type != "DEBIT":
            continue
        category = txn.category or "uncategorized"
        disposable_share = shares.get(category, {"disposable": 1.0, "fixed": 0.0})["disposable"]
        if disposable_share <= 0:
            continue
        pending_spend += max(0.0, abs(txn.amount or 0.0)) * disposable_share
    upcoming = max(0.0, float(fixed.get("budgeted") or 0.0) - float(fixed.get("spent") or 0.0))
    safe_to_spend = 0.0 if summary is None else disposable_budget - posted_spend - pending_spend
    return {
        "disposable_budget": disposable_budget,
        "posted_disposable_spend": posted_spend,
        "pending_disposable_spend": pending_spend,
        "upcoming_committed_unpaid": upcoming,
        "safe_to_spend": safe_to_spend,
        "budget_available": summary is not None,
    }


FIXED_DEFAULT_CATEGORIES = {"bills", "subscriptions", "savings", "loan_repayment"}


def _line_tier(item) -> str:
    cat = item.transaction_category or "uncategorized"
    return getattr(item, "allocation_tier", None) or (
        "fixed" if (item.type == "savings" or cat in FIXED_DEFAULT_CATEGORIES) else "disposable"
    )


def _category_line_amounts(db: Session, user_id: int, year: Optional[int], month: Optional[int]) -> dict[str, dict[str, float]]:
    amounts = {cat: {"fixed": 0.0, "disposable": 0.0} for cat in COMPARISON_CATEGORIES}
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if user is None:
        return amounts
    plan = load_resolved_plan(db, user, year, month)
    for item in plan.lines:
        if item.excluded:
            continue
        cat = item.transaction_category or "uncategorized"
        if cat not in amounts:
            amounts[cat] = {"fixed": 0.0, "disposable": 0.0}
        amounts[cat][_line_tier(item)] += float(item.amount or 0.0)
    return amounts


def _category_tier_shares(db: Session, user_id: int, year: Optional[int], month: Optional[int]) -> dict[str, dict[str, float]]:
    shares = {}
    for cat, amounts in _category_line_amounts(db, user_id, year, month).items():
        total = amounts["fixed"] + amounts["disposable"]
        if total <= 0:
            default_fixed = 1.0 if cat in FIXED_DEFAULT_CATEGORIES else 0.0
            shares[cat] = {"fixed": default_fixed, "disposable": 1.0 - default_fixed}
        else:
            shares[cat] = {
                "fixed": amounts["fixed"] / total,
                "disposable": amounts["disposable"] / total,
            }
    return shares


def _category_tiers(db: Session, user_id: int, year: Optional[int], month: Optional[int]) -> dict[str, str]:
    mapping = {cat: ("fixed" if cat in FIXED_DEFAULT_CATEGORIES else "disposable") for cat in COMPARISON_CATEGORIES}
    for cat, share in _category_tier_shares(db, user_id, year, month).items():
        mapping[cat] = "fixed" if share["fixed"] >= share["disposable"] and share["fixed"] > 0 else "disposable"
        if share["fixed"] > 0 and share["disposable"] > 0:
            mapping[cat] = "mixed"
    return mapping


def _build_tiers(db, user_id, rows, year, month) -> dict:
    amounts = _category_line_amounts(db, user_id, year, month)
    shares = _category_tier_shares(db, user_id, year, month)
    tiers = {
        "fixed": {"budgeted": 0.0, "spent": 0.0, "remaining": 0.0, "rows": []},
        "disposable": {"budgeted": 0.0, "spent": 0.0, "remaining": 0.0, "rows": []},
    }
    for row in rows:
        cat_amounts = amounts.get(row.category_key, {"fixed": 0.0, "disposable": 0.0})
        cat_shares = shares.get(row.category_key, {"fixed": 0.0, "disposable": 1.0})
        mixed = cat_amounts["fixed"] > 0 and cat_amounts["disposable"] > 0
        if not mixed:
            tier = "fixed" if cat_shares["fixed"] > 0 else "disposable"
            if cat_amounts["fixed"] == 0 and cat_amounts["disposable"] == 0:
                tier = "fixed" if row.category_key in FIXED_DEFAULT_CATEGORIES else "disposable"
            bucket = tiers[tier]
            payload = {
                "category_key": row.category_key,
                "label": row.label,
                "budgeted": row.budgeted,
                "actual": row.actual,
                "remaining": row.remaining,
            }
            bucket["rows"].append(payload)
            bucket["budgeted"] += row.budgeted
            bucket["spent"] += row.actual
            bucket["remaining"] += row.remaining
            continue
        for tier in ("fixed", "disposable"):
            share = cat_shares[tier]
            budgeted = cat_amounts[tier]
            actual = row.actual * share
            payload = {
                "category_key": row.category_key,
                "label": row.label,
                "budgeted": budgeted,
                "actual": actual,
                "remaining": budgeted - actual,
            }
            bucket = tiers[tier]
            bucket["rows"].append(payload)
            bucket["budgeted"] += budgeted
            bucket["spent"] += actual
            bucket["remaining"] += budgeted - actual
    return tiers
