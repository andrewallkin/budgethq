"""Replace and apply per-transaction category/funding splits."""

from fastapi import HTTPException
from sqlalchemy.orm import Session

from . import models
from .transaction_categories import is_valid_category
from .utils import get_sast_now


def list_splits(db: Session, user_id: int, transaction_id: int) -> list[models.TransactionSplit]:
    return (
        db.query(models.TransactionSplit)
        .filter(
            models.TransactionSplit.user_id == user_id,
            models.TransactionSplit.transaction_id == transaction_id,
        )
        .all()
    )


def replace_splits(db: Session, user_id: int, transaction_id: int, splits: list[dict]) -> list[dict]:
    txn = (
        db.query(models.BankTransaction)
        .filter(
            models.BankTransaction.id == transaction_id,
            models.BankTransaction.user_id == user_id,
        )
        .first()
    )
    if not txn:
        raise HTTPException(status_code=404, detail="Transaction not found")
    if not splits:
        db.query(models.TransactionSplit).filter(
            models.TransactionSplit.transaction_id == transaction_id,
            models.TransactionSplit.user_id == user_id,
        ).delete()
        db.commit()
        return []

    total = 0.0
    cleaned = []
    for item in splits:
        amount = abs(float(item.get("amount") or 0))
        category = item.get("category")
        if amount <= 0:
            raise HTTPException(status_code=400, detail="Each split amount must be greater than zero")
        if not category or not is_valid_category(category):
            raise HTTPException(status_code=400, detail="Each split needs a valid category")
        total += amount
        funded_id = item.get("funded_by_manual_account_id")
        investec_funded_id = item.get("funded_by_investec_account_id")
        if funded_id and investec_funded_id:
            raise HTTPException(
                status_code=400,
                detail="A split can be funded by a manual account or an Investec account, not both",
            )
        if funded_id:
            account = (
                db.query(models.ManualBankAccount)
                .filter(
                    models.ManualBankAccount.id == funded_id,
                    models.ManualBankAccount.user_id == user_id,
                )
                .first()
            )
            if not account:
                raise HTTPException(status_code=404, detail="Manual account not found")
            if getattr(account, "is_archived", False):
                raise HTTPException(status_code=400, detail="Archived manual accounts cannot fund transactions")
        if investec_funded_id:
            investec_account = (
                db.query(models.InvestecAccount)
                .filter(
                    models.InvestecAccount.id == investec_funded_id,
                    models.InvestecAccount.user_id == user_id,
                )
                .first()
            )
            if not investec_account:
                raise HTTPException(status_code=404, detail="Investec account not found")
            if getattr(investec_account, "is_primary", False):
                raise HTTPException(
                    status_code=400,
                    detail="The primary spending account cannot fund transactions",
                )
        cleaned.append(item | {"amount": amount, "category": category})
    if abs(total - abs(txn.amount or 0)) > 0.01:
        raise HTTPException(status_code=400, detail="Split amounts must sum to the transaction amount")

    db.query(models.TransactionSplit).filter(
        models.TransactionSplit.transaction_id == transaction_id,
        models.TransactionSplit.user_id == user_id,
    ).delete()
    rows = []
    for item in cleaned:
        row = models.TransactionSplit(
            user_id=user_id,
            transaction_id=transaction_id,
            amount=item["amount"],
            category=item["category"],
            funded_by_manual_account_id=item.get("funded_by_manual_account_id"),
            funded_by_investec_account_id=item.get("funded_by_investec_account_id"),
            note=item.get("note"),
            created_at=get_sast_now(),
        )
        db.add(row)
        rows.append(row)
    db.commit()
    return [serialize_split(row) for row in rows]


def serialize_split(row: models.TransactionSplit) -> dict:
    return {
        "id": row.id,
        "amount": row.amount,
        "category": row.category,
        "funded_by_manual_account_id": row.funded_by_manual_account_id,
        "funded_by_investec_account_id": getattr(row, "funded_by_investec_account_id", None),
        "note": row.note,
    }


def load_splits_by_transaction(db: Session, user_id: int) -> dict[int, list[models.TransactionSplit]]:
    grouped: dict[int, list[models.TransactionSplit]] = {}
    for row in db.query(models.TransactionSplit).filter(models.TransactionSplit.user_id == user_id).all():
        grouped.setdefault(row.transaction_id, []).append(row)
    return grouped
