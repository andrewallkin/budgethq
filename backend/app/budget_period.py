"""
Budget period utilities for configurable period start day.

Period "Jan 2026" = period that ends in January = Dec 22, 2025 – Jan 21, 2026 (start_day=22).
"""
from calendar import monthrange
from datetime import date, timedelta

from sqlalchemy import or_


def get_period_dates_for_end_month(year: int, month: int, start_day: int) -> tuple[date, date]:
    """
    Return (from_date, to_date) for the period that ends in the given month.

    E.g., (2026, 1, 22) -> (date(2025, 12, 22), date(2026, 1, 21)) (period "Jan 2026")

    start_day: 1-31, day of month when period starts. 1 = calendar month.
    """
    start_day = max(1, min(31, start_day))

    if start_day == 1:
        # Calendar month
        _, last = monthrange(year, month)
        return (date(year, month, 1), date(year, month, last))

    # to_date = (start_day - 1) of end month, capped at last day of month
    _, last_day_of_month = monthrange(year, month)
    end_day = min(start_day - 1, last_day_of_month)
    to_date = date(year, month, end_day)

    # from_date = start_day of previous month, capped at last day if start_day > days in month
    if month == 1:
        prev_year, prev_month = year - 1, 12
    else:
        prev_year, prev_month = year, month - 1

    _, last_prev = monthrange(prev_year, prev_month)
    from_day = min(start_day, last_prev)
    from_date = date(prev_year, prev_month, from_day)

    return (from_date, to_date)


def resolve_period_dates(db, user, year: int, month: int) -> tuple[date, date]:
    """Honor custom Budget period dates when present, else the user's start day."""
    from .budget_plans import start_day_for_user

    budget = None
    if db is not None and user is not None:
        from . import models

        budget = (
            db.query(models.Budget)
            .filter(
                models.Budget.user_id == user.id,
                models.Budget.period_end_year == year,
                models.Budget.period_end_month == month,
            )
            .first()
        )
    if budget and budget.period_start_date and budget.period_end_date:
        return budget.period_start_date, budget.period_end_date
    start_day = start_day_for_user(user) if user is not None else 1
    return get_period_dates_for_end_month(year, month, start_day)


def get_current_period_for_user(db, user, today: date) -> tuple[date, date, int, int]:
    start_day = 1
    if user is not None:
        from .budget_plans import start_day_for_user

        start_day = start_day_for_user(user)
    from_date, to_date = get_current_period(today, start_day)
    year, month = to_date.year, to_date.month
    candidates = [
        adjacent_period(year, month, -1),
        (year, month),
        adjacent_period(year, month, 1),
    ]
    for cand_year, cand_month in candidates:
        custom_from, custom_to = resolve_period_dates(db, user, cand_year, cand_month)
        if custom_from <= today <= custom_to:
            return custom_from, custom_to, cand_year, cand_month
    custom_from, custom_to = resolve_period_dates(db, user, year, month)
    return custom_from, custom_to, year, month


def period_key_for(year: int, month: int) -> str:
    return f"{year}-{int(month):02d}"


def apply_period_overrides(transactions, period_key: str, extra_overridden=None):
    """Keep in-range rows unless they were moved to another period, then add overrides in."""
    kept = [
        txn
        for txn in transactions
        if not getattr(txn, "budget_period_override", None) or txn.budget_period_override == period_key
    ]
    seen = {txn.id for txn in kept}
    for txn in extra_overridden or []:
        if txn.id not in seen:
            kept.append(txn)
            seen.add(txn.id)
    return kept


def load_transactions_overridden_into_period(db, user_id: int, period_key: str, include_hidden: bool = False):
    from . import models

    query = db.query(models.BankTransaction).filter(
        models.BankTransaction.user_id == user_id,
        models.BankTransaction.budget_period_override == period_key,
        or_(
            models.BankTransaction.status.is_(None),
            models.BankTransaction.status != "PENDING",
        ),
    )
    if not include_hidden:
        query = query.filter(models.BankTransaction.hidden.isnot(True))
    return query.all()


def period_has_custom_dates(db, user, year: int, month: int) -> bool:
    if db is None or user is None:
        return False
    from . import models

    budget = (
        db.query(models.Budget)
        .filter(
            models.Budget.user_id == user.id,
            models.Budget.period_end_year == year,
            models.Budget.period_end_month == month,
        )
        .first()
    )
    return bool(budget and budget.period_start_date and budget.period_end_date)


def adjacent_period(year: int, month: int, delta: int) -> tuple[int, int]:
    month += delta
    while month < 1:
        month += 12
        year -= 1
    while month > 12:
        month -= 12
        year += 1
    return year, month


def periods_overlap(start_a: date, end_a: date, start_b: date, end_b: date) -> bool:
    return start_a <= end_b and start_b <= end_a


def get_current_period(reference_date: date, start_day: int) -> tuple[date, date]:
    """
    Return (from_date, to_date) for the period containing reference_date.
    """
    start_day = max(1, min(31, start_day))

    # Check period ending in ref month, ref month - 1, ref month + 1 (with year wrap)
    candidates = [
        (reference_date.year, reference_date.month),
        (reference_date.year, reference_date.month - 1) if reference_date.month > 1 else (reference_date.year - 1, 12),
        (reference_date.year, reference_date.month + 1) if reference_date.month < 12 else (reference_date.year + 1, 1),
    ]

    for y, m in candidates:
        from_d, to_d = get_period_dates_for_end_month(y, m, start_day)
        if from_d <= reference_date <= to_d:
            return (from_d, to_d)

    # Fallback: calendar month containing reference_date
    _, last = monthrange(reference_date.year, reference_date.month)
    return (date(reference_date.year, reference_date.month, 1), date(reference_date.year, reference_date.month, last))
