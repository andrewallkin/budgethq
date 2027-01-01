"""Covers: money in that pays for all or part of a purchase.

Covers are only created when the user says so. Eligibility depends on the
account, direction, category and amounts, never on descriptions or references.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, List, Optional

from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from . import models
from .transaction_query import daily_account_ids

HALF_CENT = 0.005


@dataclass
class LinkedTransactionSummary:
    link_id: int
    transaction_id: int
    description: str
    amount: float
    link_amount: float
    category: Optional[str]
    transaction_date: Optional[object]
    link_type: str = "offset"


def _links_query(db: Session, user_id: int):
    return (
        db.query(models.TransactionLink)
        .options(
            joinedload(models.TransactionLink.debit_transaction),
            joinedload(models.TransactionLink.credit_transaction),
        )
        .filter(models.TransactionLink.user_id == user_id)
    )


def load_user_transaction_links(db: Session, user_id: int) -> List[models.TransactionLink]:
    return _links_query(db, user_id).all()


def get_links_for_transaction(db: Session, user_id: int, transaction_id: int) -> List[models.TransactionLink]:
    return (
        _links_query(db, user_id)
        .filter(
            or_(
                models.TransactionLink.debit_transaction_id == transaction_id,
                models.TransactionLink.credit_transaction_id == transaction_id,
            )
        )
        .all()
    )


def covered_amount(txn, links: Iterable) -> float:
    """How much of this debit is paid for, or how much of this credit is used."""
    side = "debit_transaction_id" if txn.transaction_type == "DEBIT" else "credit_transaction_id"
    return sum(link.amount for link in links if getattr(link, side) == txn.id)


def uncovered_amount(txn, links: Iterable) -> float:
    return round(max(0.0, abs(txn.amount or 0.0) - covered_amount(txn, links)), 2)


def _owned_transaction(db: Session, user_id: int, transaction_id: int) -> models.BankTransaction:
    txn = (
        db.query(models.BankTransaction)
        .filter(
            models.BankTransaction.id == transaction_id,
            models.BankTransaction.user_id == user_id,
        )
        # Two covers saved at once must not both pass the limits below.
        .with_for_update()
        .populate_existing()
        .first()
    )
    if not txn:
        raise HTTPException(status_code=404, detail="Transaction not found")
    return txn


def _require_posted_daily(db: Session, user_id: int, txn, name: str) -> None:
    if txn.status == "PENDING":
        raise HTTPException(status_code=400, detail=f"The {name} is still pending. Cover it once it has posted")
    if txn.hidden:
        raise HTTPException(status_code=400, detail=f"The {name} is hidden. Unhide it first")
    if txn.account_id not in daily_account_ids(db, user_id):
        raise HTTPException(status_code=400, detail=f"The {name} must be in your daily account")


def _validate_cover(db: Session, user_id: int, debit, credit) -> None:
    if debit.transaction_type != "DEBIT":
        raise HTTPException(status_code=400, detail="Only money out can be covered")
    if credit.transaction_type != "CREDIT":
        raise HTTPException(status_code=400, detail="Only money in can cover a purchase")
    if credit.category == "salary":
        raise HTTPException(status_code=400, detail="Salary can't cover a purchase")
    _require_posted_daily(db, user_id, debit, "purchase")
    _require_posted_daily(db, user_id, credit, "money in")


def resolve_cover_amount(credit_left: float, debit_left: float, requested: Optional[float] = None) -> float:
    """The amount to cover. Defaults to whatever still fits on both sides."""
    credit_left, debit_left = round(credit_left, 2), round(debit_left, 2)
    amount = min(credit_left, debit_left) if requested is None else float(requested)
    if not math.isfinite(amount):
        raise HTTPException(status_code=400, detail="Cover amount must be a number")
    amount = round(amount, 2)
    if requested is None and amount <= 0:
        side = "money in has nothing left to use" if credit_left <= 0 else "purchase is already fully covered"
        raise HTTPException(status_code=400, detail=f"The {side}")
    if amount <= 0:
        raise HTTPException(status_code=400, detail="Cover amount must be greater than zero")
    if amount > credit_left:
        raise HTTPException(status_code=400, detail=f"Only R{credit_left:.2f} of the money in is left to use")
    if amount > debit_left:
        raise HTTPException(status_code=400, detail=f"Only R{debit_left:.2f} of the purchase is left to cover")
    return amount


def _save_cover(
    db: Session, user_id: int, link: Optional[models.TransactionLink], debit_id: int, credit_id: int, amount
) -> models.TransactionLink:
    # Always lock in id order so two requests can't wait on each other.
    locked = {txn_id: _owned_transaction(db, user_id, txn_id) for txn_id in sorted({debit_id, credit_id})}
    debit, credit = locked[debit_id], locked[credit_id]
    _validate_cover(db, user_id, debit, credit)

    others = [
        other
        for other in db.query(models.TransactionLink)
        .filter(
            or_(
                models.TransactionLink.debit_transaction_id == debit_id,
                models.TransactionLink.credit_transaction_id == credit_id,
            )
        )
        .all()
        if link is None or other.id != link.id
    ]
    existing = next(
        (o for o in others if o.debit_transaction_id == debit_id and o.credit_transaction_id == credit_id), None
    )
    if existing:
        raise _already_covered(existing.id)

    resolved = resolve_cover_amount(
        abs(credit.amount or 0.0) - covered_amount(credit, others),
        abs(debit.amount or 0.0) - covered_amount(debit, others),
        amount,
    )
    if link is None:
        link = models.TransactionLink(user_id=user_id)
        db.add(link)
    link.debit_transaction_id = debit_id
    link.credit_transaction_id = credit_id
    link.amount = resolved
    if abs(debit.amount or 0.0) - covered_amount(debit, others) - resolved < HALF_CENT:
        debit.waiting_for_cover = False
    try:
        db.commit()
    except IntegrityError:
        # A concurrent request covered the same pair first.
        db.rollback()
        duplicate = (
            db.query(models.TransactionLink)
            .filter(
                models.TransactionLink.debit_transaction_id == debit_id,
                models.TransactionLink.credit_transaction_id == credit_id,
            )
            .first()
        )
        raise _already_covered(duplicate.id if duplicate else None) from None
    db.refresh(link)
    return link


def _already_covered(link_id: Optional[int]) -> HTTPException:
    detail = {"detail": "This credit is already linked to this debit"}
    if link_id is not None:
        detail["existing_link_id"] = link_id
    return HTTPException(status_code=409, detail=detail)


def create_transaction_link(
    db: Session,
    user_id: int,
    debit_transaction_id: int,
    credit_transaction_id: int,
    amount: Optional[float] = None,
) -> models.TransactionLink:
    return _save_cover(db, user_id, None, debit_transaction_id, credit_transaction_id, amount)


def _owned_link(db: Session, user_id: int, link_id: int) -> models.TransactionLink:
    link = (
        db.query(models.TransactionLink)
        .filter(models.TransactionLink.id == link_id, models.TransactionLink.user_id == user_id)
        .first()
    )
    if not link:
        raise HTTPException(status_code=404, detail="Transaction link not found")
    return link


def update_transaction_link(
    db: Session,
    user_id: int,
    link_id: int,
    amount: Optional[float] = None,
    debit_transaction_id: Optional[int] = None,
    credit_transaction_id: Optional[int] = None,
) -> models.TransactionLink:
    """Change a cover's amount, or move it to another purchase or credit."""
    if amount is None and debit_transaction_id is None and credit_transaction_id is None:
        raise HTTPException(
            status_code=400, detail="Provide amount, debit_transaction_id or credit_transaction_id"
        )
    link = _owned_link(db, user_id, link_id)
    return _save_cover(
        db,
        user_id,
        link,
        debit_transaction_id or link.debit_transaction_id,
        credit_transaction_id or link.credit_transaction_id,
        link.amount if amount is None else amount,
    )


def delete_transaction_link(db: Session, user_id: int, link_id: int) -> None:
    db.delete(_owned_link(db, user_id, link_id))
    db.commit()


def summarize_linked_transaction(link: models.TransactionLink, role: str) -> LinkedTransactionSummary:
    txn = link.credit_transaction if role == "credit" else link.debit_transaction
    return LinkedTransactionSummary(
        link_id=link.id,
        transaction_id=txn.id,
        description=txn.description,
        amount=txn.amount,
        link_amount=link.amount,
        category=txn.category,
        transaction_date=txn.transaction_date,
        link_type=getattr(link, "link_type", "offset") or "offset",
    )
