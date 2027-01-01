"""
Investec API Router

Handles all Investec integration endpoints:
- Credential management
- Account management
- Transaction management
- Categorization rules
"""

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session
from typing import Dict, List, Optional
from pydantic import BaseModel, Field
from datetime import datetime, timedelta

from .. import models, auth
from ..database import get_db
from ..utils import encrypt_api_key, decrypt_api_key, get_sast_now
from ..investec_reconcile import reconcile_account
from ..investec_service import InvestecService
from ..transaction_categorizer import TransactionCategorizer
from ..investec_sync import _sync_user_accounts, _sync_account_transactions
from ..logging_utils import redact_description
from ..transaction_budget_summary import build_budget_comparison
from ..transaction_categories import VALID_TRANSACTION_CATEGORIES, is_valid_category
from ..transaction_mutations import (
    clear_duplicate_warning,
    hidden_duplicate_ids,
    open_duplicate_warning,
    set_transaction_category,
    set_transaction_funding,
    set_transaction_hidden,
)
from ..rule_matching import get_matching_rule, matches_rule_pattern, rule_applies_to_type
from ..transaction_links import (
    create_transaction_link,
    delete_transaction_link,
    effective_debit_amount,
    get_links_for_transaction,
    load_user_transaction_links,
    summarize_linked_transaction,
)
from ..transaction_pdf import ExportTransactionRow, build_transactions_pdf
from ..transaction_query import (
    account_display_name,
    build_transactions_query,
    count_hidden_transactions,
    get_user_accounts_for_export,
    parse_date_param,
)

import logging

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/investec", tags=["investec"])


# =====================================================
# Request/Response Models
# =====================================================

class InvestecCredentials(BaseModel):
    client_id: str
    client_secret: str
    api_key: str


class InvestecCredentialUpdate(BaseModel):
    """Replace one or more stored Investec credentials without touching synced data."""

    client_id: Optional[str] = None
    client_secret: Optional[str] = None
    api_key: Optional[str] = None


class CredentialsStatus(BaseModel):
    is_connected: bool
    last_synced: Optional[datetime] = None


class HistoricalSyncRequest(BaseModel):
    months: int = Field(..., ge=1, le=12, description="Number of months to sync (1-12)")


class AccountResponse(BaseModel):
    id: int
    investec_account_id: str
    account_number: str
    account_name: str
    reference_name: Optional[str]
    product_name: str
    current_balance: Optional[float]
    available_balance: Optional[float]
    currency: str
    is_primary: bool
    is_active: bool
    is_emergency_fund_account: bool
    last_synced: Optional[datetime]
    balance_updated_at: Optional[datetime]

    class Config:
        from_attributes = True


class AccountUpdate(BaseModel):
    is_primary: Optional[bool] = None
    is_active: Optional[bool] = None
    reference_name: Optional[str] = None


class LinkedTransactionSummaryResponse(BaseModel):
    link_id: int
    transaction_id: int
    description: str
    amount: float
    link_amount: float
    category: Optional[str]
    transaction_date: Optional[datetime]
    link_type: Optional[str] = "offset"


class TransactionSplitResponse(BaseModel):
    id: Optional[int] = None
    amount: float
    category: str
    funded_by_manual_account_id: Optional[int] = None
    funded_by_investec_account_id: Optional[int] = None
    note: Optional[str] = None


class TransactionResponse(BaseModel):
    id: int
    account_id: int
    transaction_type: str
    transaction_category: Optional[str]
    status: str
    description: str
    amount: float
    transaction_date: datetime
    category: Optional[str]
    ai_category_confidence: Optional[float]
    user_corrected: bool
    hidden: bool = False
    funded_by_manual_account_id: Optional[int] = None
    funded_by_manual_account_name: Optional[str] = None
    funded_by_investec_account_id: Optional[int] = None
    funded_by_investec_account_name: Optional[str] = None
    funded_amount: Optional[float] = None
    budget_period_override: Optional[str] = None
    category_source: Optional[str] = None
    note: Optional[str] = None
    splits: List[TransactionSplitResponse] = []
    is_split: bool = False
    linked_credits: List[LinkedTransactionSummaryResponse] = []
    linked_debits: List[LinkedTransactionSummaryResponse] = []
    effective_amount: Optional[float] = None
    has_links: bool = False
    possible_duplicate_of_id: Optional[int] = None

    class Config:
        from_attributes = True


class TransactionLinkCreate(BaseModel):
    debit_transaction_id: Optional[int] = Field(None, description="Debit expense to offset")
    credit_transaction_id: Optional[int] = Field(None, description="Refund or reimbursement credit")
    amount: Optional[float] = Field(
        None,
        description="Amount of the credit to link. Defaults to whatever still fits on the credit and the expense.",
    )
    link_type: Optional[str] = Field(
        None,
        description="offset or pass_through. Inferred from the credit category when omitted.",
    )


class TransactionLinksResponse(BaseModel):
    links: List[LinkedTransactionSummaryResponse]


class TransactionUpdate(BaseModel):
    category: Optional[str] = Field(None, description="One of: salary, side_income, investment_income, reimbursements, other_income, groceries, household_home, dining_takeaways, shopping_clothing, travel_accommodation, entertainment, health_wellness, bills, subscriptions, transport, savings, loan_repayment, donations, irregular, refund, transfers, or empty string for uncategorized")
    hidden: Optional[bool] = Field(None, description="Set true to hide this transaction from budgets and listings, false to unhide. Omitted leaves the flag untouched.")
    funded_by_manual_account_id: Optional[int] = None
    funded_by_investec_account_id: Optional[int] = None
    funded_amount: Optional[float] = None
    budget_period_override: Optional[str] = None
    note: Optional[str] = None
    create_rule: Optional[bool] = None


RULE_TRANSACTION_TYPES = ("CREDIT", "DEBIT")


def _validate_rule_transaction_type(value: Optional[str]) -> None:
    if value is not None and value not in RULE_TRANSACTION_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid transaction_type. Must be one of: CREDIT, DEBIT (or null for any type)"
        )


def _validate_rule_account(db: Session, user_id: int, account_id: Optional[int]) -> None:
    if account_id is None:
        return
    account = (
        db.query(models.InvestecAccount)
        .filter(models.InvestecAccount.id == account_id, models.InvestecAccount.user_id == user_id)
        .first()
    )
    if not account:
        raise HTTPException(status_code=400, detail="account_id must be one of your Investec accounts")


def _validate_rule_amounts(amount_min: Optional[float], amount_max: Optional[float]) -> None:
    if amount_min is not None and amount_min < 0:
        raise HTTPException(status_code=400, detail="amount_min cannot be negative")
    if amount_max is not None and amount_max < 0:
        raise HTTPException(status_code=400, detail="amount_max cannot be negative")
    if amount_min is not None and amount_max is not None and amount_min > amount_max:
        raise HTTPException(status_code=400, detail="amount_min cannot be greater than amount_max")


class CategorizationRuleCreate(BaseModel):
    pattern: str
    category: str = Field(..., description="One of: salary, side_income, investment_income, reimbursements, other_income, groceries, household_home, dining_takeaways, shopping_clothing, travel_accommodation, entertainment, health_wellness, bills, subscriptions, transport, savings, loan_repayment, donations, irregular, refund, transfers")
    priority: int = Field(default=10, ge=0, le=100)
    transaction_type: Optional[str] = Field(None, description='None = any type, or "CREDIT" / "DEBIT"')
    account_id: Optional[int] = None
    amount_min: Optional[float] = None
    amount_max: Optional[float] = None


class CategorizationRuleUpdate(BaseModel):
    pattern: Optional[str] = None
    category: Optional[str] = None
    priority: Optional[int] = Field(None, ge=0, le=100)
    is_active: Optional[bool] = None
    transaction_type: Optional[str] = Field(None, description='None = any type, or "CREDIT" / "DEBIT". Explicit null clears the rule type; omitting the field leaves it untouched.')
    account_id: Optional[int] = None
    amount_min: Optional[float] = None
    amount_max: Optional[float] = None


class CategorizationRuleResponse(BaseModel):
    id: int
    pattern: str
    category: str
    priority: int
    is_active: bool
    usage_count: int
    created_from_correction: bool
    transaction_type: Optional[str] = None
    account_id: Optional[int] = None
    amount_min: Optional[float] = None
    amount_max: Optional[float] = None

    class Config:
        from_attributes = True


class ApplyRulesRequest(BaseModel):
    """Optional body for apply-to-existing to accept conflict resolutions."""
    accepted_conflict_ids: Optional[List[int]] = None
    # Per-transaction manual overrides: {transaction_id: category}. Lets the user
    # edit (rather than just accept) the proposed category during review. Use an
    # empty string to set a transaction back to uncategorized.
    category_overrides: Optional[Dict[int, str]] = None


class ConflictPreviewItem(BaseModel):
    """A transaction that would receive a different category from a rule."""
    id: int
    description: str
    amount: float
    transaction_date: datetime
    current_category: Optional[str]
    proposed_category: str
    rule_id: int
    rule_pattern: str


# =====================================================
# Credential Management
# =====================================================

@router.post("/credentials", status_code=status.HTTP_201_CREATED)
async def store_credentials(
    credentials: InvestecCredentials,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """
    Store encrypted Investec API credentials for user.

    Tests connection before storing.
    """
    # Test connection with provided credentials
    investec = InvestecService(
        credentials.client_id,
        credentials.client_secret,
        credentials.api_key
    )

    if not investec.test_connection():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid Investec credentials - connection test failed"
        )

    # Encrypt and store credentials
    current_user.investec_client_id = encrypt_api_key(credentials.client_id)
    current_user.investec_client_secret = encrypt_api_key(credentials.client_secret)
    current_user.investec_api_key = encrypt_api_key(credentials.api_key)
    current_user.has_investec_account = True

    db.commit()

    # Trigger immediate account sync
    try:
        _sync_user_accounts(db, current_user)
    except Exception as e:
        logger.exception("Account sync after credential storage failed: %s: %s", type(e).__name__, e)

    # Trigger immediate transaction sync for all newly created accounts
    try:
        from ..investec_sync import sync_investec_transactions
        sync_investec_transactions(db, user_id=current_user.id)
    except Exception as e:
        logger.exception("Transaction sync after credential storage failed: %s: %s", type(e).__name__, e)

    return {"message": "Credentials stored successfully"}


def _clean_credential(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


@router.patch("/credentials")
async def update_credentials(
    payload: InvestecCredentialUpdate,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db),
):
    """Replace stored Investec credentials after a successful connection test.

    Accounts, transactions, categorization rules, and the emergency-fund
    selection are left in place.
    """
    stored = {
        "client_id": current_user.investec_client_id,
        "client_secret": current_user.investec_client_secret,
        "api_key": current_user.investec_api_key,
    }
    if not all(stored.values()):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Investec credentials not configured",
        )

    changes = {
        field: cleaned
        for field, cleaned in (
            ("client_id", _clean_credential(payload.client_id)),
            ("client_secret", _clean_credential(payload.client_secret)),
            ("api_key", _clean_credential(payload.api_key)),
        )
        if cleaned is not None
    }
    if not changes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Enter a new credential value",
        )

    try:
        merged = {
            field: changes.get(field) or decrypt_api_key(stored[field])
            for field in stored
        }
    except Exception as e:
        logger.exception("Stored Investec credentials could not be read: %s: %s", type(e).__name__, e)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Stored Investec credentials could not be read",
        )

    investec = InvestecService(merged["client_id"], merged["client_secret"], merged["api_key"])
    if not investec.test_connection():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid Investec credentials - connection test failed",
        )

    column_for_field = {
        "client_id": "investec_client_id",
        "client_secret": "investec_client_secret",
        "api_key": "investec_api_key",
    }
    for field, value in changes.items():
        setattr(current_user, column_for_field[field], encrypt_api_key(value))

    db.commit()
    logger.info(
        "Investec credentials updated",
        extra={"user_id": current_user.id, "fields": sorted(changes)},
    )
    return {"message": "Credentials updated"}


@router.get("/credentials/status", response_model=CredentialsStatus)
async def get_credentials_status(
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """Check if user has stored Investec credentials."""
    has_creds = all([
        current_user.investec_client_id,
        current_user.investec_client_secret,
        current_user.investec_api_key
    ])

    # Get last sync time from most recent account sync
    last_synced = None
    if has_creds:
        last_account = db.query(models.InvestecAccount).filter(
            models.InvestecAccount.user_id == current_user.id
        ).order_by(models.InvestecAccount.last_synced.desc()).first()

        if last_account and last_account.last_synced:
            last_synced = last_account.last_synced

    return CredentialsStatus(
        is_connected=has_creds,
        last_synced=last_synced
    )


@router.delete("/credentials", status_code=status.HTTP_204_NO_CONTENT)
async def delete_credentials(
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """Remove Investec credentials and all associated data."""
    # Delete transactions first (they reference accounts via FK)
    db.query(models.BankTransaction).filter(
        models.BankTransaction.user_id == current_user.id
    ).delete()

    # Clear the emergency fund account reference BEFORE deleting accounts,
    # to avoid FK violation on users.emergency_fund_account_id
    current_user.emergency_fund_account_id = None
    db.flush()

    # Now safe to delete accounts
    db.query(models.InvestecAccount).filter(
        models.InvestecAccount.user_id == current_user.id
    ).delete()

    # Delete categorization rules
    db.query(models.CategorizationRule).filter(
        models.CategorizationRule.user_id == current_user.id
    ).delete()

    # Clear credentials
    current_user.investec_client_id = None
    current_user.investec_client_secret = None
    current_user.investec_api_key = None

    db.commit()

    logger.info("Investec data deleted", extra={"user_id": current_user.id})

    return None


# =====================================================
# Account Management
# =====================================================

@router.get("/accounts", response_model=List[AccountResponse])
async def list_accounts(
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """Get all connected Investec accounts for user."""
    accounts = db.query(models.InvestecAccount).filter(
        models.InvestecAccount.user_id == current_user.id
    ).all()

    return [
        {
            "id": account.id,
            "investec_account_id": account.investec_account_id,
            "account_number": account.account_number,
            "account_name": account.account_name,
            "reference_name": account.reference_name,
            "product_name": account.product_name,
            "current_balance": account.current_balance,
            "available_balance": account.available_balance,
            "currency": account.currency,
            "is_primary": account.is_primary,
            "is_active": account.is_active,
            "is_emergency_fund_account": account.id == current_user.emergency_fund_account_id,
            "last_synced": account.last_synced,
            "balance_updated_at": account.balance_updated_at,
        }
        for account in accounts
    ]


@router.post("/accounts/sync")
async def sync_accounts(
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """Trigger manual account sync."""
    if not all([current_user.investec_client_id, current_user.investec_client_secret, current_user.investec_api_key]):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Investec credentials not configured"
        )

    try:
        _sync_user_accounts(db, current_user)
        return {"message": "Account sync completed successfully"}
    except Exception as e:
        logger.exception("Manual account sync failed: %s: %s", type(e).__name__, e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Account sync failed: {str(e)}"
        )


@router.get("/reconcile")
def reconcile_account_transactions(
    account_id: int = Query(...),
    from_date: str = Query(...),
    to_date: str = Query(...),
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db),
):
    """Compare stored transactions with the live Investec feed. Writes nothing."""
    return reconcile_account(db, current_user, account_id, from_date, to_date)


@router.patch("/accounts/{account_id}", response_model=AccountResponse)
async def update_account(
    account_id: int,
    update: AccountUpdate,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """Update account settings (is_primary, is_active, reference_name)."""
    account = db.query(models.InvestecAccount).filter(
        models.InvestecAccount.id == account_id,
        models.InvestecAccount.user_id == current_user.id
    ).first()

    if not account:
        raise HTTPException(status_code=404, detail="Account not found")

    # If setting as primary, unset other primary accounts
    if update.is_primary:
        db.query(models.InvestecAccount).filter(
            models.InvestecAccount.user_id == current_user.id,
            models.InvestecAccount.id != account_id
        ).update({"is_primary": False})

    if update.is_primary is not None:
        account.is_primary = update.is_primary
    if update.is_active is not None:
        account.is_active = update.is_active
    if update.reference_name is not None:
        account.reference_name = update.reference_name

    db.commit()
    db.refresh(account)

    return {
        "id": account.id,
        "investec_account_id": account.investec_account_id,
        "account_number": account.account_number,
        "account_name": account.account_name,
        "reference_name": account.reference_name,
        "product_name": account.product_name,
        "current_balance": account.current_balance,
        "available_balance": account.available_balance,
        "currency": account.currency,
        "is_primary": account.is_primary,
        "is_active": account.is_active,
        "is_emergency_fund_account": account.id == current_user.emergency_fund_account_id,
        "last_synced": account.last_synced,
        "balance_updated_at": account.balance_updated_at,
    }


@router.post("/accounts/{account_id}/set-emergency-fund")
async def set_emergency_fund_account(
    account_id: int,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """Designate an account as the emergency fund account."""
    account = db.query(models.InvestecAccount).filter(
        models.InvestecAccount.id == account_id,
        models.InvestecAccount.user_id == current_user.id
    ).first()

    if not account:
        raise HTTPException(status_code=404, detail="Account not found")

    current_user.emergency_fund_account_id = account_id
    db.commit()

    return {"message": "Emergency fund account set successfully"}


# =====================================================
# Transaction Management
# =====================================================

def _linked_summary_to_response(summary) -> LinkedTransactionSummaryResponse:
    return LinkedTransactionSummaryResponse(
        link_id=summary.link_id,
        transaction_id=summary.transaction_id,
        description=summary.description,
        amount=summary.amount,
        link_amount=summary.link_amount,
        category=summary.category,
        transaction_date=summary.transaction_date,
        link_type=getattr(summary, "link_type", "offset"),
    )


def serialize_transaction(
    transaction: models.BankTransaction,
    links_by_debit: Optional[Dict[int, List[models.TransactionLink]]] = None,
    links_by_credit: Optional[Dict[int, List[models.TransactionLink]]] = None,
    splits: Optional[list] = None,
    funded_by_manual_account_name: Optional[str] = None,
    funded_by_investec_account_name: Optional[str] = None,
    hidden_duplicates: Optional[set] = None,
) -> TransactionResponse:
    linked_credits: List[LinkedTransactionSummaryResponse] = []
    linked_debits: List[LinkedTransactionSummaryResponse] = []
    effective_amount: Optional[float] = None

    if links_by_debit is not None and links_by_credit is not None:
        if transaction.transaction_type == "DEBIT":
            debit_links = links_by_debit.get(transaction.id, [])
            if debit_links:
                linked_credits = [
                    _linked_summary_to_response(summarize_linked_transaction(link, "credit"))
                    for link in debit_links
                ]
                effective_amount = effective_debit_amount(transaction, debit_links)
        elif transaction.transaction_type == "CREDIT":
            credit_links = links_by_credit.get(transaction.id, [])
            if credit_links:
                linked_debits = [
                    _linked_summary_to_response(summarize_linked_transaction(link, "debit"))
                    for link in credit_links
                ]
                linked_total = sum(link.amount for link in credit_links)
                effective_amount = max(0.0, abs(transaction.amount) - linked_total)

    has_links = bool(linked_credits or linked_debits)

    return TransactionResponse(
        id=transaction.id,
        account_id=transaction.account_id,
        transaction_type=transaction.transaction_type,
        transaction_category=transaction.transaction_category,
        status=transaction.status,
        description=transaction.description,
        amount=transaction.amount,
        transaction_date=transaction.transaction_date,
        category=transaction.category,
        ai_category_confidence=transaction.ai_category_confidence,
        user_corrected=transaction.user_corrected,
        hidden=transaction.hidden,
        funded_by_manual_account_id=getattr(transaction, "funded_by_manual_account_id", None),
        funded_by_manual_account_name=funded_by_manual_account_name,
        funded_by_investec_account_id=getattr(transaction, "funded_by_investec_account_id", None),
        funded_by_investec_account_name=funded_by_investec_account_name,
        funded_amount=getattr(transaction, "funded_amount", None),
        budget_period_override=getattr(transaction, "budget_period_override", None),
        category_source=getattr(transaction, "category_source", None),
        note=getattr(transaction, "note", None),
        splits=splits or [],
        is_split=bool(splits),
        linked_credits=linked_credits,
        linked_debits=linked_debits,
        effective_amount=effective_amount,
        has_links=has_links,
        possible_duplicate_of_id=open_duplicate_warning(transaction, hidden_duplicates or set()),
    )


def _build_link_indexes(links: List[models.TransactionLink]):
    links_by_debit: Dict[int, List[models.TransactionLink]] = {}
    links_by_credit: Dict[int, List[models.TransactionLink]] = {}
    for link in links:
        links_by_debit.setdefault(link.debit_transaction_id, []).append(link)
        links_by_credit.setdefault(link.credit_transaction_id, []).append(link)
    return links_by_debit, links_by_credit


def serialize_transactions(db: Session, user_id: int, transactions: List[models.BankTransaction]) -> List[TransactionResponse]:
    from ..transaction_splits import load_splits_by_transaction, serialize_split

    links = load_user_transaction_links(db, user_id)
    links_by_debit, link_by_credit = _build_link_indexes(links)
    splits_by_txn = load_splits_by_transaction(db, user_id)
    account_names = {
        account.id: account.name
        for account in db.query(models.ManualBankAccount).filter(models.ManualBankAccount.user_id == user_id).all()
    }
    from ..transaction_query import account_display_name

    investec_names = {
        account.id: account_display_name(account)
        for account in db.query(models.InvestecAccount).filter(models.InvestecAccount.user_id == user_id).all()
    }
    hidden_duplicates = hidden_duplicate_ids(db, transactions)
    return [
        serialize_transaction(
            txn,
            links_by_debit,
            link_by_credit,
            splits=[serialize_split(row) for row in splits_by_txn.get(txn.id, [])],
            funded_by_manual_account_name=account_names.get(getattr(txn, "funded_by_manual_account_id", None)),
            funded_by_investec_account_name=investec_names.get(getattr(txn, "funded_by_investec_account_id", None)),
            hidden_duplicates=hidden_duplicates,
        )
        for txn in transactions
    ]


@router.get("/transactions")
async def list_transactions(
    account_id: Optional[int] = None,
    category: Optional[List[str]] = Query(None, description="Filter by category (can pass multiple)"),
    from_date: Optional[str] = None,
    to_date: Optional[str] = None,
    search: Optional[str] = None,
    transaction_type: Optional[str] = None,
    include_hidden: bool = False,
    hidden_only: bool = False,
    include_pending: bool = False,
    status: Optional[str] = None,
    period_key: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """
    Get transactions with optional filters.

    Query params:
    - account_id: Filter by account
    - category: Filter by category (income, groceries, etc.) - can pass multiple
    - from_date: Start date (YYYY-MM-DD)
    - to_date: End date (YYYY-MM-DD)
    - search: Search in transaction description (case-insensitive)
    - transaction_type: CREDIT or DEBIT
    - include_hidden: Include transactions hidden via the external API (default False)
    - hidden_only: Return only hidden transactions
    - status: Filter by transaction status (e.g. PENDING, POSTED)
    - limit: Max results (default 50)
    - offset: Pagination offset
    """
    query = build_transactions_query(
        db,
        current_user.id,
        account_id=account_id,
        category=category,
        from_date=from_date,
        to_date=to_date,
        search=search,
        transaction_type=transaction_type,
        include_hidden=include_hidden or hidden_only,
        hidden_only=hidden_only,
        include_pending=include_pending,
        status=status,
    )

    if period_key:
        from ..budget_period import apply_period_overrides, load_transactions_overridden_into_period

        transactions = apply_period_overrides(
            query.all(),
            period_key,
            load_transactions_overridden_into_period(
                db, current_user.id, period_key, include_hidden=include_hidden or hidden_only
            ),
        )
        transactions.sort(
            key=lambda txn: (
                txn.transaction_date.isoformat() if txn.transaction_date else "",
                txn.id or 0,
            ),
            reverse=True,
        )
        period_count = len(transactions)
        transactions = transactions[offset:offset + limit]
    else:
        period_count = None
        transactions = query.limit(limit).offset(offset).all()
    hidden_count = count_hidden_transactions(
        db,
        current_user.id,
        account_id=account_id,
        category=category,
        from_date=from_date,
        to_date=to_date,
        search=search,
        transaction_type=transaction_type,
        status=status,
    )

    payload = {
        "transactions": serialize_transactions(db, current_user.id, transactions),
        "hidden_count": hidden_count,
    }
    if period_count is not None:
        payload["count"] = period_count
    return payload


@router.get("/transactions/export/pdf")
async def export_transactions_pdf(
    from_date: str = Query(..., description="Start date (YYYY-MM-DD)"),
    to_date: str = Query(..., description="End date (YYYY-MM-DD)"),
    account_ids: List[int] = Query(..., description="Account IDs to include (repeat param for multiple)"),
    include_transfers: bool = Query(False, description="Include transfers category in export"),
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db),
):
    """Export filtered bank transactions as a PDF (database only, no Investec API calls)."""
    if not account_ids:
        raise HTTPException(status_code=400, detail="At least one account must be selected")

    try:
        from_dt = parse_date_param(from_date, "from_date")
        to_dt = parse_date_param(to_date, "to_date")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if from_dt > to_dt:
        raise HTTPException(status_code=400, detail="from_date must be on or before to_date")

    accounts = get_user_accounts_for_export(db, current_user.id, account_ids)
    if not accounts:
        raise HTTPException(status_code=404, detail="One or more selected accounts were not found")

    account_name_by_id = {account.id: account_display_name(account) for account in accounts}
    selected_account_ids = [account.id for account in accounts]

    transactions = (
        build_transactions_query(
            db,
            current_user.id,
            account_ids=selected_account_ids,
            from_date=from_date,
            to_date=to_date,
            include_transfers=include_transfers,
        )
        .all()
    )

    rows = [
        ExportTransactionRow(
            transaction_date=txn.transaction_date,
            description=txn.description,
            amount=txn.amount,
            transaction_type=txn.transaction_type,
            category=txn.category,
            account_name=account_name_by_id.get(txn.account_id),
        )
        for txn in transactions
    ]

    budget_summary = build_budget_comparison(db, current_user.id, transactions)

    pdf_bytes = build_transactions_pdf(
        from_date=from_date,
        to_date=to_date,
        account_names=[account_display_name(account) for account in accounts],
        include_transfers=include_transfers,
        transactions=rows,
        budget_summary=budget_summary,
    )

    filename = f"transactions_{from_date}_to_{to_date}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/transactions/sync")
async def sync_transactions(
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """Trigger manual transaction sync for all accounts."""
    accounts = db.query(models.InvestecAccount).filter(
        models.InvestecAccount.user_id == current_user.id,
        models.InvestecAccount.is_active == True
    ).all()

    if not accounts:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No active accounts found"
        )

    synced_count = 0
    for account in accounts:
        try:
            _sync_account_transactions(db, account)
            synced_count += 1
        except Exception as e:
            logger.exception(
                "Transaction sync for account failed: %s: %s",
                type(e).__name__,
                e,
                extra={"account_id": account.id, "user_id": current_user.id},
            )

    return {
        "message": f"Transaction sync completed for {synced_count}/{len(accounts)} accounts"
    }


@router.post("/transactions/categorize-all-ai")
async def categorize_all_transactions_with_ai(
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """
    Categorize all uncategorized transactions using AI.
    Only processes transactions that haven't been manually corrected.
    """
    if not current_user.openrouter_api_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="OpenRouter API key not configured. Please add your API key in Settings."
        )

    # Get all uncategorized transactions that haven't been manually corrected
    transactions = db.query(models.BankTransaction).filter(
        models.BankTransaction.user_id == current_user.id,
        models.BankTransaction.category == None,
        models.BankTransaction.user_corrected == False,
        models.BankTransaction.status != "PENDING",
    ).all()

    if not transactions:
        return {
            "message": "No uncategorized transactions found",
            "total": 0,
            "categorized": 0,
            "failed": 0
        }

    # Initialize categorizer
    api_key = decrypt_api_key(current_user.openrouter_api_key)
    categorizer = TransactionCategorizer(api_key, db)

    categorized_count = 0
    failed_count = 0

    for txn in transactions:
        try:
            transaction_dict = {
                'description': txn.description or '',
                'amount': float(txn.amount) if txn.amount else 0.0,
                'type': txn.transaction_type or 'DEBIT'
            }

            categorization = categorizer.categorize_transaction(transaction_dict, current_user.id)

            if getattr(txn, "category_source", None) in ("rule", "user", "pending") or txn.user_corrected:
                continue
            txn.category = categorization['category']
            txn.ai_category_confidence = categorization['confidence']
            txn.category_source = "ai"
            categorized_count += 1

        except Exception as e:
            logger.exception(
                "Transaction categorization failed: %s: %s",
                type(e).__name__,
                e,
                extra={"transaction_id": txn.id, "user_id": current_user.id},
            )
            failed_count += 1
            continue

    db.flush()  # Ensure all changes are written before commit
    db.commit()

    logger.info(
        "Bulk categorization completed: %d/%d successful",
        categorized_count,
        len(transactions),
        extra={"user_id": current_user.id},
    )

    return {
        "message": "Bulk categorization completed",
        "total": len(transactions),
        "categorized": categorized_count,
        "failed": failed_count
    }


@router.post("/transactions/sync-historical")
async def sync_historical_transactions(
    request: HistoricalSyncRequest,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """
    Sync historical transactions for specified time period.
    Fetches transactions from the last N months for all active accounts.
    """
    # Get active accounts
    accounts = db.query(models.InvestecAccount).filter(
        models.InvestecAccount.user_id == current_user.id,
        models.InvestecAccount.is_active == True
    ).all()

    if not accounts:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No active accounts found"
        )

    # Call sync function with custom date range
    from ..investec_sync import sync_historical_transactions_for_user

    result = sync_historical_transactions_for_user(
        db,
        current_user,
        months=request.months
    )

    return {
        "message": "Historical sync completed",
        "months": request.months,
        "accounts_processed": result['accounts_processed'],
        "new_transactions": result['new_transactions'],
        "categorized": result['categorized']
    }


@router.get("/pending-transactions")
async def list_pending_transactions_web(
    include_dismissed: bool = False,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db),
):
    from ..pending_transactions import list_pending_annotations

    rows = list_pending_annotations(db, current_user.id, include_dismissed=include_dismissed)
    return {"pending": rows, "count": len(rows)}


@router.patch("/pending-transactions/{pending_key}")
async def patch_pending_transaction_web(
    pending_key: str,
    body: dict,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db),
):
    from ..pending_transactions import update_pending_annotation

    return update_pending_annotation(db, current_user.id, pending_key, body or {})


@router.post("/pending-transactions/{pending_key}/dismiss")
async def dismiss_pending_transaction_web(
    pending_key: str,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db),
):
    from ..pending_transactions import dismiss_pending

    return dismiss_pending(db, current_user.id, pending_key)


@router.post("/pending-transactions/{pending_key}/restore")
async def restore_pending_transaction_web(
    pending_key: str,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db),
):
    from ..pending_transactions import restore_pending

    return restore_pending(db, current_user.id, pending_key)


@router.get("/transactions/{transaction_id}/splits")
async def get_transaction_splits_web(
    transaction_id: int,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db),
):
    from ..transaction_splits import list_splits, serialize_split

    return {"splits": [serialize_split(row) for row in list_splits(db, current_user.id, transaction_id)]}


@router.put("/transactions/{transaction_id}/splits")
async def put_transaction_splits_web(
    transaction_id: int,
    body: dict,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db),
):
    from ..transaction_splits import replace_splits

    return {"splits": replace_splits(db, current_user.id, transaction_id, (body or {}).get("splits") or [])}


@router.get("/transactions/{transaction_id}", response_model=TransactionResponse)
async def get_transaction(
    transaction_id: int,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db),
):
    """Get a single transaction with link summaries and effective amount."""
    transaction = db.query(models.BankTransaction).filter(
        models.BankTransaction.id == transaction_id,
        models.BankTransaction.user_id == current_user.id,
    ).first()

    if not transaction:
        raise HTTPException(status_code=404, detail="Transaction not found")

    serialized = serialize_transactions(db, current_user.id, [transaction])
    return serialized[0]


@router.patch("/transactions/{transaction_id}", response_model=TransactionResponse)
async def update_transaction(
    transaction_id: int,
    update: TransactionUpdate,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """Update transaction category (user correction) and/or hidden flag.

    Only fields present in the request body are applied. When both are
    present, category is applied first, then hidden.
    """
    provided_fields = update.model_fields_set

    if "category" in provided_fields:
        set_transaction_category(
            db, current_user.id, transaction_id, update.category
        )

    if "hidden" in provided_fields:
        set_transaction_hidden(
            db, current_user.id, transaction_id, bool(update.hidden)
        )

    if (
        "funded_by_manual_account_id" in provided_fields
        or "funded_by_investec_account_id" in provided_fields
        or "funded_amount" in provided_fields
    ):
        existing = db.query(models.BankTransaction).filter(
            models.BankTransaction.id == transaction_id,
            models.BankTransaction.user_id == current_user.id,
        ).first()
        if not existing:
            raise HTTPException(status_code=404, detail="Transaction not found")
        manual_id = (
            update.funded_by_manual_account_id
            if "funded_by_manual_account_id" in provided_fields
            else getattr(existing, "funded_by_manual_account_id", None)
        )
        investec_id = (
            update.funded_by_investec_account_id
            if "funded_by_investec_account_id" in provided_fields
            else getattr(existing, "funded_by_investec_account_id", None)
        )
        if (
            "funded_by_manual_account_id" in provided_fields
            and "funded_by_investec_account_id" in provided_fields
            and update.funded_by_manual_account_id
            and update.funded_by_investec_account_id
        ):
            raise HTTPException(
                status_code=400,
                detail="Pass either funded_by_manual_account_id or funded_by_investec_account_id, not both",
            )
        if "funded_by_manual_account_id" in provided_fields and update.funded_by_manual_account_id:
            investec_id = None
        if "funded_by_investec_account_id" in provided_fields and update.funded_by_investec_account_id:
            manual_id = None
        set_transaction_funding(
            db,
            current_user.id,
            transaction_id,
            manual_id,
            update.funded_amount,
            investec_id,
        )

    if "budget_period_override" in provided_fields:
        txn = db.query(models.BankTransaction).filter(
            models.BankTransaction.id == transaction_id,
            models.BankTransaction.user_id == current_user.id,
        ).first()
        if txn:
            override = update.budget_period_override or None
            if override and (len(override) != 7 or override[4] != "-"):
                raise HTTPException(status_code=400, detail="budget_period_override must be YYYY-MM")
            txn.budget_period_override = override
            db.commit()

    if "note" in provided_fields:
        txn = db.query(models.BankTransaction).filter(
            models.BankTransaction.id == transaction_id,
            models.BankTransaction.user_id == current_user.id,
        ).first()
        if txn:
            txn.note = update.note or None
            db.commit()

    if update.create_rule and "category" in provided_fields:
        txn = db.query(models.BankTransaction).filter(
            models.BankTransaction.id == transaction_id,
            models.BankTransaction.user_id == current_user.id,
        ).first()
        if txn and txn.category:
            pattern = (txn.description or "")[:50]
            db.add(
                models.CategorizationRule(
                    user_id=current_user.id,
                    pattern=pattern,
                    category=txn.category,
                    priority=10,
                    created_from_correction=True,
                    transaction_type=txn.transaction_type,
                )
            )
            db.commit()

    if not (
        "category" in provided_fields
        or "hidden" in provided_fields
        or "funded_by_manual_account_id" in provided_fields
        or "funded_by_investec_account_id" in provided_fields
        or "funded_amount" in provided_fields
        or "budget_period_override" in provided_fields
        or "note" in provided_fields
        or "create_rule" in provided_fields
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide at least one of: category, hidden, funded_by_manual_account_id",
        )

    transaction = db.query(models.BankTransaction).filter(
        models.BankTransaction.id == transaction_id,
        models.BankTransaction.user_id == current_user.id
    ).first()

    serialized = serialize_transactions(db, current_user.id, [transaction])
    return serialized[0]


@router.delete("/transactions/{transaction_id}/duplicate-warning", response_model=TransactionResponse)
async def dismiss_duplicate_warning(
    transaction_id: int,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db),
):
    """Mark this row as a genuine transaction, not a second copy."""
    transaction = clear_duplicate_warning(db, current_user.id, transaction_id)
    return serialize_transactions(db, current_user.id, [transaction])[0]


@router.get("/transactions/{transaction_id}/links", response_model=TransactionLinksResponse)
async def list_transaction_links(
    transaction_id: int,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db),
):
    """List links where the transaction is either the debit or the credit."""
    txn = db.query(models.BankTransaction).filter(
        models.BankTransaction.id == transaction_id,
        models.BankTransaction.user_id == current_user.id,
    ).first()
    if not txn:
        raise HTTPException(status_code=404, detail="Transaction not found")

    links = get_links_for_transaction(db, current_user.id, transaction_id)
    summaries = []
    for link in links:
        role = "credit" if link.debit_transaction_id == transaction_id else "debit"
        summaries.append(_linked_summary_to_response(summarize_linked_transaction(link, role)))
    return TransactionLinksResponse(links=summaries)


@router.post("/transactions/{transaction_id}/links", response_model=LinkedTransactionSummaryResponse)
async def create_link_for_transaction(
    transaction_id: int,
    body: TransactionLinkCreate,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db),
):
    """Create a link between a debit expense and an offset credit."""
    txn = db.query(models.BankTransaction).filter(
        models.BankTransaction.id == transaction_id,
        models.BankTransaction.user_id == current_user.id,
    ).first()
    if not txn:
        raise HTTPException(status_code=404, detail="Transaction not found")

    if txn.transaction_type == "DEBIT":
        if not body.credit_transaction_id:
            raise HTTPException(status_code=400, detail="credit_transaction_id is required when linking from a debit")
        debit_id = transaction_id
        credit_id = body.credit_transaction_id
        summary_role = "credit"
    else:
        if not body.debit_transaction_id:
            raise HTTPException(status_code=400, detail="debit_transaction_id is required when linking from a credit")
        debit_id = body.debit_transaction_id
        credit_id = transaction_id
        summary_role = "debit"

    link = create_transaction_link(
        db,
        current_user.id,
        debit_transaction_id=debit_id,
        credit_transaction_id=credit_id,
        amount=body.amount,
        link_type=body.link_type,
    )
    fresh_links = get_links_for_transaction(db, current_user.id, transaction_id)
    created = next((l for l in fresh_links if l.id == link.id), None)
    if not created:
        raise HTTPException(status_code=500, detail="Link created but could not be loaded")
    return _linked_summary_to_response(summarize_linked_transaction(created, summary_role))


@router.delete("/transaction-links/{link_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_transaction_link(
    link_id: int,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db),
):
    """Remove a transaction link."""
    delete_transaction_link(db, current_user.id, link_id)
    return None


@router.delete("/transactions/{transaction_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_transaction(
    transaction_id: int,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """Delete a bank transaction."""
    transaction = db.query(models.BankTransaction).filter(
        models.BankTransaction.id == transaction_id,
        models.BankTransaction.user_id == current_user.id
    ).first()

    if not transaction:
        raise HTTPException(status_code=404, detail="Transaction not found")

    db.delete(transaction)
    db.commit()

    return None


@router.post("/transactions/{transaction_id}/categorize-ai")
async def categorize_transaction_with_ai(
    transaction_id: int,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """Categorize a single transaction using AI."""
    transaction = db.query(models.BankTransaction).filter(
        models.BankTransaction.id == transaction_id,
        models.BankTransaction.user_id == current_user.id
    ).first()

    if not transaction:
        raise HTTPException(status_code=404, detail="Transaction not found")

    if transaction.user_corrected or getattr(transaction, "category_source", None) in ("rule", "user", "pending"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This category was set by a rule, the user, or a pending pre-assignment and cannot be overwritten by AI",
        )

    if not current_user.openrouter_api_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="OpenRouter API key not configured. Please add your API key in Settings."
        )

    # Categorize using AI
    try:
        api_key = decrypt_api_key(current_user.openrouter_api_key)
        categorizer = TransactionCategorizer(api_key, db)

        transaction_dict = {
            'description': transaction.description or '',
            'amount': float(transaction.amount) if transaction.amount else 0.0,
            'type': transaction.transaction_type or 'DEBIT'
        }

        categorization = categorizer.categorize_transaction(transaction_dict, current_user.id)

        # Update transaction (but don't mark as user_corrected since it's AI)
        transaction.category = categorization['category']
        transaction.ai_category_confidence = categorization['confidence']
        transaction.category_source = "ai"
        # Note: We intentionally DON'T set user_corrected=True here
        # This allows users to apply rules later if they want

        db.flush()  # Ensure changes are written before commit
        db.commit()
        db.refresh(transaction)

        logger.info(
            "Transaction categorized: %s",
            categorization['category'],
            extra={
                "transaction_id": transaction_id,
                "user_id": current_user.id,
                "description_preview": redact_description(transaction.description),
            },
        )

        return {
            "message": "Transaction categorized successfully",
            "id": transaction.id,
            "category": transaction.category,
            "confidence": transaction.ai_category_confidence,
            "user_corrected": transaction.user_corrected
        }
    except Exception as e:
        logger.exception(
            "Transaction categorization failed: %s: %s",
            type(e).__name__,
            e,
            extra={"transaction_id": transaction_id, "user_id": current_user.id},
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"AI categorization failed: {str(e) or 'Unknown error'}"
        )


@router.post("/transactions/{transaction_id}/create-rule")
async def create_rule_from_transaction(
    transaction_id: int,
    pattern: Optional[str] = None,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """Create a categorization rule from a transaction."""
    transaction = db.query(models.BankTransaction).filter(
        models.BankTransaction.id == transaction_id,
        models.BankTransaction.user_id == current_user.id
    ).first()

    if not transaction:
        raise HTTPException(status_code=404, detail="Transaction not found")

    if not transaction.category:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Transaction must have a category before creating a rule"
        )

    # Use transaction categorizer to create rule
    if current_user.openrouter_api_key:
        api_key = decrypt_api_key(current_user.openrouter_api_key)
        categorizer = TransactionCategorizer(api_key, db)
        rule = categorizer.create_rule_from_transaction(transaction, pattern)
        return {"message": "Rule created successfully", "rule_id": rule.id}
    else:
        # Create rule manually without categorizer
        if not pattern:
            pattern = transaction.description[:50]

        rule = models.CategorizationRule(
            user_id=current_user.id,
            pattern=pattern,
            category=transaction.category,
            priority=10,
            created_from_correction=True
        )

        db.add(rule)
        db.commit()

        return {"message": "Rule created successfully", "rule_id": rule.id}


# =====================================================
# Categorization Rules
# =====================================================

@router.get("/rules", response_model=List[CategorizationRuleResponse])
async def list_rules(
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """Get all categorization rules for user."""
    rules = db.query(models.CategorizationRule).filter(
        models.CategorizationRule.user_id == current_user.id
    ).order_by(models.CategorizationRule.priority.desc()).all()

    return rules


@router.post("/rules", response_model=CategorizationRuleResponse, status_code=status.HTTP_201_CREATED)
async def create_rule(
    rule: CategorizationRuleCreate,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """Create a new categorization rule."""
    # Validate category
    valid_categories = VALID_TRANSACTION_CATEGORIES
    if rule.category not in valid_categories:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid category. Must be one of: {', '.join(valid_categories)}"
        )
    _validate_rule_transaction_type(rule.transaction_type)
    from ..rule_matching import validate_rule_pattern
    validate_rule_pattern(rule.pattern)
    _validate_rule_account(db, current_user.id, rule.account_id)
    _validate_rule_amounts(rule.amount_min, rule.amount_max)

    new_rule = models.CategorizationRule(
        user_id=current_user.id,
        pattern=rule.pattern,
        category=rule.category,
        priority=rule.priority,
        transaction_type=rule.transaction_type,
        account_id=rule.account_id,
        amount_min=rule.amount_min,
        amount_max=rule.amount_max,
    )

    db.add(new_rule)
    db.commit()
    db.refresh(new_rule)

    return new_rule


@router.patch("/rules/{rule_id}", response_model=CategorizationRuleResponse)
async def update_rule(
    rule_id: int,
    update: CategorizationRuleUpdate,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """Update a categorization rule."""
    rule = db.query(models.CategorizationRule).filter(
        models.CategorizationRule.id == rule_id,
        models.CategorizationRule.user_id == current_user.id
    ).first()

    if not rule:
        raise HTTPException(status_code=404, detail="Rule not found")

    if update.pattern is not None:
        rule.pattern = update.pattern
    if update.category is not None:
        rule.category = update.category
    if update.priority is not None:
        rule.priority = update.priority
    if update.is_active is not None:
        rule.is_active = update.is_active
    if "transaction_type" in update.model_fields_set:
        _validate_rule_transaction_type(update.transaction_type)
        rule.transaction_type = update.transaction_type
    if "account_id" in update.model_fields_set:
        _validate_rule_account(db, current_user.id, update.account_id)
        rule.account_id = update.account_id
    if "amount_min" in update.model_fields_set or "amount_max" in update.model_fields_set:
        amount_min = update.amount_min if "amount_min" in update.model_fields_set else rule.amount_min
        amount_max = update.amount_max if "amount_max" in update.model_fields_set else rule.amount_max
        _validate_rule_amounts(amount_min, amount_max)
        if "amount_min" in update.model_fields_set:
            rule.amount_min = update.amount_min
        if "amount_max" in update.model_fields_set:
            rule.amount_max = update.amount_max

    db.commit()
    db.refresh(rule)

    return rule


@router.delete("/rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_rule(
    rule_id: int,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """Delete a categorization rule."""
    rule = db.query(models.CategorizationRule).filter(
        models.CategorizationRule.id == rule_id,
        models.CategorizationRule.user_id == current_user.id
    ).first()

    if not rule:
        raise HTTPException(status_code=404, detail="Rule not found")

    db.delete(rule)
    db.commit()

    return None


@router.get("/rules/apply-to-existing/preview")
async def preview_apply_rules_to_all(
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """
    Preview what would happen when applying rules to all transactions.
    Returns uncategorized count and conflicts (already-categorized transactions
    that would receive a different category from a rule).
    Includes manually re-categorized transactions (user_corrected) in conflict detection.
    No database writes.
    """
    rules = db.query(models.CategorizationRule).filter(
        models.CategorizationRule.user_id == current_user.id,
        models.CategorizationRule.is_active == True
    ).order_by(models.CategorizationRule.priority.desc()).all()
    valid_rules = [rule for rule in rules if is_valid_category(rule.category)]

    # Uncategorized: only non-user-corrected (we won't overwrite explicit "leave uncategorized")
    uncategorized_txns = db.query(models.BankTransaction).filter(
        models.BankTransaction.user_id == current_user.id,
        models.BankTransaction.user_corrected == False,
        models.BankTransaction.category == None
    ).all()

    # All categorized transactions (including user_corrected) for conflict detection
    categorized_txns = db.query(models.BankTransaction).filter(
        models.BankTransaction.user_id == current_user.id,
        models.BankTransaction.category.isnot(None)
    ).all()

    uncategorized_count = 0
    for txn in uncategorized_txns:
        if get_matching_rule(
            txn.description,
            txn.transaction_type,
            valid_rules,
            amount=txn.amount,
            account_id=txn.account_id,
        ):
            uncategorized_count += 1

    conflicts: List[ConflictPreviewItem] = []
    for txn in categorized_txns:
        rule = get_matching_rule(
            txn.description,
            txn.transaction_type,
            valid_rules,
            amount=txn.amount,
            account_id=txn.account_id,
        )
        if not rule:
            continue
        proposed_category = rule.category
        if txn.category != proposed_category:
            conflicts.append(ConflictPreviewItem(
                id=txn.id,
                description=txn.description,
                amount=txn.amount,
                transaction_date=txn.transaction_date,
                current_category=txn.category,
                proposed_category=proposed_category,
                rule_id=rule.id,
                rule_pattern=rule.pattern
            ))

    return {
        "uncategorized_count": uncategorized_count,
        "conflicts": [c.model_dump() for c in conflicts]
    }


@router.post("/rules/{rule_id}/apply-to-existing")
async def apply_single_rule_to_existing_transactions(
    rule_id: int,
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """
    Apply a single rule to existing transactions.
    Only affects transactions that haven't been manually corrected.
    """
    rule = db.query(models.CategorizationRule).filter(
        models.CategorizationRule.id == rule_id,
        models.CategorizationRule.user_id == current_user.id
    ).first()

    if not rule:
        raise HTTPException(status_code=404, detail="Rule not found")

    transactions = db.query(models.BankTransaction).filter(
        models.BankTransaction.user_id == current_user.id,
        models.BankTransaction.user_corrected == False
    ).all()

    categorized_count = 0
    if is_valid_category(rule.category):
        for txn in transactions:
            if not rule_applies_to_type(rule, txn.transaction_type):
                continue
            if matches_rule_pattern(txn.description, rule.pattern):
                txn.category = rule.category
                txn.ai_category_confidence = 1.0
                rule.usage_count += 1
                categorized_count += 1

    db.commit()

    return {
        "message": "Rule applied successfully",
        "total": len(transactions),
        "categorized": categorized_count,
    }


@router.post("/rules/apply-to-existing")
async def apply_rules_to_existing_transactions(
    request: Optional[ApplyRulesRequest] = Body(default=None),
    current_user: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db)
):
    """
    Re-categorize uncategorized transactions using current active rules.
    Optionally apply accepted conflict resolutions (transactions that were
    already categorized but user accepted the rule's proposed category).
    """
    accepted_conflict_ids = (request.accepted_conflict_ids if request else None) or []
    category_overrides = (request.category_overrides if request else None) or {}

    # Load active rules (sorted by priority)
    rules = db.query(models.CategorizationRule).filter(
        models.CategorizationRule.user_id == current_user.id,
        models.CategorizationRule.is_active == True
    ).order_by(models.CategorizationRule.priority.desc()).all()
    valid_rules = [rule for rule in rules if is_valid_category(rule.category)]

    # 1. Apply to uncategorized transactions
    uncategorized_txns = db.query(models.BankTransaction).filter(
        models.BankTransaction.user_id == current_user.id,
        models.BankTransaction.user_corrected == False,
        models.BankTransaction.category == None
    ).all()

    categorized_count = 0
    for txn in uncategorized_txns:
        rule = get_matching_rule(
            txn.description,
            txn.transaction_type,
            valid_rules,
            amount=txn.amount,
            account_id=txn.account_id,
        )
        if rule is not None:
            txn.category = rule.category
            txn.ai_category_confidence = 1.0
            rule.usage_count += 1
            categorized_count += 1

    # 2. Apply accepted conflict resolutions (include user_corrected - user explicitly accepted)
    conflicts_resolved = 0
    if accepted_conflict_ids:
        accepted_set = set(accepted_conflict_ids)
        conflict_txns = db.query(models.BankTransaction).filter(
            models.BankTransaction.user_id == current_user.id,
            models.BankTransaction.id.in_(accepted_set)
        ).all()

        for txn in conflict_txns:
            rule = get_matching_rule(
                txn.description,
                txn.transaction_type,
                valid_rules,
                amount=txn.amount,
                account_id=txn.account_id,
            )
            if rule:
                txn.category = rule.category
                txn.ai_category_confidence = 1.0
                rule.usage_count += 1
                conflicts_resolved += 1

    # 3. Apply per-transaction manual overrides (user edited the category during review)
    overrides_applied = 0
    if category_overrides:
        override_ids = set(category_overrides.keys())
        override_txns = db.query(models.BankTransaction).filter(
            models.BankTransaction.user_id == current_user.id,
            models.BankTransaction.id.in_(override_ids)
        ).all()

        for txn in override_txns:
            new_category = category_overrides.get(txn.id)
            if new_category == "" or new_category is None:
                txn.category = None
            elif new_category in VALID_TRANSACTION_CATEGORIES:
                txn.category = new_category
            else:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Invalid category '{new_category}'. Must be one of: {', '.join(VALID_TRANSACTION_CATEGORIES)} or empty for uncategorized"
                )
            txn.user_corrected = True
            overrides_applied += 1

    db.commit()

    return {
        "message": "Rules applied successfully",
        "total": len(uncategorized_txns),
        "categorized": categorized_count,
        "uncategorized": len(uncategorized_txns) - categorized_count,
        "conflicts_resolved": conflicts_resolved,
        "overrides_applied": overrides_applied
    }
