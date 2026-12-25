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
from .investec_transaction_identity import (
    _running_balance,
    assign_occurrences,
    disambiguated_occurrence_uuid,
    legacy_transaction_uuid,
    match_existing_transaction,
    next_occurrence_index,
    resolve_insert_uuid,
    stored_base_fingerprint,
)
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
_LOCK_CONNECTIONS = {}
_SYNC_LOCK_NAMESPACE = 87421001


def _try_user_sync_lock(db: Session, user_id: int) -> bool:
    from sqlalchemy import text

    conn = None
    try:
        # Hold a dedicated connection so the session-level lock survives commits.
        conn = db.get_bind().connect()
        locked = conn.execute(
            text("SELECT pg_try_advisory_lock(:ns, :uid)"),
            {"ns": _SYNC_LOCK_NAMESPACE, "uid": int(user_id)},
        ).scalar()
        if locked:
            _LOCK_CONNECTIONS[int(user_id)] = conn
            return True
        conn.close()
        return False
    except Exception:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        if _SYNC_LOCKS.get(user_id):
            return False
        _SYNC_LOCKS[user_id] = True
        return True


def _release_user_sync_lock(db: Session, user_id: int) -> None:
    from sqlalchemy import text

    conn = _LOCK_CONNECTIONS.pop(int(user_id), None)
    if conn is not None:
        try:
            conn.execute(
                text("SELECT pg_advisory_unlock(:ns, :uid)"),
                {"ns": _SYNC_LOCK_NAMESPACE, "uid": int(user_id)},
            )
        except Exception:
            pass
        finally:
            conn.close()
        return
    _SYNC_LOCKS[user_id] = False


def _cooldown_retry_after(db: Session, user_id: int) -> int | None:
    latest = (
        db.query(models.InvestecAccount.last_synced)
        .filter(
            models.InvestecAccount.user_id == user_id,
            models.InvestecAccount.last_synced.isnot(None),
        )
        .order_by(models.InvestecAccount.last_synced.desc())
        .first()
    )
    if not latest or not latest[0]:
        return None
    elapsed = (get_sast_now() - latest[0]).total_seconds()
    if elapsed < 60:
        return int(60 - elapsed) + 1
    return None


def sync_user_transactions_now(
    db: Session,
    user_id: int,
    account_ids=None,
    include_balances: bool = True,
    from_date: str | None = None,
    to_date: str | None = None,
) -> dict:
    """On-demand sync for one user, with a 60s cooldown and single-flight lock."""
    from fastapi import HTTPException

    retry_after = _cooldown_retry_after(db, user_id)
    if retry_after:
        raise HTTPException(
            status_code=429,
            detail="Sync cooldown active",
            headers={"Retry-After": str(retry_after)},
        )
    if not _try_user_sync_lock(db, user_id):
        raise HTTPException(status_code=429, detail="A sync is already running", headers={"Retry-After": "5"})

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
            stats = _sync_account_transactions(db, account, from_date=from_date, to_date=to_date) or {}
            results.append(
                {
                    "account_id": account.id,
                    "new_transactions": stats.get("new_transactions", 0),
                    "categorized": stats.get("categorized", 0),
                    "skipped_collisions": stats.get("skipped_collisions", 0),
                    "last_synced": account.last_synced.isoformat() if account.last_synced else None,
                    "balance_updated_at": account.balance_updated_at.isoformat() if account.balance_updated_at else None,
                }
            )
        payload = {"accounts": results}
        if from_date or to_date:
            payload["from_date"] = from_date
            payload["to_date"] = to_date
        return payload
    finally:
        _release_user_sync_lock(db, user_id)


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

    locked_users: set[int] = set()
    skipped_users: set[int] = set()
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
                if account.user_id in skipped_users:
                    continue
                if account.user_id not in locked_users:
                    if not _try_user_sync_lock(db, account.user_id):
                        logger.info(
                            "Skipping scheduled sync; user sync already running",
                            extra={"user_id": account.user_id, "job": "sync_investec_transactions"},
                        )
                        skipped_users.add(account.user_id)
                        continue
                    locked_users.add(account.user_id)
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
        for locked_user_id in locked_users:
            _release_user_sync_lock(db, locked_user_id)
        if should_close_db:
            db.close()


def _sync_account_transactions(
    db: Session,
    account: models.InvestecAccount,
    from_date: str | None = None,
    to_date: str | None = None,
):
    """Sync transactions for a single account"""
    user = account.owner

    # Decrypt user's Investec credentials
    client_id = decrypt_api_key(user.investec_client_id)
    client_secret = decrypt_api_key(user.investec_client_secret)
    api_key = decrypt_api_key(user.investec_api_key)

    # Initialize services
    investec = InvestecService(client_id, client_secret, api_key)

    # Determine date range for sync
    if from_date is None:
        if account.last_synced:
            # Fetch from last sync (with 1-day overlap to catch updates)
            from_date = (account.last_synced - timedelta(days=1)).strftime("%Y-%m-%d")
        else:
            # Initial sync: fetch last 180 days (6 months)
            from_date = (datetime.utcnow() - timedelta(days=180)).strftime("%Y-%m-%d")

    if to_date is None:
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

    new_count, categorized_count, skipped_collisions = _ingest_posted_transactions(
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
            "skipped_collisions": skipped_collisions,
            "account_id": account.id,
        },
    )
    return {
        "account_id": account.id,
        "new_transactions": new_count,
        "categorized": categorized_count,
        "skipped_collisions": skipped_collisions,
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

    accounts = db.query(models.InvestecAccount).filter(
        models.InvestecAccount.user_id == user.id,
        models.InvestecAccount.is_active == True
    ).all()

    if not _try_user_sync_lock(db, user.id):
        from fastapi import HTTPException

        raise HTTPException(status_code=429, detail="A sync is already running", headers={"Retry-After": "5"})

    try:
        return _sync_historical_transactions_locked(db, user, months, service, accounts)
    finally:
        _release_user_sync_lock(db, user.id)


def _sync_historical_transactions_locked(db, user, months, service, accounts) -> dict:
    to_date = datetime.utcnow()
    from_date = to_date - timedelta(days=30 * months)
    total_new = 0
    total_categorized = 0
    total_skipped = 0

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

            new_count, categorized_count, skipped = _ingest_posted_transactions(
                db, user, account, api_transactions, valid_rules
            )
            upsert_pending_rows(db, user, account, pending_transactions)
            total_new += new_count
            total_categorized += categorized_count
            total_skipped += skipped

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
            "skipped_collisions": total_skipped,
        },
    )

    return {
        'accounts_processed': len(accounts),
        'new_transactions': total_new,
        'categorized': total_categorized,
        'skipped_collisions': total_skipped,
    }


def _posted_rows_for_account(db: Session, user_id: int, account_id: int):
    return (
        db.query(models.BankTransaction)
        .filter(
            models.BankTransaction.user_id == user_id,
            models.BankTransaction.account_id == account_id,
            models.BankTransaction.investec_uuid.notlike("pending:%"),
        )
        .all()
    )


def _backfill_identity(existing: models.BankTransaction, assigned: dict) -> None:
    if assigned.get("native_uuid") and not existing.investec_native_uuid:
        existing.investec_native_uuid = assigned["native_uuid"]
    if assigned.get("posted_order") is not None and existing.investec_posted_order is None:
        existing.investec_posted_order = assigned["posted_order"]
    if not existing.occurrence_index:
        existing.occurrence_index = assigned["occurrence_index"]
    # Keep the stored running balance current so the exact-balance lookups keep
    # working even after Investec recalculates it.
    running = _running_balance(assigned["api_txn"].get("runningBalance"))
    stored = _running_balance(getattr(existing, "running_balance", None))
    if running is not None and (stored is None or abs(stored - running) >= 0.001):
        existing.running_balance = running


def _warn_if_legacy_row_unclaimed(existing_rows, claimed_ids: set[int], assigned: dict, account, api_txn: dict) -> None:
    """Safety net: flag a possible duplicate before inserting occurrence >= 2
    while an unclaimed legacy row with the same fingerprint is still unmatched."""
    if assigned.get("occurrence_index", 1) < 2:
        return
    for row in existing_rows:
        if getattr(row, "id", None) in claimed_ids:
            continue
        if getattr(row, "investec_native_uuid", None) is not None:
            continue
        if stored_base_fingerprint(account.investec_account_id, row) == assigned["fingerprint"]:
            logger.warning(
                "Inserting occurrence %s while unclaimed legacy row with same fingerprint remains unmatched: "
                "stored_row_id=%s new date=%s amount=%s type=%s description=%s",
                assigned["occurrence_index"],
                getattr(row, "id", None),
                api_txn.get("transactionDate"),
                api_txn.get("amount"),
                api_txn.get("type"),
                api_txn.get("description"),
            )
            return


def _ingest_posted_transactions(db: Session, user, account, api_transactions, valid_rules):
    """Insert missing posted occurrences without dropping same-day repeats."""
    new_count = 0
    categorized_count = 0
    skipped_collisions = 0
    existing_rows = _posted_rows_for_account(db, user.id, account.id)
    claimed_ids: set[int] = set()
    reserved_uuids: set[str] = set()

    for assigned in assign_occurrences(api_transactions):
        api_txn = assigned["api_txn"]
        existing = match_existing_transaction(
            assigned, existing_rows, claimed_ids, account.investec_account_id
        )
        if existing:
            claimed_ids.add(existing.id)
            _backfill_identity(existing, assigned)
            continue

        occurrence_index = next_occurrence_index(
            existing_rows, assigned["fingerprint"], account.investec_account_id
        )
        _warn_if_legacy_row_unclaimed(existing_rows, claimed_ids, assigned, account, api_txn)
        investec_uuid = resolve_insert_uuid(
            api_txn,
            occurrence_index,
            existing_rows,
            account.investec_account_id,
            reserved_uuids,
        )
        new_txn = models.BankTransaction(
            user_id=user.id,
            account_id=account.id,
            investec_uuid=investec_uuid,
            investec_native_uuid=assigned.get("native_uuid"),
            investec_posted_order=assigned.get("posted_order"),
            occurrence_index=occurrence_index,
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

        inserted = False
        for attempt in range(3):
            sp = db.begin_nested()
            try:
                db.add(new_txn)
                db.flush()
                sp.commit()
                inserted = True
                break
            except IntegrityError:
                sp.rollback()
                if attempt < 2:
                    new_txn.investec_uuid = disambiguated_occurrence_uuid(
                        api_txn, occurrence_index, salt=attempt + 1
                    )
                    reserved_uuids.add(new_txn.investec_uuid)
                    continue
                skipped_collisions += 1
                logger.warning(
                    "Skipping transaction after identity collision account=%s date=%s amount=%s type=%s description=%s uuid=%s",
                    account.id,
                    api_txn.get("transactionDate"),
                    api_txn.get("amount"),
                    api_txn.get("type"),
                    api_txn.get("description"),
                    new_txn.investec_uuid,
                )
                break
        if not inserted:
            continue

        existing_rows.append(new_txn)
        if getattr(new_txn, "id", None) is not None:
            claimed_ids.add(new_txn.id)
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
        if rule is not None and new_txn.category_source == "pending":
            rule.usage_count = max(0, (rule.usage_count or 1) - 1)
            categorized_count = max(0, categorized_count - 1)

    return new_count, categorized_count, skipped_collisions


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
