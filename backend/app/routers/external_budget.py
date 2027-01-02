"""External (Grok bot) budget, transaction, and taxonomy endpoints.

Auth: Authorization: Bearer bhq_... (read-only keys OK on GETs; writes need
the full-access key). Router pattern mirrors routers/external.py.
"""
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import auth, database, models
from ..budget_figures import period_figures, safe_to_spend
from ..budget_period import get_current_period_for_user
from ..budget_plans import load_resolved_plan
from ..external_transactions import (
    get_transaction,
    list_transactions,
    payload_for_transaction,
    resolve_include_transfers,
    transaction_payload,
)
from ..own_account_moves import set_receiving_account
from ..period_pdf import period_pdf_response
from ..payslip_budget import monthly_budget_income_for_user
from ..rule_application import apply_rules_to_history
from ..transaction_categories import (
    BUDGET_LINKABLE_CATEGORIES,
    CATEGORY_DESCRIPTIONS,
    CATEGORY_EXAMPLES,
    CATEGORY_LABELS,
    VALID_TRANSACTION_CATEGORIES,
)
from ..transaction_links import (
    create_transaction_link,
    delete_transaction_link,
    get_links_for_transaction,
    update_transaction_link,
)
from ..transaction_mutations import (
    clear_duplicate_warning,
    set_period_override,
    set_transaction_category,
    set_transaction_hidden,
    set_waiting_for_cover,
)
from ..utils import sast_today

router = APIRouter(prefix="/external", tags=["external"])

# The batch /transactions/categories route must stay above the
# /transactions/{transaction_id}/... PATCH routes.

_DOCS_CANDIDATES = (
    Path(__file__).resolve().parents[2] / "docs" / "external-budget-transactions-api.md",
    Path(__file__).resolve().parents[3] / "docs" / "external-budget-transactions-api.md",
)


def _category_group(slug: str) -> str:
    from ..transaction_categories import EARNINGS_CATEGORIES, NEUTRAL_CATEGORIES

    if slug in EARNINGS_CATEGORIES or slug in {"reimbursements"}:
        return "income"
    if slug in NEUTRAL_CATEGORIES or slug == "uncategorized":
        return "neutral"
    return "expense"


@router.get("/categories")
async def get_external_categories(
    current_user: models.User = Depends(auth.get_user_from_external_api_key),
):
    """Full classification taxonomy with descriptions — the bot's reference."""
    slugs = list(VALID_TRANSACTION_CATEGORIES) + ["uncategorized"]
    return {
        "categories": [
            {
                "slug": slug,
                "label": CATEGORY_LABELS.get(slug, slug),
                "group": _category_group(slug),
                "description": CATEGORY_DESCRIPTIONS.get(slug, ""),
                "examples": CATEGORY_EXAMPLES.get(slug, ""),
                "budget_linkable": slug in BUDGET_LINKABLE_CATEGORIES,
            }
            for slug in slugs
        ]
    }


@router.get("/budget/summary")
async def get_external_budget_summary(
    current_user: models.User = Depends(auth.get_user_from_external_api_key),
    db: Session = Depends(database.get_db),
):
    income = monthly_budget_income_for_user(db, current_user.id)
    from_date, to_date, year, month = get_current_period_for_user(db, current_user, sast_today())
    plan = load_resolved_plan(db, current_user, year, month)

    def _item(c) -> dict:
        return {
            "id": getattr(c, "id", None),
            "position": getattr(c, "position", None),
            "type": c.type,
            "name": c.name,
            "amount": c.amount or 0.0,
            "transaction_category": c.transaction_category or "uncategorized",
            "excluded": bool(c.excluded),
            "allocation_tier": getattr(c, "allocation_tier", None) or "disposable",
        }

    items = [_item(c) for c in plan.lines]

    # Mirror routers/budget.py: when no payslip-backed income exists, fall back
    # to the stored salary, with payslip fields unset.
    if income is not None:
        income_amount = income.amount
        income_year = income.year
        income_month = income.month
        income_skipped_additional = bool(income.skipped_additional)
    elif plan.legacy_salary:
        income_amount = plan.legacy_salary
        income_year = None
        income_month = None
        income_skipped_additional = False
    else:
        income_amount = None
        income_year = None
        income_month = None
        income_skipped_additional = False

    start_day = plan.start_day or 1

    included = [i for i in items if not i["excluded"]]
    excluded = [i for i in items if i["excluded"]]
    expected_totals = {"needs": 0.0, "wants": 0.0, "savings": 0.0}
    for item in included:
        expected_totals[item["type"]] = expected_totals.get(item["type"], 0.0) + item["amount"]

    return {
        "income": income_amount,
        "income_payslip_year": income_year,
        "income_payslip_month": income_month,
        "income_skipped_additional": income_skipped_additional,
        "budget_period_start_day": start_day,
        "current_period": {"from_date": from_date.isoformat(), "to_date": to_date.isoformat()},
        "expected_totals": expected_totals,
        "included_items": included,
        "excluded_items": excluded,
    }


@router.get("/budget/comparison")
async def get_external_budget_comparison(
    period: Optional[str] = Query(default=None, description="End month YYYY-MM; defaults to current period"),
    current_user: models.User = Depends(auth.get_user_from_external_api_key),
    db: Session = Depends(database.get_db),
):
    """Budget, Extra money in, Spent and Left to spend for one period."""
    if period:
        try:
            year, month = (int(p) for p in period.split("-"))
        except ValueError:
            raise HTTPException(status_code=400, detail="period must be YYYY-MM") from None
        if not (2000 <= year <= 2100 and 1 <= month <= 12):
            raise HTTPException(status_code=400, detail="period must be YYYY-MM")
    else:
        _, _, year, month = get_current_period_for_user(db, current_user, sast_today())

    return period_figures(db, current_user, year, month)


@router.get("/budget/period/{year}/{month}/pdf")
async def get_external_period_pdf(
    year: int,
    month: int,
    current_user: models.User = Depends(auth.get_user_from_external_api_key),
    db: Session = Depends(database.get_db),
):
    """The same PDF the website downloads for one budget period."""
    return period_pdf_response(db, current_user, year, month)


@router.get("/budget-transactions/docs", response_class=PlainTextResponse)
async def get_external_budget_docs():
    """Markdown documentation for the external budget/transactions API."""
    for path in _DOCS_CANDIDATES:
        if path.is_file():
            return PlainTextResponse(
                path.read_text(encoding="utf-8"),
                media_type="text/markdown; charset=utf-8",
            )
    raise HTTPException(status_code=404, detail="External budget API documentation not found")


@router.get("/transactions")
async def get_external_transactions(
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    category: Optional[list[str]] = Query(None),
    transaction_type: Optional[str] = None,
    status: Optional[str] = None,
    search: Optional[str] = None,
    account_id: Optional[int] = None,
    account_ids: Optional[list[int]] = Query(None),
    include_transfers: Optional[bool] = None,
    include_hidden: bool = False,
    hidden_only: bool = False,
    hidden_unreviewed_only: bool = False,
    include_pending: bool = False,
    waiting_for_cover: Optional[bool] = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    current_user: models.User = Depends(auth.get_user_from_external_api_key),
    db: Session = Depends(database.get_db),
):
    # Prefer the repeatable account_ids list when both it and the legacy
    # single account_id are given.
    if account_ids:
        effective_account_ids = account_ids
    elif account_id:
        effective_account_ids = [account_id]
    else:
        effective_account_ids = None
    resolved_include_transfers = resolve_include_transfers(
        db,
        current_user.id,
        include_transfers,
        category=category,
        search=search,
        account_ids=effective_account_ids,
    )
    return list_transactions(
        db, current_user.id, from_date=from_date, to_date=to_date, category=category,
        transaction_type=transaction_type, status=status, search=search,
        account_ids=effective_account_ids, include_transfers=resolved_include_transfers,
        include_hidden=include_hidden, hidden_only=hidden_only, hidden_unreviewed_only=hidden_unreviewed_only,
        include_pending=include_pending, waiting_for_cover=waiting_for_cover, limit=limit, offset=offset,
    )


# `:int` keeps other words, such as the removed "link-candidates", a plain 404.
@router.get("/transactions/{transaction_id:int}")
async def get_external_transaction(
    transaction_id: int,
    current_user: models.User = Depends(auth.get_user_from_external_api_key),
    db: Session = Depends(database.get_db),
):
    return get_transaction(db, current_user.id, transaction_id)


# --- External write routes (classify single + batch, hide, refund links) ----
# Ordering constraint: PATCH /transactions/categories (batch) MUST stay
# registered above the /transactions/{transaction_id}/... PATCH routes below.
# (Task 13 adds POST /transactions/apply-rules — keep writes in this block.
# The /transaction-links routes below are on a distinct path, so they have no
# ordering interaction with the /transactions/{transaction_id} routes.)


async def _serialized_after_mutation(db, user_id, transaction_id) -> dict:
    txn = (
        db.query(models.BankTransaction)
        .filter(
            models.BankTransaction.id == transaction_id,
            models.BankTransaction.user_id == user_id,
        )
        .first()
    )
    links = get_links_for_transaction(db, user_id, transaction_id)
    return payload_for_transaction(db, user_id, txn, links)


@router.patch("/transactions/categories")
async def patch_external_transaction_categories(
    body: dict,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    """Batch classification. Per-item results; max 100 updates per call."""
    updates = (body or {}).get("updates") or []
    if not updates or len(updates) > 100:
        raise HTTPException(status_code=400, detail="updates must contain 1..100 items")
    results = []
    for update in updates:
        if not isinstance(update, dict):
            results.append({"id": None, "status": "error", "detail": "update must be an object"})
            continue
        txn_id = update.get("id")
        category = update.get("category")
        try:
            set_transaction_category(db, current_user.id, txn_id, category)
            txn = (
                db.query(models.BankTransaction)
                .filter(
                    models.BankTransaction.id == txn_id,
                    models.BankTransaction.user_id == current_user.id,
                )
                .first()
            )
            links = get_links_for_transaction(db, current_user.id, txn_id)
            results.append({
                "id": txn_id,
                "status": "ok",
                "transaction": transaction_payload(txn, links),
            })
        except HTTPException as exc:
            db.rollback()
            results.append({"id": txn_id, "status": "error", "detail": str(exc.detail)})
    return {"results": results}


@router.patch("/transactions/{transaction_id}/category")
async def patch_external_transaction_category(
    transaction_id: int,
    body: dict,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    category = (body or {}).get("category")
    set_transaction_category(db, current_user.id, transaction_id, category)
    return await _serialized_after_mutation(db, current_user.id, transaction_id)


@router.patch("/transactions/notes")
async def patch_external_transaction_notes(
    body: dict,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    """Batch note updates. Per-item results; max 100 updates per call."""
    from ..transaction_notes import set_transaction_note

    updates = (body or {}).get("updates") or []
    if not updates or len(updates) > 100:
        raise HTTPException(status_code=400, detail="updates must contain 1..100 items")
    results = []
    for update in updates:
        if not isinstance(update, dict):
            results.append({"id": None, "status": "error", "detail": "update must be an object"})
            continue
        txn_id = update.get("id")
        try:
            set_transaction_note(db, current_user.id, txn_id, update.get("note"))
            results.append({"id": txn_id, "status": "ok", "transaction": await _serialized_after_mutation(db, current_user.id, txn_id)})
        except HTTPException as exc:
            db.rollback()
            results.append({"id": txn_id, "status": "error", "detail": str(exc.detail)})
    return {"results": results}


@router.patch("/transactions/{transaction_id}/note")
async def patch_external_transaction_note(
    transaction_id: int,
    body: dict,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    from ..transaction_notes import set_transaction_note

    note = (body or {}).get("note")
    set_transaction_note(db, current_user.id, transaction_id, note)
    return await _serialized_after_mutation(db, current_user.id, transaction_id)


@router.post("/transactions/hidden/review")
async def review_external_hidden_transactions(
    body: dict,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    from ..transaction_mutations import mark_hidden_reviewed, restore_hidden_transaction
    from ..transaction_query import build_transactions_query

    action = str((body or {}).get("action") or "").strip().lower()
    if action not in {"keep_hidden", "restore"}:
        raise HTTPException(status_code=400, detail="action must be keep_hidden or restore")
    raw_ids = (body or {}).get("transaction_ids")
    if raw_ids is None:
        rows = build_transactions_query(
            db,
            current_user.id,
            include_hidden=True,
            hidden_only=True,
            hidden_unreviewed_only=True,
        ).all()
        ids = [row.id for row in rows]
    else:
        ids = list(raw_ids)
    if action == "keep_hidden":
        mark_hidden_reviewed(db, current_user.id, ids)
        return {"action": action, "count": len(ids)}
    updated = []
    for txn_id in ids:
        updated.append(restore_hidden_transaction(db, current_user.id, txn_id))
    from ..external_transactions import transaction_payload
    from ..transaction_links import get_links_for_transaction

    return {
        "action": action,
        "count": len(updated),
        "transactions": [
            transaction_payload(txn, get_links_for_transaction(db, current_user.id, txn.id))
            for txn in updated
        ],
    }


@router.patch("/transactions/{transaction_id}/hidden")
async def patch_external_transaction_hidden(
    transaction_id: int,
    body: dict,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    hidden = (body or {}).get("hidden")
    if not isinstance(hidden, bool):
        raise HTTPException(status_code=400, detail="hidden must be true or false")
    set_transaction_hidden(db, current_user.id, transaction_id, hidden)
    return await _serialized_after_mutation(db, current_user.id, transaction_id)


@router.delete("/transactions/{transaction_id}/duplicate-warning")
async def delete_external_duplicate_warning(
    transaction_id: int,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    """Mark this row as a genuine transaction, not a second copy."""
    clear_duplicate_warning(db, current_user.id, transaction_id)
    return await _serialized_after_mutation(db, current_user.id, transaction_id)


@router.patch("/transactions/{transaction_id}/waiting-for-cover")
async def patch_external_waiting_for_cover(
    transaction_id: int,
    body: dict,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    """Keep a debit out of Spent until it is covered, or put it back."""
    payload = body or {}
    waiting = payload.get("waiting_for_cover")
    if not isinstance(waiting, bool):
        raise HTTPException(status_code=400, detail="waiting_for_cover must be true or false")
    note_key = "waiting_for_cover_note" if "waiting_for_cover_note" in payload else "note"
    set_waiting_for_cover(
        db, current_user.id, transaction_id, waiting, payload.get(note_key), note_given=note_key in payload
    )
    return await _serialized_after_mutation(db, current_user.id, transaction_id)


@router.patch("/transactions/{transaction_id}/receiving-account")
async def patch_external_receiving_account(
    transaction_id: int,
    body: dict,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    """Set which of the user's accounts a debit went to, for a payment pairing couldn't decide."""
    payload = body or {}
    account_id, automatic = payload.get("account_id"), payload.get("automatic", False)
    if not isinstance(automatic, bool) or ("account_id" not in payload and not automatic):
        raise HTTPException(status_code=400, detail="Send account_id (null for none of your accounts) or automatic: true")
    if account_id is not None and (isinstance(account_id, bool) or not isinstance(account_id, int)):
        raise HTTPException(status_code=400, detail="account_id must be a number or null")
    set_receiving_account(db, current_user, transaction_id, account_id, automatic)
    return await _serialized_after_mutation(db, current_user.id, transaction_id)


# NOTE: POST /transactions/apply-rules sits alongside the literal-path write
# routes above; there is no POST /transactions/{transaction_id} route, so the
# literal path cannot be shadowed (GET/PATCH {id} routes use different methods).
@router.post("/transactions/apply-rules")
async def post_external_apply_rules(
    body: dict,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    """Run active categorization rules over historical transactions.

    Requires rule_id or a date range. dry_run=true reports without writing;
    user_corrected rows are never modified (reported as skipped_user_corrected).
    """
    body = body or {}
    return apply_rules_to_history(
        db,
        current_user.id,
        rule_id=body.get("rule_id"),
        from_date=body.get("from_date"),
        to_date=body.get("to_date"),
        dry_run=bool(body.get("dry_run", False)),
    )


class ExternalLinkCreate(BaseModel):
    debit_transaction_id: Optional[int] = None
    credit_transaction_id: Optional[int] = None
    amount: Optional[float] = None
    link_type: Optional[str] = None  # accepted from old callers and ignored


def _link_payload(link) -> dict:
    return {
        "link_id": link.id,
        "debit_transaction_id": link.debit_transaction_id,
        "credit_transaction_id": link.credit_transaction_id,
        "amount": link.amount,
        "link_type": link.link_type,
    }


@router.post("/transaction-links")
async def post_external_transaction_link(
    body: ExternalLinkCreate,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    if body.debit_transaction_id is None or body.credit_transaction_id is None:
        raise HTTPException(status_code=400, detail="debit_transaction_id and credit_transaction_id are required")
    link = create_transaction_link(
        db,
        current_user.id,
        debit_transaction_id=body.debit_transaction_id,
        credit_transaction_id=body.credit_transaction_id,
        amount=body.amount,
    )
    return _link_payload(link)


@router.patch("/transaction-links/{link_id}")
async def patch_external_transaction_link(
    link_id: int,
    body: ExternalLinkCreate,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    """Change a cover's amount, or move it to another purchase or credit."""
    link = update_transaction_link(
        db,
        current_user.id,
        link_id,
        amount=body.amount,
        debit_transaction_id=body.debit_transaction_id,
        credit_transaction_id=body.credit_transaction_id,
    )
    return _link_payload(link)


@router.delete("/transaction-links/{link_id}", status_code=204)
async def delete_external_transaction_link(
    link_id: int,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    delete_transaction_link(db, current_user.id, link_id)
    return None


@router.get("/pending-transactions")
async def get_external_pending_transactions(
    include_dismissed: bool = False,
    current_user: models.User = Depends(auth.get_user_from_external_api_key),
    db: Session = Depends(database.get_db),
):
    from ..pending_transactions import list_pending_annotations

    from ..pending_transactions import count_dismissed_pending

    rows = list_pending_annotations(db, current_user.id, include_dismissed=include_dismissed)
    return {
        "pending": rows,
        "count": len(rows),
        "dismissed_restore_count": count_dismissed_pending(db, current_user.id),
    }


@router.patch("/pending-transactions/{pending_key}")
async def patch_external_pending_transaction(
    pending_key: str,
    body: dict,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    from ..pending_transactions import update_pending_annotation

    return update_pending_annotation(db, current_user.id, pending_key, body or {})


@router.post("/pending-transactions/{pending_key}/dismiss")
async def dismiss_external_pending_transaction(
    pending_key: str,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    from ..pending_transactions import dismiss_pending

    return dismiss_pending(db, current_user.id, pending_key)


@router.post("/pending-transactions/{pending_key}/restore")
async def restore_external_pending_transaction(
    pending_key: str,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    from ..pending_transactions import restore_pending

    return restore_pending(db, current_user.id, pending_key)


@router.put("/transactions/{transaction_id}/splits")
async def put_external_transaction_splits(
    transaction_id: int,
    body: dict,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    from ..transaction_splits import replace_splits

    splits = (body or {}).get("splits") or []
    return {"splits": replace_splits(db, current_user.id, transaction_id, splits)}


@router.patch("/transactions/{transaction_id}/period")
async def patch_external_transaction_period(
    transaction_id: int,
    body: dict,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    set_period_override(db, current_user, transaction_id, (body or {}).get("budget_period_override"))
    return await _serialized_after_mutation(db, current_user.id, transaction_id)


class ExternalPeriodDatesUpdate(BaseModel):
    period_start_date: str
    period_end_date: str


@router.patch("/budget/period/{year}/{month}/dates")
async def patch_external_period_dates(
    year: int,
    month: int,
    data: ExternalPeriodDatesUpdate,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    from .budget import apply_period_dates

    if not (2000 <= year <= 2100 and 1 <= month <= 12):
        raise HTTPException(status_code=400, detail="period must be a valid end month")
    return apply_period_dates(db, current_user, year, month, data.period_start_date, data.period_end_date)


@router.delete("/budget/period/{year}/{month}/dates")
async def delete_external_period_dates(
    year: int,
    month: int,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    from .budget import clear_period_dates

    if not (2000 <= year <= 2100 and 1 <= month <= 12):
        raise HTTPException(status_code=400, detail="period must be a valid end month")
    return clear_period_dates(db, current_user, year, month)


@router.patch("/budget/period/{year}/{month}/lines/{line_id}")
async def patch_external_budget_line(
    year: int,
    month: int,
    line_id: int,
    body: dict,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    from .budget import update_budget_line

    if not (2000 <= year <= 2100 and 1 <= month <= 12):
        raise HTTPException(status_code=400, detail="period must be a valid end month")
    return update_budget_line(db, current_user, year, month, line_id, body or {})


@router.get("/budget/safe-to-spend")
async def get_external_safe_to_spend(
    current_user: models.User = Depends(auth.get_user_from_external_api_key),
    db: Session = Depends(database.get_db),
):
    return safe_to_spend(db, current_user)


@router.get("/rules")
async def list_external_rules(
    current_user: models.User = Depends(auth.get_user_from_external_api_key),
    db: Session = Depends(database.get_db),
):
    rules = (
        db.query(models.CategorizationRule)
        .filter(models.CategorizationRule.user_id == current_user.id)
        .order_by(models.CategorizationRule.priority.desc())
        .all()
    )
    return {
        "rules": [
            {
                "id": rule.id,
                "pattern": rule.pattern,
                "category": rule.category,
                "priority": rule.priority,
                "is_active": rule.is_active,
                "transaction_type": rule.transaction_type,
                "account_id": rule.account_id,
                "amount_min": rule.amount_min,
                "amount_max": rule.amount_max,
            }
            for rule in rules
        ]
    }


@router.post("/rules")
async def create_external_rule(
    body: dict,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    from ..rule_matching import validate_rule_pattern
    from ..transaction_categories import is_valid_category

    pattern = (body or {}).get("pattern")
    category = (body or {}).get("category")
    validate_rule_pattern(pattern)
    if not is_valid_category(category):
        raise HTTPException(status_code=400, detail="Invalid category")
    rule = models.CategorizationRule(
        user_id=current_user.id,
        pattern=pattern,
        category=category,
        priority=int((body or {}).get("priority") or 0),
        transaction_type=(body or {}).get("transaction_type"),
        created_from_correction=bool((body or {}).get("created_from_correction")),
        account_id=(body or {}).get("account_id"),
        amount_min=(body or {}).get("amount_min"),
        amount_max=(body or {}).get("amount_max"),
    )
    from ..routers.investec import _validate_rule_account, _validate_rule_amounts

    _validate_rule_account(db, current_user.id, rule.account_id)
    _validate_rule_amounts(rule.amount_min, rule.amount_max)
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return {
        "id": rule.id,
        "pattern": rule.pattern,
        "category": rule.category,
        "account_id": rule.account_id,
        "amount_min": rule.amount_min,
        "amount_max": rule.amount_max,
    }


@router.patch("/rules/{rule_id}")
async def patch_external_rule(
    rule_id: int,
    body: dict,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    from ..rule_matching import validate_rule_pattern
    from ..transaction_categories import is_valid_category

    rule = (
        db.query(models.CategorizationRule)
        .filter(models.CategorizationRule.id == rule_id, models.CategorizationRule.user_id == current_user.id)
        .first()
    )
    if not rule:
        raise HTTPException(status_code=404, detail="Rule not found")
    payload = body or {}
    if "pattern" in payload:
        validate_rule_pattern(payload.get("pattern"))
        rule.pattern = payload.get("pattern")
    if "category" in payload:
        if not is_valid_category(payload.get("category")):
            raise HTTPException(status_code=400, detail="Invalid category")
        rule.category = payload.get("category")
    if "priority" in payload:
        rule.priority = int(payload.get("priority") or 0)
    if "is_active" in payload:
        rule.is_active = bool(payload.get("is_active"))
    if "transaction_type" in payload:
        rule.transaction_type = payload.get("transaction_type")
    if "account_id" in payload:
        from ..routers.investec import _validate_rule_account

        _validate_rule_account(db, current_user.id, payload.get("account_id"))
        rule.account_id = payload.get("account_id")
    if "amount_min" in payload or "amount_max" in payload:
        from ..routers.investec import _validate_rule_amounts

        amount_min = payload.get("amount_min") if "amount_min" in payload else rule.amount_min
        amount_max = payload.get("amount_max") if "amount_max" in payload else rule.amount_max
        _validate_rule_amounts(amount_min, amount_max)
        if "amount_min" in payload:
            rule.amount_min = payload.get("amount_min")
        if "amount_max" in payload:
            rule.amount_max = payload.get("amount_max")
    db.commit()
    return {
        "id": rule.id,
        "pattern": rule.pattern,
        "category": rule.category,
        "is_active": rule.is_active,
        "account_id": rule.account_id,
        "amount_min": rule.amount_min,
        "amount_max": rule.amount_max,
    }


@router.delete("/rules/{rule_id}")
async def delete_external_rule(
    rule_id: int,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    rule = (
        db.query(models.CategorizationRule)
        .filter(models.CategorizationRule.id == rule_id, models.CategorizationRule.user_id == current_user.id)
        .first()
    )
    if not rule:
        raise HTTPException(status_code=404, detail="Rule not found")
    db.delete(rule)
    db.commit()
    return {"deleted": True, "id": rule_id}
