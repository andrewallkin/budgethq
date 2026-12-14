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
    start_day_for_user,
)
from ..payslip_budget import monthly_budget_income_for_user
from ..transaction_categories import BUDGET_TRANSACTION_CATEGORIES

logger = logging.getLogger(__name__)


class CategoryBase(BaseModel):
    name: str
    amount: float
    transaction_category: str | None = "uncategorized"
    excluded: bool | None = False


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
            "name": line.name,
            "amount": line.amount,
            "transaction_category": line.transaction_category or "uncategorized",
            "excluded": bool(line.excluded),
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


def _replace_lines(db: Session, budget_id: int, data: BudgetData) -> None:
    db.query(models.BudgetCategory).filter(models.BudgetCategory.budget_id == budget_id).delete()
    for line_type, items in (("needs", data.needs), ("wants", data.wants), ("savings", data.savings)):
        for item in items:
            db.add(
                models.BudgetCategory(
                    budget_id=budget_id,
                    type=line_type,
                    name=item.name,
                    amount=item.amount,
                    transaction_category=_normalize_category(item.transaction_category),
                    excluded=bool(item.excluded),
                )
            )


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

    _replace_lines(db, budget.id, data)
    db.commit()
    logger.info("Budget saved", extra={"user_id": current_user.id, "period_end_year": year, "period_end_month": month})
    return {"status": "success"}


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
    del db
    start_day = start_day_for_user(current_user)
    from_date, to_date = get_period_dates_for_end_month(year, month, start_day)
    return {"from_date": from_date.isoformat(), "to_date": to_date.isoformat()}


@router.get("/period/current")
async def get_current_budget_period(
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(database.get_db),
):
    """Get from_date and to_date for the budget period containing today."""
    del db
    start_day = start_day_for_user(current_user)
    from_date, to_date = get_current_period(date.today(), start_day)
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "end_year": to_date.year,
        "end_month": to_date.month,
    }
