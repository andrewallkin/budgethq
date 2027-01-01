"""The one calculation behind every budget figure: pages, API, safe to spend and PDF.

    Left to spend = Budget + Extra money in - Spent

`calculate` is pure, so the migrations check the same code that runs live.
Periods before 2027-01 are never calculated here; they come from their saved copy.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from . import models
from .account_types import LOAN, account_type, accounts_without_type
from .budget_period import get_current_period_for_user, period_has_custom_dates, period_key_for, resolve_period_dates
from .budget_plans import load_resolved_plan
from .frozen_periods import FIRST_LIVE_PERIOD, is_before_live
from .transaction_categories import category_label
from .transaction_links import load_user_transaction_links
from .transaction_splits import load_splits_by_transaction
from .utils import sast_today

TIERS = ("fixed", "disposable")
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
ROW_CATEGORIES = [*EXPENSE_CATEGORIES, "uncategorized"]
FIXED_BY_DEFAULT = {"bills", "subscriptions", "savings", "loan_repayment"}
HALF_CENT = 0.005


@dataclass
class Accounts:
    daily: set[int]
    loans: set[int] = field(default_factory=set)


def accounts_from(rows, type_of=account_type) -> Accounts:
    loans = {row.id for row in rows if type_of(row) == LOAN}
    primary = {row.id for row in rows if row.is_primary}
    return Accounts(daily=primary or {row.id for row in rows} - loans, loans=loans - primary)


def spending_parts(txn, splits, accounts: Accounts) -> list[tuple[str, float]]:
    """(category, gross amount) for each part of a debit that counts as spending."""
    if txn.transaction_type != "DEBIT" or txn.account_id in accounts.loans:
        return []
    # From other accounts, only a payment towards a loan is spending.
    if txn.account_id not in accounts.daily and txn.category != "loan_repayment":
        return []
    parts = [(split.category, abs(split.amount or 0.0)) for split in splits or ()] or [
        (txn.category, abs(txn.amount or 0.0))
    ]
    return [
        (category if category in EXPENSE_CATEGORIES else "uncategorized", amount)
        for category, amount in parts
        if category != "transfers"
    ]


def net_spending(txn, splits, covered: float, accounts: Accounts) -> dict[str, float]:
    """Spending per category after covers, which are shared across splits by size."""
    parts = spending_parts(txn, splits, accounts)
    if not parts:
        return {}
    total = sum(abs(split.amount or 0.0) for split in splits) if splits else abs(txn.amount or 0.0)
    left = max(0.0, 1 - covered / total) if total else 0.0
    net: dict[str, float] = {}
    for category, amount in parts:
        net[category] = net.get(category, 0.0) + amount * left
    return net


def tier_shares(lines) -> tuple[dict[str, dict[str, float]], dict[str, dict[str, float]]]:
    """Budget per category and tier, and how each category's spending is shared between tiers."""
    amounts = {category: dict.fromkeys(TIERS, 0.0) for category in ROW_CATEGORIES}
    for line in lines:
        if line.excluded:
            continue
        category = line.transaction_category if line.transaction_category in amounts else "uncategorized"
        tier = line.allocation_tier
        if tier not in TIERS:
            tier = "fixed" if line.type == "savings" or category in FIXED_BY_DEFAULT else "disposable"
        amounts[category][tier] += float(line.amount or 0.0)
    shares = {}
    for category, tiers in amounts.items():
        total = sum(tiers.values())
        if total > 0:
            shares[category] = {tier: tiers[tier] / total for tier in TIERS}
        else:
            fixed = 1.0 if category in FIXED_BY_DEFAULT else 0.0
            shares[category] = {"fixed": fixed, "disposable": 1.0 - fixed}
    return amounts, shares


def calculate(transactions, links, splits, lines, accounts: Accounts, linked=None, live_from: date | None = None) -> dict:
    """Every figure for one live period.

    transactions: posted, visible rows in the period. links: every cover the user has.
    linked: {id: transaction} for covered debits outside the period.
    live_from: covers onto debits before this date don't use up the credit, because
    the saved copy of that older period can't show them.
    """
    by_id = {**(linked or {}), **{txn.id: txn for txn in transactions}}
    covered: dict[int, float] = {}
    by_credit: dict[int, list] = {}
    for link in links:
        covered[link.debit_transaction_id] = covered.get(link.debit_transaction_id, 0.0) + link.amount
        by_credit.setdefault(link.credit_transaction_id, []).append(link)

    amounts, shares = tier_shares(lines)
    actual = dict.fromkeys(ROW_CATEGORIES, 0.0)
    counted: dict[str, list[int]] = {category: [] for category in ROW_CATEGORIES}
    waiting, covers_total = [], 0.0
    for txn in transactions:
        if txn.transaction_type != "DEBIT":
            continue
        covers_total += min(covered.get(txn.id, 0.0), abs(txn.amount or 0.0))
        if getattr(txn, "waiting_for_cover", False):
            waiting.append(waiting_item(txn, covered.get(txn.id, 0.0)))
            continue
        for category, amount in net_spending(txn, splits.get(txn.id), covered.get(txn.id, 0.0), accounts).items():
            actual[category] += amount
            counted[category].append(txn.id)

    credits = []
    for txn in transactions:
        if txn.transaction_type == "CREDIT" and txn.account_id in accounts.daily and txn.category != "salary":
            uses = by_credit.get(txn.id, [])
            if uses or txn.category != "transfers":
                credits.append(_credit_item(txn, uses, by_id, covered, live_from))
    credits.sort(key=lambda item: (item["date"] or "", item["id"]), reverse=True)
    extra = sum(item["extra_money_in"] for item in credits)

    rows = []
    tiers = {tier: {"budgeted": 0.0, "extra_money_in": 0.0, "spent": 0.0, "remaining": 0.0, "rows": []} for tier in TIERS}
    for category in ROW_CATEGORIES:
        budgeted = sum(amounts[category].values())
        if budgeted <= 0 and actual[category] < HALF_CENT:
            continue
        in_tiers = [tier for tier in TIERS if shares[category][tier] > 0]
        rows.append(
            _row(category, budgeted, actual[category])
            | {"tier": in_tiers[0] if len(in_tiers) == 1 else "mixed", "transaction_ids": counted[category]}
        )
        for tier in in_tiers:
            part = _row(category, amounts[category][tier], actual[category] * shares[category][tier])
            tiers[tier]["rows"].append(part)
            tiers[tier]["budgeted"] += part["budgeted"]
            tiers[tier]["spent"] += part["actual"]
    # New money is free to spend, so it belongs with the disposable budget.
    tiers["disposable"]["extra_money_in"] = extra
    for values in tiers.values():
        values["remaining"] = values["budgeted"] + values["extra_money_in"] - values["spent"]

    budget = sum(values["budgeted"] for values in tiers.values())
    spent = sum(actual.values())
    return _rounded(
        {
            "budget": budget,
            "extra_money_in": extra,
            "spent": spent,
            "left_to_spend": budget + extra - spent,
            "waiting_for_cover_total": sum(item["uncovered_amount"] for item in waiting),
            "waiting_for_cover": waiting,
            "covers_total": covers_total,
            "upcoming_committed_unpaid": max(0.0, tiers["fixed"]["budgeted"] - tiers["fixed"]["spent"]),
            "tiers": tiers,
            "rows": rows,
            "credits": credits,
            "spent_by_category": {category: value for category, value in actual.items() if value > HALF_CENT},
            # The names used before issue #126, kept for existing API callers.
            "totals": {"budgeted": budget, "spent": spent, "remaining": budget + extra - spent},
        }
    )


def waiting_item(txn, covered: float) -> dict:
    amount = abs(txn.amount or 0.0)
    return {
        "id": txn.id,
        "description": txn.description or "",
        "date": _iso(txn.transaction_date),
        "category": txn.category,
        "status": txn.status,
        "amount": amount,
        "covered_amount": min(covered, amount),
        "uncovered_amount": max(0.0, amount - covered),
        "note": getattr(txn, "waiting_for_cover_note", None),
    }


def _credit_item(txn, uses, by_id, covered, live_from) -> dict:
    amount = abs(txn.amount or 0.0)
    expenses, used = [], 0.0
    for link in uses:
        debit = by_id.get(link.debit_transaction_id)
        frozen = debit is not None and _is_before(debit, live_from)
        used += 0.0 if frozen else link.amount
        total = abs(debit.amount or 0.0) if debit is not None else link.amount
        expenses.append(
            {
                "link_id": link.id,
                "transaction_id": link.debit_transaction_id,
                "description": (debit.description if debit is not None else None) or "Purchase",
                "category": debit.category if debit is not None else None,
                "link_amount": link.amount,
                "debit_total": total,
                "uncovered_amount": max(0.0, total - covered.get(link.debit_transaction_id, 0.0)),
                "frozen": frozen,
            }
        )
    return {
        "id": txn.id,
        "description": txn.description or "",
        "date": _iso(txn.transaction_date),
        "category": txn.category,
        "amount": amount,
        "covered_amount": min(used, amount),
        "extra_money_in": max(0.0, amount - used),
        "expenses": expenses,
    }


def _is_before(txn, live_from: date | None) -> bool:
    if live_from is None:
        return False
    if txn.budget_period_override:
        return txn.budget_period_override < period_key_for(*FIRST_LIVE_PERIOD)
    return txn.transaction_date is not None and txn.transaction_date.date() < live_from


def _row(category: str, budgeted: float, actual: float) -> dict:
    return {
        "category_key": category,
        "label": category_label(category),
        "budgeted": budgeted,
        "actual": actual,
        "remaining": budgeted - actual,
    }


def _iso(value) -> str | None:
    return value.isoformat() if value else None


def _rounded(value):
    """Round once, at the end, so float noise never reaches a page."""
    if isinstance(value, float):
        return round(value, 2) + 0.0
    if isinstance(value, dict):
        return {key: _rounded(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_rounded(item) for item in value]
    return value


# --- Loading from the database -------------------------------------------------


def load_accounts(db: Session, user_id: int) -> Accounts:
    return accounts_from(db.query(models.InvestecAccount).filter(models.InvestecAccount.user_id == user_id).all())


def load_period_transactions(db: Session, user_id: int, year: int, month: int, from_date: date, to_date: date) -> list:
    """Posted, visible rows that belong to the period, including rows moved into it."""
    txn = models.BankTransaction
    start = datetime.combine(from_date, datetime.min.time())
    end = datetime.combine(to_date + timedelta(days=1), datetime.min.time())
    return (
        db.query(txn)
        .filter(
            txn.user_id == user_id,
            txn.hidden.isnot(True),
            or_(txn.status.is_(None), txn.status != "PENDING"),
            or_(
                txn.budget_period_override == period_key_for(year, month),
                and_(
                    or_(txn.budget_period_override.is_(None), txn.budget_period_override == ""),
                    txn.transaction_date >= start,
                    txn.transaction_date < end,
                ),
            ),
        )
        .order_by(txn.transaction_date, txn.id)
        .all()
    )


def saved_period(db: Session, user_id: int, year: int, month: int) -> models.FrozenBudgetPeriod | None:
    saved = models.FrozenBudgetPeriod
    return (
        db.query(saved)
        .filter(
            saved.user_id == user_id,
            saved.period_end_year == year,
            saved.period_end_month == month,
            saved.is_baseline.is_(False),
        )
        .first()
    )


def period_figures(db: Session, user, year: int, month: int, today: date | None = None) -> dict:
    """What every page, the API and the PDF show for a period."""
    if is_before_live(year, month) and (saved := saved_period(db, user.id, year, month)) is not None:
        return _saved_figures(saved)
    today = today or sast_today()
    from_date, to_date = resolve_period_dates(db, user, year, month)
    links = load_user_transaction_links(db, user.id)
    figures = calculate(
        load_period_transactions(db, user.id, year, month, from_date, to_date),
        links,
        load_splits_by_transaction(db, user.id),
        load_resolved_plan(db, user, year, month).lines,
        load_accounts(db, user.id),
        linked={link.debit_transaction_id: link.debit_transaction for link in links},
        live_from=resolve_period_dates(db, user, *FIRST_LIVE_PERIOD)[0],
    )
    current = get_current_period_for_user(db, user, today)
    return {
        "period": {
            "year": year,
            "month": month,
            "from_date": from_date.isoformat(),
            "to_date": to_date.isoformat(),
            "custom": period_has_custom_dates(db, user, year, month),
        },
        "frozen": False,
        "is_current": current[2:] == (year, month),
        "accounts_without_type": accounts_without_type(db, user.id),
        **figures,
    }


def _saved_figures(saved: models.FrozenBudgetPeriod) -> dict:
    """The old page's figures under today's names. Nothing is recalculated.

    The old page counted Spent before refunds and its categories after them, so the
    categories don't add up to Spent. That is how the page looked, so it stays.
    """
    page = saved.payload
    budget, spent, left = page["budgeted"], page["total_spent"], page["remaining"]
    tiers = {}
    for tier in TIERS:
        rows = []
        for row in page["rows"]:
            # A mixed category's saved row isn't divided, so list it once, under fixed.
            if row["tier"] == tier or (row["tier"] == "mixed" and tier == "fixed"):
                rows.append({key: row[key] for key in ("category_key", "label", "budgeted", "actual", "remaining")})
        tiers[tier] = {**page["tiers"][tier], "extra_money_in": 0.0, "rows": rows}
    return _rounded(
        {
            "period": page["period"],
            "frozen": True,
            "is_current": False,
            "accounts_without_type": [],
            "budget": budget,
            "extra_money_in": page["available"] - budget,
            "spent": spent,
            "left_to_spend": left,
            "waiting_for_cover_total": 0.0,
            "waiting_for_cover": [],
            "covers_total": sum(item["allocated"] for item in page["credits"]),
            "upcoming_committed_unpaid": 0.0,
            "tiers": tiers,
            "rows": [{**row, "transaction_ids": []} for row in page["rows"]],
            "credits": [
                {
                    "id": item["id"],
                    "description": item["description"],
                    "date": item["date"],
                    "category": item["kind"],
                    "amount": item["amount"],
                    "covered_amount": item["allocated"],
                    "extra_money_in": item["allocated"] if item["kind"] == "transfers" else item["amount"],
                    "expenses": [
                        {
                            "link_id": expense["link_id"],
                            "transaction_id": expense["transaction_id"],
                            "description": expense["description"],
                            "category": expense["category"],
                            "link_amount": expense["link_amount"],
                            "debit_total": expense["debit_total"],
                            "uncovered_amount": expense["still_open"] or 0.0,
                            "frozen": True,
                        }
                        for expense in item["expenses"]
                    ],
                }
                for item in page["credits"]
            ],
            "spent_by_category": page["gross_by_category"],
            "totals": {"budgeted": budget, "spent": spent, "remaining": left},
        }
    )


def safe_to_spend(db: Session, user, today: date | None = None) -> dict:
    """The current period's disposable money, less card holds that haven't posted.

    Never looks at the bank balance, so an overdraft can't count as money to spend.
    """
    from .pending_transactions import list_pending_annotations

    today = today or sast_today()
    from_date, to_date, year, month = get_current_period_for_user(db, user, today)
    figures = period_figures(db, user, year, month, today)
    accounts = load_accounts(db, user.id)
    _, shares = tier_shares(load_resolved_plan(db, user, year, month).lines)

    ids = [row["transaction_id"] for row in list_pending_annotations(db, user.id) if row.get("transaction_id")]
    holds = (
        db.query(models.BankTransaction)
        .filter(
            models.BankTransaction.user_id == user.id,
            models.BankTransaction.id.in_(ids),
            models.BankTransaction.status == "PENDING",
            models.BankTransaction.hidden.isnot(True),
            models.BankTransaction.transaction_type == "DEBIT",
        )
        .order_by(models.BankTransaction.transaction_date, models.BankTransaction.id)
        .all()
    )
    pending, waiting = 0.0, list(figures["waiting_for_cover"])
    for hold in holds:
        if hold.waiting_for_cover:
            waiting.append(_rounded(waiting_item(hold, 0.0)))
            continue
        for category, amount in spending_parts(hold, (), accounts):
            pending += amount * shares[category]["disposable"]

    disposable = figures["tiers"]["disposable"]
    available = figures["budget"] > 0
    return _rounded(
        {
            "disposable_budget": disposable["budgeted"],
            "extra_money_in": figures["extra_money_in"],
            "posted_disposable_spend": disposable["spent"],
            "pending_disposable_spend": pending,
            "upcoming_committed_unpaid": figures["upcoming_committed_unpaid"],
            "waiting_for_cover_total": sum(item["uncovered_amount"] for item in waiting),
            "waiting_for_cover": waiting,
            "safe_to_spend": disposable["remaining"] - pending if available else 0.0,
            "budget_available": available,
            "days_left_in_period": max(0, (to_date - today).days),
            "period": {
                "from_date": from_date.isoformat(),
                "to_date": to_date.isoformat(),
                "year": year,
                "month": month,
            },
        }
    )
