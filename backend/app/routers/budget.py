import logging
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import auth, database, models
from ..budget_period import get_current_period, get_period_dates_for_end_month
from ..budget_plans import (
    choose_plan,
    current_end_month,
    load_resolved_plan,
    plan_lines_ordered,
    start_day_for_user,
)
from ..payslip_budget import monthly_budget_income_for_user
from ..transaction_categories import BUDGET_TRANSACTION_CATEGORIES

logger = logging.getLogger(__name__)


class CategoryBase(BaseModel):
    id: int | None = None
    name: str
    amount: float
    transaction_category: str | None = "uncategorized"
    excluded: bool | None = False
    allocation_tier: str | None = "disposable"


class BudgetData(BaseModel):
    salary: float
    needs: list[CategoryBase]
    wants: list[CategoryBase]
    savings: list[CategoryBase]
    budget_period_start_day: int | None = None
    period_end_year: int | None = None
    period_end_month: int | None = None


class BudgetSettingsUpdate(BaseModel):
    budget_period_start_day: int | None = None


router = APIRouter(prefix="/budget", tags=["budget"])


def _clamp_start_day(start_day: int | None) -> int:
    if start_day is None or not 1 <= start_day <= 31:
        return 1
    return start_day


def _line_payload(lines, line_type: str) -> list[dict]:
    return [
        {
            "id": getattr(line, "id", None),
            "position": getattr(line, "position", None),
            "name": line.name,
            "amount": line.amount,
            "transaction_category": line.transaction_category or "uncategorized",
            "excluded": bool(line.excluded),
            "allocation_tier": getattr(line, "allocation_tier", None) or "disposable",
        }
        for line in lines
        if line.type == line_type
    ]


def _budget_payload(plan, income) -> dict:
    if income is not None:
        salary = income.amount
        salary_year = income.year
        salary_month = income.month
        salary_skipped = bool(income.skipped_additional)
    elif plan.legacy_salary:
        salary = plan.legacy_salary
        salary_year = None
        salary_month = None
        salary_skipped = False
    else:
        salary = None
        salary_year = None
        salary_month = None
        salary_skipped = False

    return {
        "salary": salary,
        "salary_payslip_year": salary_year,
        "salary_payslip_month": salary_month,
        "salary_skipped_additional": salary_skipped,
        "needs": _line_payload(plan.lines, "needs"),
        "wants": _line_payload(plan.lines, "wants"),
        "savings": _line_payload(plan.lines, "savings"),
        "budget_period_start_day": plan.start_day,
        "period_end_year": plan.period_end_year,
        "period_end_month": plan.period_end_month,
        "plan_source": plan.plan_source,
        "source_period_end_year": plan.source_period_end_year,
        "source_period_end_month": plan.source_period_end_month,
        "editable": plan.editable,
    }


def _normalize_category(cat: str | None) -> str:
    if not cat or cat not in BUDGET_TRANSACTION_CATEGORIES:
        return "uncategorized"
    return cat


def _normalize_tier(tier: str | None, line_type: str, transaction_category: str | None) -> str:
    if tier in ("fixed", "disposable"):
        return tier
    cat = _normalize_category(transaction_category)
    if line_type == "savings" or cat in ("bills", "subscriptions", "savings", "loan_repayment"):
        return "fixed"
    return "disposable"


def _replace_lines(db: Session, budget_id: int, data: BudgetData) -> None:
    """Replace this plan's lines, keeping existing line ids stable.

    A line whose id is in the payload and belongs to this plan is updated in
    place (including its position), so ids survive every save. A line without
    an id is inserted. A stored line missing from the payload is deleted. An id
    that belongs to another plan is rejected with 400 — never used to update
    that other plan. An id that belongs to this plan but is filed under a
    different section is also rejected with 400: moving a line between Needs,
    Wants and Savings is out of scope (issue #119).
    """
    existing = {
        line.id: line
        for line in db.query(models.BudgetCategory)
        .filter(models.BudgetCategory.budget_id == budget_id)
        .all()
    }
    kept_ids: set[int] = set()
    for line_type, items in (("needs", data.needs), ("wants", data.wants), ("savings", data.savings)):
        for position, item in enumerate(items):
            line = None
            if item.id is not None:
                line = existing.get(item.id)
                if line is None:
                    raise HTTPException(
                        status_code=400,
                        detail="Budget line id does not belong to this period's plan",
                    )
                if item.id in kept_ids:
                    raise HTTPException(status_code=400, detail="Duplicate budget line id in payload")
                if line.type != line_type:
                    raise HTTPException(
                        status_code=400,
                        detail="Budget line id does not belong to this section",
                    )
                kept_ids.add(item.id)
            if line is None:
                line = models.BudgetCategory(budget_id=budget_id, type=line_type)
                db.add(line)
            line.type = line_type
            line.name = item.name
            line.amount = item.amount
            line.transaction_category = _normalize_category(item.transaction_category)
            line.excluded = bool(item.excluded)
            line.allocation_tier = _normalize_tier(item.allocation_tier, line_type, item.transaction_category)
            line.position = position

    for line in list(existing.values()):
        if line.id not in kept_ids:
            db.delete(line)


@router.get("/default_user")
async def get_budget(
    year: int | None = Query(None, ge=2000, le=2100),
    month: int | None = Query(None, ge=1, le=12),
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    if (year is None) != (month is None):
        raise HTTPException(status_code=400, detail="year and month must be provided together")

    income = monthly_budget_income_for_user(db, current_user.id)
    plan = load_resolved_plan(db, current_user, year, month)
    return _budget_payload(plan, income)


@router.post("/default_user")
async def save_budget(
    data: BudgetData,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    if data.budget_period_start_day is not None:
        current_user.budget_period_start_day = _clamp_start_day(data.budget_period_start_day)

    start_day = start_day_for_user(current_user)
    if (data.period_end_year is None) != (data.period_end_month is None):
        raise HTTPException(status_code=400, detail="period_end_year and period_end_month must be provided together")
    if data.period_end_year is None:
        year, month = current_end_month(date.today(), start_day)
    else:
        year, month = data.period_end_year, data.period_end_month
        if not (2000 <= year <= 2100 and 1 <= month <= 12):
            raise HTTPException(status_code=400, detail="period must be a valid end month")

    rows = db.query(models.Budget).filter(models.Budget.user_id == current_user.id).all()
    choice = choose_plan(
        [(row.period_end_year, row.period_end_month) for row in rows if row.period_end_year and row.period_end_month],
        year,
        month,
        start_day,
        date.today(),
    )
    if not choice.editable:
        raise HTTPException(status_code=400, detail="This period is closed and cannot be edited")

    budget = next(
        (row for row in rows if row.period_end_year == year and row.period_end_month == month),
        None,
    )
    created_plan = False
    if budget is None:
        budget = models.Budget(
            user_id=current_user.id,
            salary=0,
            budget_period_start_day=start_day,
            period_end_year=year,
            period_end_month=month,
        )
        db.add(budget)
        db.flush()
        created_plan = True

    if created_plan:
        # The page may send the ids of the plan this period inherited from.
        # Those belong to that earlier plan, so a fresh plan matches lines by
        # content instead: positions from the array order carry the display
        # order across.
        data = data.model_copy(
            update={
                key: [item.model_copy(update={"id": None}) for item in items]
                for key, items in (("needs", data.needs), ("wants", data.wants), ("savings", data.savings))
            }
        )

    _replace_lines(db, budget.id, data)
    db.commit()
    logger.info("Budget saved", extra={"user_id": current_user.id, "period_end_year": year, "period_end_month": month})
    # Return the saved lines (id and position included) so the page can keep
    # the real ids in state. Without this, a save that creates a plan would
    # leave the page holding the inherited plan's ids, and its next save
    # would be rejected with 400.
    lines = plan_lines_ordered(db, budget.id)
    return {
        "status": "success",
        "needs": _line_payload(lines, "needs"),
        "wants": _line_payload(lines, "wants"),
        "savings": _line_payload(lines, "savings"),
    }


@router.patch("/default_user")
async def update_budget_settings(
    data: BudgetSettingsUpdate,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """Update the single budget start day without replacing categories."""
    if data.budget_period_start_day is not None:
        current_user.budget_period_start_day = _clamp_start_day(data.budget_period_start_day)
    db.commit()
    logger.info("Budget settings updated", extra={"user_id": current_user.id})
    return {"status": "success"}


@router.get("/period")
async def get_budget_period(
    year: int = Query(..., ge=2000, le=2100),
    month: int = Query(..., ge=1, le=12),
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """Get from_date and to_date for the budget period that ends in the given month."""
    from ..budget_period import period_has_custom_dates, resolve_period_dates

    from_date, to_date = resolve_period_dates(db, current_user, year, month)
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "custom": period_has_custom_dates(db, current_user, year, month),
    }


@router.get("/period/current")
async def get_current_budget_period(
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """Get from_date and to_date for the budget period containing today."""
    from ..budget_period import get_current_period_for_user

    from_date, to_date, year, month = get_current_period_for_user(db, current_user, date.today())
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "end_year": year,
        "end_month": month,
    }


class PeriodDatesUpdate(BaseModel):
    period_start_date: str
    period_end_date: str


@router.patch("/period/{year}/{month}/dates")
async def update_period_dates(
    year: int,
    month: int,
    data: PeriodDatesUpdate,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    return apply_period_dates(db, current_user, year, month, data.period_start_date, data.period_end_date)


def apply_period_dates(db: Session, user: models.User, year: int, month: int, start_raw: str, end_raw: str) -> dict:
    from datetime import datetime as dt

    try:
        start = dt.strptime(start_raw, "%Y-%m-%d").date()
        end = dt.strptime(end_raw, "%Y-%m-%d").date()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Dates must be YYYY-MM-DD") from exc
    if start > end:
        raise HTTPException(status_code=400, detail="period_start_date must be on or before period_end_date")

    from ..budget_period import adjacent_period, periods_overlap, resolve_period_dates

    prev_year, prev_month = adjacent_period(year, month, -1)
    next_year, next_month = adjacent_period(year, month, 1)
    prev_start, prev_end = resolve_period_dates(db, user, prev_year, prev_month)
    next_start, next_end = resolve_period_dates(db, user, next_year, next_month)
    if periods_overlap(start, end, prev_start, prev_end) or periods_overlap(start, end, next_start, next_end):
        raise HTTPException(status_code=400, detail="Custom period dates overlap an adjacent budget period")

    budget = (
        db.query(models.Budget)
        .filter(
            models.Budget.user_id == user.id,
            models.Budget.period_end_year == year,
            models.Budget.period_end_month == month,
        )
        .first()
    )
    if budget is None:
        budget = models.Budget(
            user_id=user.id,
            period_end_year=year,
            period_end_month=month,
            salary=0,
        )
        db.add(budget)
    budget.period_start_date = start
    budget.period_end_date = end
    db.commit()
    return {"from_date": start.isoformat(), "to_date": end.isoformat(), "year": year, "month": month}


def _ensure_saved_plan(db: Session, user: models.User, year: int, month: int) -> models.Budget:
    budget = (
        db.query(models.Budget)
        .filter(
            models.Budget.user_id == user.id,
            models.Budget.period_end_year == year,
            models.Budget.period_end_month == month,
        )
        .first()
    )
    if budget is not None:
        return budget
    plan = load_resolved_plan(db, user, year, month)
    budget = models.Budget(
        user_id=user.id,
        salary=plan.legacy_salary or 0,
        budget_period_start_day=plan.start_day,
        period_end_year=year,
        period_end_month=month,
    )
    db.add(budget)
    db.flush()
    for line in plan.lines:
        db.add(
            models.BudgetCategory(
                budget_id=budget.id,
                type=line.type,
                name=line.name,
                amount=line.amount,
                transaction_category=line.transaction_category,
                excluded=bool(line.excluded),
                allocation_tier=getattr(line, "allocation_tier", None) or "disposable",
                position=getattr(line, "position", None),
            )
        )
    db.flush()
    return budget


def update_budget_line(db: Session, user: models.User, year: int, month: int, line_id: int, payload: dict) -> dict:
    plan = load_resolved_plan(db, user, year, month)
    source_line = next((line for line in plan.lines if line.id == line_id), None)
    if source_line is None:
        raise HTTPException(status_code=404, detail="Budget line not found")
    budget = _ensure_saved_plan(db, user, year, month)
    line = (
        db.query(models.BudgetCategory)
        .filter(models.BudgetCategory.id == line_id, models.BudgetCategory.budget_id == budget.id)
        .first()
    )
    if line is None:
        line = (
            db.query(models.BudgetCategory)
            .filter(
                models.BudgetCategory.budget_id == budget.id,
                models.BudgetCategory.type == source_line.type,
                models.BudgetCategory.name == source_line.name,
                models.BudgetCategory.transaction_category == source_line.transaction_category,
            )
            .first()
        )
    if line is None:
        raise HTTPException(status_code=404, detail="Budget line not found")
    if "allocation_tier" in payload:
        tier = payload.get("allocation_tier")
        if tier not in ("fixed", "disposable"):
            raise HTTPException(status_code=400, detail="allocation_tier must be fixed or disposable")
        line.allocation_tier = tier
    if "amount" in payload:
        line.amount = float(payload.get("amount") or 0)
    if "excluded" in payload:
        line.excluded = bool(payload.get("excluded"))
    if "transaction_category" in payload:
        line.transaction_category = _normalize_category(payload.get("transaction_category"))
    if "name" in payload and payload.get("name"):
        line.name = payload.get("name")
    db.commit()
    db.refresh(line)
    return {
        "id": line.id,
        "position": line.position,
        "type": line.type,
        "name": line.name,
        "amount": line.amount or 0.0,
        "transaction_category": line.transaction_category or "uncategorized",
        "excluded": bool(line.excluded),
        "allocation_tier": line.allocation_tier or "disposable",
    }


def clear_period_dates(db: Session, user: models.User, year: int, month: int) -> dict:
    from ..budget_period import resolve_period_dates

    budget = (
        db.query(models.Budget)
        .filter(
            models.Budget.user_id == user.id,
            models.Budget.period_end_year == year,
            models.Budget.period_end_month == month,
        )
        .first()
    )
    if budget is not None:
        budget.period_start_date = None
        budget.period_end_date = None
        db.commit()
    from_date, to_date = resolve_period_dates(db, user, year, month)
    return {"from_date": from_date.isoformat(), "to_date": to_date.isoformat(), "year": year, "month": month, "custom": False}


@router.get("/safe-to-spend")
async def get_safe_to_spend(
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    from ..budget_period import (
        apply_period_overrides,
        get_current_period_for_user,
        load_transactions_overridden_into_period,
        period_key_for,
    )
    from ..pending_transactions import list_pending_annotations
    from ..transaction_budget_summary import build_safe_to_spend
    from ..transaction_query import build_transactions_query

    from_date, to_date, year, month = get_current_period_for_user(db, current_user, date.today())
    transactions = build_transactions_query(
        db, current_user.id, from_date=from_date.isoformat(), to_date=to_date.isoformat()
    ).all()
    period_key = period_key_for(year, month)
    transactions = apply_period_overrides(
        transactions,
        period_key,
        load_transactions_overridden_into_period(db, current_user.id, period_key),
    )
    pending_rows = []
    for item in list_pending_annotations(db, current_user.id, include_dismissed=False):
        if item.get("transaction_id"):
            txn = db.query(models.BankTransaction).filter(models.BankTransaction.id == item["transaction_id"]).first()
            if txn:
                pending_rows.append(txn)
    payload = build_safe_to_spend(db, current_user.id, transactions, pending_rows, year, month)
    payload["days_left_in_period"] = max(0, (to_date - date.today()).days)
    payload["period"] = {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "year": year,
        "month": month,
    }
    return payload
