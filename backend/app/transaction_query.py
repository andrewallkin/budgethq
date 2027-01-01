"""Shared query helpers for bank transaction listing and export."""

from datetime import datetime, timedelta
from typing import List, Optional

from sqlalchemy import or_
from sqlalchemy.orm import Query, Session

from . import models


def build_transactions_query(
    db: Session,
    user_id: int,
    *,
    account_id: Optional[int] = None,
    account_ids: Optional[List[int]] = None,
    category: Optional[List[str]] = None,
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    search: Optional[str] = None,
    transaction_type: Optional[str] = None,
    include_transfers: bool = True,
    include_hidden: bool = False,
    hidden_only: bool = False,
    include_pending: bool = False,
    status: Optional[str] = None,
    waiting_for_cover: Optional[bool] = None,
) -> Query:
    """Build a filtered BankTransaction query scoped to the user.

    Hidden transactions (e.g. hidden via the external bot/API) are excluded
    unless ``include_hidden`` is True, so listings, Budget Analysis and PDF
    exports all agree on what is visible.
    """
    query = db.query(models.BankTransaction).filter(models.BankTransaction.user_id == user_id)

    if account_ids:
        query = query.filter(models.BankTransaction.account_id.in_(account_ids))
    elif account_id:
        query = query.filter(models.BankTransaction.account_id == account_id)

    if category:
        if "uncategorized" in category:
            cat_values = [c for c in category if c != "uncategorized"]
            if cat_values:
                query = query.filter(
                    or_(
                        models.BankTransaction.category.in_(cat_values),
                        models.BankTransaction.category.is_(None),
                    )
                )
            else:
                query = query.filter(models.BankTransaction.category.is_(None))
        else:
            query = query.filter(models.BankTransaction.category.in_(category))

    if from_date:
        # Parse explicitly rather than relying on SQLAlchemy's implicit string
        # coercion. midnight on from_date is the correct inclusive lower bound.
        from_dt = datetime.strptime(from_date, "%Y-%m-%d")
        query = query.filter(models.BankTransaction.transaction_date >= from_dt)

    if to_date:
        # transaction_date is a DateTime; comparing <= "YYYY-MM-DD" coerces to midnight
        # and would exclude transactions occurring later that day. Use an exclusive
        # next-day bound so the entire to_date day is included.
        to_dt_exclusive = datetime.strptime(to_date, "%Y-%m-%d") + timedelta(days=1)
        query = query.filter(models.BankTransaction.transaction_date < to_dt_exclusive)

    if search:
        query = query.filter(models.BankTransaction.description.ilike(f"%{search}%"))

    if transaction_type:
        query = query.filter(models.BankTransaction.transaction_type == transaction_type)

    if not include_transfers:
        query = query.filter(
            or_(
                models.BankTransaction.category.is_(None),
                models.BankTransaction.category != "transfers",
            )
        )

    if waiting_for_cover is not None:
        query = query.filter(models.BankTransaction.waiting_for_cover.is_(waiting_for_cover))

    if hidden_only:
        query = query.filter(models.BankTransaction.hidden.is_(True))
    elif not include_hidden:
        query = query.filter(models.BankTransaction.hidden.isnot(True))

    if status:
        query = query.filter(models.BankTransaction.status == status)
    elif not include_pending:
        query = query.filter(
            or_(
                models.BankTransaction.status.is_(None),
                models.BankTransaction.status != "PENDING",
            )
        )
    else:
        active_pending_keys = [
            f"pending:{row.pending_key}"
            for row in db.query(models.PendingTransactionAnnotation.pending_key)
            .filter(
                models.PendingTransactionAnnotation.user_id == user_id,
                models.PendingTransactionAnnotation.status == "pending",
            )
            .all()
        ]
        query = query.filter(
            or_(
                models.BankTransaction.status.is_(None),
                models.BankTransaction.status != "PENDING",
                models.BankTransaction.investec_uuid.in_(active_pending_keys or ["__none__"]),
            )
        )

    return query.order_by(models.BankTransaction.transaction_date.desc())


def count_hidden_transactions(
    db: Session,
    user_id: int,
    **filters,
) -> int:
    """Count hidden rows that match the same non-hidden listing filters."""
    filters = dict(filters)
    filters["include_hidden"] = True
    filters["hidden_only"] = True
    return build_transactions_query(db, user_id, **filters).count()


def parse_date_param(value: str, field_name: str) -> datetime:
    try:
        return datetime.strptime(value, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError(f"Invalid {field_name}: expected YYYY-MM-DD") from exc


def get_user_accounts_for_export(
    db: Session,
    user_id: int,
    account_ids: List[int],
) -> List[models.InvestecAccount]:
    """Return active accounts owned by the user matching the given IDs."""
    unique_ids = list(dict.fromkeys(account_ids))
    accounts = (
        db.query(models.InvestecAccount)
        .filter(
            models.InvestecAccount.user_id == user_id,
            models.InvestecAccount.id.in_(unique_ids),
            models.InvestecAccount.is_active.is_(True),
        )
        .all()
    )
    if len(accounts) != len(unique_ids):
        return []
    return sorted(accounts, key=lambda a: a.id)


def daily_account_ids(db: Session, user_id: int) -> set[int]:
    """The daily spending account, or every account when none is marked primary."""
    rows = (
        db.query(models.InvestecAccount.id, models.InvestecAccount.is_primary)
        .filter(models.InvestecAccount.user_id == user_id)
        .all()
    )
    return {row.id for row in rows if row.is_primary} or {row.id for row in rows}


def account_display_name(account: models.InvestecAccount) -> str:
    return account.reference_name or account.account_name
