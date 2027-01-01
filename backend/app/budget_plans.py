"""Resolve which saved budget plan a period should show."""

from dataclasses import dataclass
from datetime import date
from typing import Optional, Sequence

from sqlalchemy.orm import Session

from . import models
from .budget_period import get_current_period, get_period_dates_for_end_month
from .utils import sast_today


def period_key(year: int, month: int) -> int:
    return year * 12 + month


def current_end_month(today: date, start_day: int) -> tuple[int, int]:
    _, to_date = get_current_period(today, start_day)
    return to_date.year, to_date.month


def period_is_past(year: int, month: int, start_day: int, today: date) -> bool:
    _, to_date = get_period_dates_for_end_month(year, month, start_day)
    return to_date < today


def start_day_for_user(user) -> int:
    raw = getattr(user, "budget_period_start_day", None)
    if isinstance(raw, int) and not isinstance(raw, bool) and 1 <= raw <= 31:
        return raw
    return 1


@dataclass
class PlanChoice:
    plan_source: str
    source_year: Optional[int]
    source_month: Optional[int]
    editable: bool


def choose_plan(
    saved: Sequence[tuple[int, int]],
    year: int,
    month: int,
    start_day: int,
    today: date,
) -> PlanChoice:
    """Pick the row a period displays.

    saved: end months that have their own budget row.
    """
    saved_set = {(int(y), int(m)) for y, m in saved}
    past = period_is_past(year, month, start_day, today)
    target = period_key(year, month)

    if (year, month) in saved_set:
        return PlanChoice("saved", year, month, not past)

    earlier = sorted(
        ((y, m) for y, m in saved_set if period_key(y, m) < target),
        key=lambda item: period_key(*item),
    )
    if earlier:
        source_year, source_month = earlier[-1]
        return PlanChoice("inherited", source_year, source_month, not past)

    if saved_set:
        source_year, source_month = sorted(saved_set, key=lambda item: period_key(*item))[0]
        return PlanChoice("carried_back", source_year, source_month, False)

    return PlanChoice("empty", None, None, not past)


def plan_lines_ordered(db: Session, budget_id: int) -> list[models.BudgetCategory]:
    """A plan's lines in display order: type, position, then id.

    `id` breaks ties for rows that predate the position column or have none
    yet (`position IS NULL` sorts last).
    """
    return (
        db.query(models.BudgetCategory)
        .filter(models.BudgetCategory.budget_id == budget_id)
        .order_by(
            models.BudgetCategory.type,
            models.BudgetCategory.position.is_(None),
            models.BudgetCategory.position,
            models.BudgetCategory.id,
        )
        .all()
    )


@dataclass
class ResolvedPlan:
    period_end_year: int
    period_end_month: int
    plan_source: str
    source_period_end_year: Optional[int]
    source_period_end_month: Optional[int]
    editable: bool
    start_day: int
    legacy_salary: float
    lines: list


def load_resolved_plan(
    db: Session,
    user,
    year: Optional[int] = None,
    month: Optional[int] = None,
    today: Optional[date] = None,
) -> ResolvedPlan:
    today = today or sast_today()
    start_day = start_day_for_user(user)
    if year is None or month is None:
        year, month = current_end_month(today, start_day)

    rows = (
        db.query(models.Budget)
        .filter(models.Budget.user_id == user.id)
        .all()
    )
    choice = choose_plan(
        [(row.period_end_year, row.period_end_month) for row in rows if row.period_end_year and row.period_end_month],
        year,
        month,
        start_day,
        today,
    )
    source_row = None
    if choice.source_year is not None:
        source_row = next(
            (
                row
                for row in rows
                if row.period_end_year == choice.source_year and row.period_end_month == choice.source_month
            ),
            None,
        )

    lines = []
    if source_row is not None:
        lines = plan_lines_ordered(db, source_row.id)

    legacy_salary = 0.0
    for row in sorted(rows, key=lambda item: item.id or 0):
        if row.salary:
            legacy_salary = float(row.salary)
            break

    show_source = choice.plan_source in ("inherited", "carried_back")
    return ResolvedPlan(
        period_end_year=year,
        period_end_month=month,
        plan_source=choice.plan_source,
        source_period_end_year=choice.source_year if show_source else None,
        source_period_end_month=choice.source_month if show_source else None,
        editable=choice.editable,
        start_day=start_day,
        legacy_salary=legacy_salary,
        lines=lines,
    )
