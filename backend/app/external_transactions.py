"""Serialization and list-building for external (bot) transaction endpoints."""
from fastapi import HTTPException
from sqlalchemy.orm import Session

from . import models
from .transaction_links import (
    effective_debit_amount,
    get_links_for_transaction,
)
from .transaction_mutations import hidden_duplicate_ids, open_duplicate_warning
from .transaction_query import (
    account_display_name,
    build_transactions_query,
    count_hidden_transactions,
)


def _link_summary(link: models.TransactionLink, role: str) -> dict:
    other = link.credit_transaction if role == "credit" else link.debit_transaction
    return {
        "transaction_id": link.credit_transaction_id if role == "credit" else link.debit_transaction_id,
        "description": (other.description if other else "") or "",
        "amount": link.amount,
        "link_type": getattr(link, "link_type", "offset") or "offset",
    }


def transaction_payload(
    txn: models.BankTransaction,
    links=None,
    splits=None,
    funded_by_manual_account_name=None,
    funded_by_investec_account_name=None,
    hidden_duplicates=None,
) -> dict:
    links = links if links is not None else []
    account = getattr(txn, "account", None)
    account_name = (account_display_name(account) or "") if account is not None else ""
    linked_credits = [
        _link_summary(link, "credit") for link in links if link.debit_transaction_id == txn.id
    ]
    linked_debits = [
        _link_summary(link, "debit") for link in links if link.credit_transaction_id == txn.id
    ]
    effective = (
        effective_debit_amount(txn, [link for link in links if link.debit_transaction_id == txn.id])
        if txn.transaction_type == "DEBIT"
        else abs(txn.amount)
    )
    return {
        "id": txn.id,
        "investec_uuid": txn.investec_uuid,
        "account_id": txn.account_id,
        "account_name": account_name,
        "transaction_type": txn.transaction_type,
        "amount": txn.amount,
        "effective_amount": round(effective, 2),
        "transaction_category": txn.transaction_category,
        "status": txn.status,
        "category": txn.category,
        "ai_category_confidence": txn.ai_category_confidence,
        "user_corrected": bool(txn.user_corrected),
        "hidden": bool(txn.hidden),
        "note": getattr(txn, "note", None),
        "category_source": getattr(txn, "category_source", None),
        "applied_rule_id": getattr(txn, "applied_rule_id", None),
        "budget_period_override": getattr(txn, "budget_period_override", None),
        "funded_by_manual_account_id": getattr(txn, "funded_by_manual_account_id", None),
        "funded_by_manual_account_name": funded_by_manual_account_name,
        "funded_by_investec_account_id": getattr(txn, "funded_by_investec_account_id", None),
        "funded_by_investec_account_name": funded_by_investec_account_name,
        "funded_amount": getattr(txn, "funded_amount", None),
        "splits": splits or [],
        "is_split": bool(splits),
        "description": txn.description,
        "transaction_date": txn.transaction_date.isoformat() if txn.transaction_date else None,
        "has_links": bool(links),
        "linked_credits": linked_credits,
        "linked_debits": linked_debits,
        "possible_duplicate_of_id": open_duplicate_warning(txn, hidden_duplicates or set()),
    }


def list_transactions(
    db: Session,
    user_id: int,
    *,
    from_date=None,
    to_date=None,
    category=None,
    transaction_type=None,
    status=None,
    search=None,
    account_ids=None,
    include_transfers=False,
    include_hidden=False,
    hidden_only=False,
    include_pending=False,
    limit=100,
    offset=0,
) -> dict:
    query_kwargs = dict(
        account_ids=account_ids,
        category=category,
        from_date=from_date,
        to_date=to_date,
        search=search,
        transaction_type=transaction_type,
        include_transfers=include_transfers,
        include_hidden=include_hidden or hidden_only,
        hidden_only=hidden_only,
        include_pending=include_pending,
        status=status,
    )
    query = build_transactions_query(db, user_id, **query_kwargs)
    total = query.count()
    transactions = query.limit(limit).offset(offset).all()
    from .transaction_splits import load_splits_by_transaction, serialize_split

    splits_by_txn = load_splits_by_transaction(db, user_id)
    account_names = {
        account.id: account.name
        for account in db.query(models.ManualBankAccount).filter(models.ManualBankAccount.user_id == user_id).all()
    }
    from .transaction_query import account_display_name

    investec_names = {
        account.id: account_display_name(account)
        for account in db.query(models.InvestecAccount).filter(models.InvestecAccount.user_id == user_id).all()
    }
    hidden_duplicates = hidden_duplicate_ids(db, transactions)
    rows = []
    for txn in transactions:
        links = get_links_for_transaction(db, user_id, txn.id)
        splits = [serialize_split(row) for row in splits_by_txn.get(txn.id, [])]
        funded_name = account_names.get(getattr(txn, "funded_by_manual_account_id", None))
        investec_funded_name = investec_names.get(getattr(txn, "funded_by_investec_account_id", None))
        rows.append(transaction_payload(txn, links, splits, funded_name, investec_funded_name, hidden_duplicates))
    hidden_count = count_hidden_transactions(
        db,
        user_id,
        account_ids=account_ids,
        category=category,
        from_date=from_date,
        to_date=to_date,
        search=search,
        transaction_type=transaction_type,
        include_transfers=include_transfers,
        status=status,
    )
    return {
        "transactions": rows,
        "count": total,
        "hidden_count": hidden_count,
        "filters_applied": {
            "include_transfers": bool(include_transfers),
            "include_hidden": bool(include_hidden or hidden_only),
            "include_pending": bool(include_pending),
            "hidden_only": bool(hidden_only),
        },
    }


def resolve_include_transfers(
    db: Session,
    user_id: int,
    include_transfers,
    *,
    category=None,
    search=None,
    account_ids=None,
) -> bool:
    """Default include_transfers for the external list.

    Explicit True/False is honoured. When omitted, include transfers if the
    caller is looking at the transfers category, searching, or targeting a
    non-primary Investec account (for example Normal Savings).
    """
    if include_transfers is not None:
        return bool(include_transfers)
    if category and "transfers" in category:
        return True
    if search:
        return True
    if account_ids:
        accounts = (
            db.query(models.InvestecAccount)
            .filter(
                models.InvestecAccount.user_id == user_id,
                models.InvestecAccount.id.in_(account_ids),
            )
            .all()
        )
        if any(not account.is_primary for account in accounts):
            return True
    return False


def payload_for_transaction(db: Session, user_id: int, txn: models.BankTransaction, links=None) -> dict:
    from .transaction_splits import list_splits, serialize_split

    links = links if links is not None else get_links_for_transaction(db, user_id, txn.id)
    splits = [serialize_split(row) for row in list_splits(db, user_id, txn.id)]
    funded_name = None
    funded_id = getattr(txn, "funded_by_manual_account_id", None)
    if funded_id:
        account = (
            db.query(models.ManualBankAccount)
            .filter(models.ManualBankAccount.id == funded_id, models.ManualBankAccount.user_id == user_id)
            .first()
        )
        funded_name = account.name if account else None
    investec_funded_name = None
    investec_funded_id = getattr(txn, "funded_by_investec_account_id", None)
    if investec_funded_id:
        investec_account = (
            db.query(models.InvestecAccount)
            .filter(models.InvestecAccount.id == investec_funded_id, models.InvestecAccount.user_id == user_id)
            .first()
        )
        if investec_account:
            investec_funded_name = account_display_name(investec_account)
    return transaction_payload(
        txn, links, splits, funded_name, investec_funded_name, hidden_duplicate_ids(db, [txn])
    )


def get_transaction(db: Session, user_id: int, transaction_id: int) -> dict:
    txn = (
        db.query(models.BankTransaction)
        .filter(models.BankTransaction.id == transaction_id, models.BankTransaction.user_id == user_id)
        .first()
    )
    if not txn:
        raise HTTPException(status_code=404, detail="Transaction not found")
    return payload_for_transaction(db, user_id, txn)
