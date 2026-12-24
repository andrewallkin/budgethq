"""
Investec Background Sync Jobs

Handles periodic syncing of accounts and transactions.
"""

from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from . import models
from . import rule_matching
from .database import SessionLocal
from .investec_service import InvestecService
from .investec_transaction_identity import assign_occurrences, legacy_transaction_uuid
from .pending_transactions import apply_pending_annotations_to_posted, upsert_pending_rows
from .transaction_categorizer import TransactionCategorizer
from .utils import decrypt_api_key, get_sast_now
from .logging_utils import redact_description
from .transaction_categories import is_valid_category
from datetime import datetime, timedelta
import logging

logger = logging.getLogger(__name__)


def sync_investec_accounts():
    """
    Sync account list and balances for all users with Investec credentials.

    Runs hourly to update account balances and discover new accounts.
    """
    db = SessionLocal()
    try:
        # Get all users with Investec credentials
        users = db.query(models.User).filter(
            models.User.investec_client_id.isnot(None),
            models.User.investec_client_secret.isnot(None),
            models.User.investec_api_key.isnot(None)
        ).all()

        logger.info(
            "Account sync started",
            extra={"user_count": len(users), "job": "sync_investec_accounts"},
        )

        for user in users:
            try:
                _sync_user_accounts(db, user)
            except Exception as e:
                logger.exception(
                    "Account sync for user failed: %s: %s",
                    type(e).__name__,
                    e,
                    extra={"user_id": user.id, "job": "sync_investec_accounts"},
                )
                continue

        logger.info("Account sync completed", extra={"job": "sync_investec_accounts"})

    except Exception as e:
        logger.exception(
            "Account sync job failed: %s: %s",
            type(e).__name__,
            e,
            extra={"job": "sync_investec_accounts"},
        )
    finally:
        db.close()


def _sync_user_accounts(db: Session, user: models.User):
    """Sync accounts for a single user"""
    # Decrypt credentials
    client_id = decrypt_api_key(user.investec_client_id)
    client_secret = decrypt_api_key(user.investec_client_secret)
    api_key = decrypt_api_key(user.investec_api_key)

    # Initialize Investec service
    investec = InvestecService(client_id, client_secret, api_key)

    # Fetch accounts from API
    api_accounts = investec.list_accounts()

    for api_account in api_accounts:
        account_id = api_account.get("accountId")

        # Check if account already exists
        existing = db.query(models.InvestecAccount).filter(
            models.InvestecAccount.investec_account_id == account_id
        ).first()

        if existing:
            # Update existing account details
            existing.account_number = api_account.get("accountNumber")
            existing.account_name = api_account.get("accountName")
            existing.reference_name = api_account.get("referenceName")
            existing.product_name = api_account.get("productName")
            existing.last_synced = get_sast_now()
        else:
            # Create new account
            new_account = models.InvestecAccount(
                user_id=user.id,
                investec_account_id=account_id,
                account_number=api_account.get("accountNumber"),
                account_name=api_account.get("accountName"),
                reference_name=api_account.get("referenceName"),
                product_name=api_account.get("productName"),
                last_synced=get_sast_now()
            )
            db.add(new_account)

        # Fetch and update balance
        try:
            balance_data = investec.get_account_balance(account_id)
            account = existing or new_account

            account.current_balance = balance_data.get("currentBalance")
            account.available_balance = balance_data.get("availableBalance")
            account.currency = balance_data.get("currency", "ZAR")
            account.balance_updated_at = get_sast_now()

        except Exception as e:
            logger.warning(
                "Balance fetch failed: %s: %s",
                type(e).__name__,
                e,
                extra={"account_id": account_id, "user_id": user.id},
            )

    db.commit()
    logger.info(
        "Accounts synced",
        extra={"account_count": len(api_accounts), "user_id": user.id},
    )


_SYNC_LOCKS = {}
_SYNC_LAST_RUN = {}


def sync_user_transactions_now(db: Session, user_id: int, account_ids=None, include_balances: bool = True) -> dict:
    """On-demand sync for one user, with a 60s cooldown and single-flight lock."""
    from fastapi import HTTPException
    import time

    now = time.time()
    last = _SYNC_LAST_RUN.get(user_id)
    if last and now - last < 60:
        retry_after = int(60 - (now - last)) + 1
        raise HTTPException(
            status_code=429,
            detail="Sync cooldown active",
            headers={"Retry-After": str(retry_after)},
        )
    if _SYNC_LOCKS.get(user_id):
        raise HTTPException(status_code=429, detail="A sync is already running", headers={"Retry-After": "5"})

    _SYNC_LOCKS[user_id] = True
    try:
        user = db.query(models.User).filter(models.User.id == user_id).first()
        if include_balances and user:
            _sync_user_accounts(db, user)

        query = db.query(models.InvestecAccount).filter(
            models.InvestecAccount.user_id == user_id,
            models.InvestecAccount.is_active == True,
        )
        if account_ids:
            query = query.filter(models.InvestecAccount.id.in_(account_ids))
        accounts = query.all()
        results = []
        for account in accounts:
            stats = _sync_account_transactions(db, account) or {}
            results.append(
                {
                    "account_id": account.id,
                    "new_transactions": stats.get("new_transactions", 0),
                    "categorized": stats.get("categorized", 0),
                    "last_synced": account.last_synced.isoformat() if account.last_synced else None,
                    "balance_updated_at": account.balance_updated_at.isoformat() if account.balance_updated_at else None,
                }
            )
        _SYNC_LAST_RUN[user_id] = time.time()
        return {"accounts": results}
    finally:
        _SYNC_LOCKS[user_id] = False


def sync_status_for_user(db: Session, user_id: int) -> dict:
    accounts = db.query(models.InvestecAccount).filter(
        models.InvestecAccount.user_id == user_id
    ).all()
    return {
        "accounts": [
            {
                "account_id": account.id,
                "last_synced": account.last_synced.isoformat() if account.last_synced else None,
                "balance_updated_at": account.balance_updated_at.isoformat() if account.balance_updated_at else None,
            }
            for account in accounts
        ]
    }


def sync_investec_transactions(db: Session = None, user_id: int = None):
    """
    Sync transactions for all connected accounts.

    Runs every 15 minutes to fetch new transactions.

    Args:
        db: Optional database session (creates new if not provided)
        user_id: Optional user ID to sync only that user's accounts
    """
    should_close_db = False
    if db is None:
        db = SessionLocal()
        should_close_db = True

    try:
        # Get all active Investec accounts (optionally filtered by user)
        query = db.query(models.InvestecAccount).filter(
            models.InvestecAccount.is_active == True
        )

        if user_id:
            query = query.filter(models.InvestecAccount.user_id == user_id)

        accounts = query.all()

        logger.info(
            "Transaction sync started",
            extra={"account_count": len(accounts), "job": "sync_investec_transactions"},
        )

        for account in accounts:
            try:
                _sync_account_transactions(db, account)
            except Exception as e:
                logger.exception(
                    "Transaction sync for account failed: %s: %s",
                    type(e).__name__,
                    e,
                    extra={"account_id": account.id, "job": "sync_investec_transactions"},
                )
                continue

        logger.info("Transaction sync completed", extra={"job": "sync_investec_transactions"})

    except Exception as e:
        logger.exception(
            "Transaction sync job failed: %s: %s",
            type(e).__name__,
            e,
            extra={"job": "sync_investec_transactions"},
        )
    finally:
        if should_close_db:
            db.close()


def _sync_account_transactions(db: Session, account: models.InvestecAccount):
    """Sync transactions for a single account"""
    user = account.owner

    # Decrypt user's Investec credentials
    client_id = decrypt_api_key(user.investec_client_id)
    client_secret = decrypt_api_key(user.investec_client_secret)
    api_key = decrypt_api_key(user.investec_api_key)

    # Initialize services
    investec = InvestecService(client_id, client_secret, api_key)

    # Determine date range for sync
    if account.last_synced:
        # Fetch from last sync (with 1-day overlap to catch updates)
        from_date = (account.last_synced - timedelta(days=1)).strftime("%Y-%m-%d")
    else:
        # Initial sync: fetch last 180 days (6 months)
        from_date = (datetime.utcnow() - timedelta(days=180)).strftime("%Y-%m-%d")

    to_date = datetime.utcnow().strftime("%Y-%m-%d")

    # Fetch posted transactions separately from pending so a posted copy is never
    # treated as a duplicate of its pending row.
    api_transactions = investec.get_transactions(
        account.investec_account_id,
        from_date=from_date,
        to_date=to_date,
        include_pending=False
    )
    pending_transactions = investec.get_transactions(
        account.investec_account_id,
        from_date=from_date,
        to_date=to_date,
        include_pending=True
    )

    rules = db.query(models.CategorizationRule).filter(
        models.CategorizationRule.user_id == user.id,
        models.CategorizationRule.is_active == True
    ).order_by(models.CategorizationRule.priority.desc()).all()
    valid_rules = [rule for rule in rules if is_valid_category(rule.category)]

    new_count, categorized_count = _ingest_posted_transactions(
        db, user, account, api_transactions, valid_rules
    )
    upsert_pending_rows(db, user, account, pending_transactions)

    # Update account last synced timestamp
    account.last_synced = get_sast_now()

    db.commit()
    logger.info(
        "Account transactions synced",
        extra={
            "new_count": new_count,
            "categorized_count": categorized_count,
            "account_id": account.id,
        },
    )
    return {
        "account_id": account.id,
        "new_transactions": new_count,
        "categorized": categorized_count,
        "last_synced": account.last_synced.isoformat() if account.last_synced else None,
    }


def sync_historical_transactions_for_user(
    db: Session,
    user: models.User,
    months: int
) -> dict:
    """
    Sync historical transactions for a user across all active accounts.

    Args:
        db: Database session
        user: User object
        months: Number of months to sync (1-12)

    Returns:
        dict with sync statistics
    """
    # Get credentials
    client_id = decrypt_api_key(user.investec_client_id)
    client_secret = decrypt_api_key(user.investec_client_secret)
    api_key = decrypt_api_key(user.investec_api_key)

    service = InvestecService(client_id, client_secret, api_key)

    # Calculate date range
    to_date = datetime.utcnow()
    from_date = to_date - timedelta(days=30 * months)

    accounts = db.query(models.InvestecAccount).filter(
        models.InvestecAccount.user_id == user.id,
        models.InvestecAccount.is_active == True
    ).all()

    total_new = 0
    total_categorized = 0

    for account in accounts:
        try:
            # Fetch from API (exclude PENDING to avoid duplicates when they post)
            api_transactions = service.get_transactions(
                account.investec_account_id,
                from_date=from_date.strftime("%Y-%m-%d"),
                to_date=to_date.strftime("%Y-%m-%d"),
                include_pending=False
            )

            # Load user's categorization rules once per account
            rules = db.query(models.CategorizationRule).filter(
                models.CategorizationRule.user_id == user.id,
                models.CategorizationRule.is_active == True
            ).order_by(models.CategorizationRule.priority.desc()).all()
            valid_rules = [rule for rule in rules if is_valid_category(rule.category)]

            pending_transactions = service.get_transactions(
                account.investec_account_id,
                from_date=from_date.strftime("%Y-%m-%d"),
                to_date=to_date.strftime("%Y-%m-%d"),
                include_pending=True
            )

            new_count, categorized_count = _ingest_posted_transactions(
                db, user, account, api_transactions, valid_rules
            )
            upsert_pending_rows(db, user, account, pending_transactions)
            total_new += new_count
            total_categorized += categorized_count

            # Update account last synced timestamp
            account.last_synced = get_sast_now()

            # Commit after each account to avoid batch insert conflicts
            db.commit()

        except Exception as e:
            logger.exception(
                "Historical transaction sync for account failed: %s: %s",
                type(e).__name__,
                e,
                extra={"account_id": account.id, "user_id": user.id},
            )
            db.rollback()  # Rollback failed account
            continue

    logger.info(
        "Historical transaction sync completed",
        extra={
            "user_id": user.id,
            "new_count": total_new,
            "categorized_count": total_categorized,
        },
    )

    return {
        'accounts_processed': len(accounts),
        'new_transactions': total_new,
        'categorized': total_categorized
    }


def _find_existing_transaction(db: Session, user_id: int, assigned: dict):
    native = assigned.get("native_uuid")
    if native:
        existing = db.query(models.BankTransaction).filter(
            models.BankTransaction.user_id == user_id,
            models.BankTransaction.investec_native_uuid == native,
        ).first()
        if existing:
            return existing
    return db.query(models.BankTransaction).filter(
        models.BankTransaction.investec_uuid == assigned["investec_uuid"]
    ).first()


def _backfill_identity(existing: models.BankTransaction, assigned: dict) -> None:
    if assigned.get("native_uuid") and not existing.investec_native_uuid:
        existing.investec_native_uuid = assigned["native_uuid"]
    if assigned.get("posted_order") is not None and existing.investec_posted_order is None:
        existing.investec_posted_order = assigned["posted_order"]
    if not existing.occurrence_index:
        existing.occurrence_index = assigned["occurrence_index"]


def _ingest_posted_transactions(db: Session, user, account, api_transactions, valid_rules):
    """Insert missing posted occurrences without dropping same-day repeats."""
    new_count = 0
    categorized_count = 0

    for assigned in assign_occurrences(api_transactions):
        api_txn = assigned["api_txn"]
        existing = _find_existing_transaction(db, user.id, assigned)
        if existing:
            _backfill_identity(existing, assigned)
            continue

        new_txn = models.BankTransaction(
            user_id=user.id,
            account_id=account.id,
            investec_uuid=assigned["investec_uuid"],
            investec_native_uuid=assigned.get("native_uuid"),
            investec_posted_order=assigned.get("posted_order"),
            occurrence_index=assigned["occurrence_index"],
            transaction_type=api_txn.get("type"),
            transaction_category=api_txn.get("transactionType"),
            status=api_txn.get("status"),
            description=api_txn.get("description", ""),
            amount=api_txn.get("amount", 0.0),
            transaction_date=_parse_date(api_txn.get("transactionDate")),
            posting_date=_parse_date(api_txn.get("postingDate")),
            value_date=_parse_date(api_txn.get("valueDate")),
            card_number=api_txn.get("cardNumber"),
            running_balance=api_txn.get("runningBalance"),
            synced_at=get_sast_now()
        )

        sp = db.begin_nested()
        try:
            db.add(new_txn)
            db.flush()
            sp.commit()
        except IntegrityError:
            sp.rollback()
            logger.debug(
                "Skipping duplicate transaction %s (concurrent insert)",
                assigned["investec_uuid"],
            )
            continue

        new_count += 1
        rule = rule_matching.get_matching_rule(
            new_txn.description,
            new_txn.transaction_type,
            valid_rules,
            amount=new_txn.amount,
            account_id=new_txn.account_id,
        )
        if rule is not None:
            new_txn.category = rule.category
            new_txn.ai_category_confidence = 1.0
            new_txn.category_source = "rule"
            new_txn.applied_rule_id = rule.id
            rule.usage_count += 1
            categorized_count += 1
        apply_pending_annotations_to_posted(db, user, account, new_txn)

    return new_count, categorized_count


def _generate_transaction_uuid(api_txn: dict) -> str:
    """Legacy hash kept for tests and backward-compatible lookups."""
    return legacy_transaction_uuid(api_txn)


def _parse_date(date_str: str) -> datetime:
    """Parse date string from Investec API (YYYY-MM-DD format)"""
    if not date_str:
        return None

    try:
        return datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        logger.warning("Date parse failed: %s", date_str)
        return None


def _categorize_new_transaction(db: Session, user: models.User, api_txn: dict) -> dict:
    """Categorize a newly synced transaction"""
    api_key = decrypt_api_key(user.openrouter_api_key)
    categorizer = TransactionCategorizer(api_key, db)

    transaction_dict = {
        'description': api_txn.get('description', ''),
        'amount': api_txn.get('amount', 0.0),
        'type': api_txn.get('type', 'DEBIT')
    }

    return categorizer.categorize_transaction(transaction_dict, user.id)
