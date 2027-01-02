"""External (Grok bot) manual bank account endpoints.

Read-only GETs work with read-only keys; create/update require the
full-access key. Router pattern mirrors routers/external_budget.py.

Deliberately excludes DELETE — external consumers must not be able to
remove the user's manual accounts.
"""
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import auth, database, models
from ..account_types import SAVINGS, account_type, validated
from ..utils import get_sast_now

router = APIRouter(prefix="/external/manual-accounts", tags=["external"])

_DOCS_CANDIDATES = (
    Path(__file__).resolve().parents[2] / "docs" / "external-manual-accounts-api.md",
    Path(__file__).resolve().parents[3] / "docs" / "external-manual-accounts-api.md",
)


@router.get("/docs", response_class=PlainTextResponse)
async def get_external_manual_accounts_docs():
    """Markdown documentation for the external manual accounts API."""
    for path in _DOCS_CANDIDATES:
        if path.is_file():
            return PlainTextResponse(
                path.read_text(encoding="utf-8"),
                media_type="text/markdown; charset=utf-8",
            )
    raise HTTPException(status_code=404, detail="External manual accounts API documentation not found")


def _serialize(account: models.ManualBankAccount) -> dict:
    return {
        "id": account.id,
        "name": account.name,
        "balance": account.balance or 0,
        "is_emergency_savings": account.is_emergency_savings or False,
        "account_type": account_type(account),
        "is_archived": bool(getattr(account, "is_archived", False)),
        "archived_at": account.archived_at.isoformat() + "Z" if getattr(account, "archived_at", None) else None,
        "created_at": account.created_at.isoformat() + "Z" if account.created_at else None,
        "updated_at": account.updated_at.isoformat() + "Z" if account.updated_at else None,
    }


class ExternalManualAccountCreate(BaseModel):
    name: str
    balance: float = 0
    is_emergency_savings: bool = False
    account_type: str | None = None


class ExternalManualAccountUpdate(BaseModel):
    balance: float | None = None
    account_type: str | None = None
    is_emergency_savings: bool | None = None


@router.get("")
async def list_external_manual_accounts(
    include_archived: bool = Query(False),
    current_user: models.User = Depends(auth.get_user_from_external_api_key),
    db: Session = Depends(database.get_db),
):
    """List all manual bank accounts for the key's owner."""
    filters = [models.ManualBankAccount.user_id == current_user.id]
    if not include_archived:
        filters.append(models.ManualBankAccount.is_archived.isnot(True))
    accounts = db.query(models.ManualBankAccount).filter(*filters).all()
    return {"count": len(accounts), "accounts": [_serialize(a) for a in accounts]}


@router.get("/{account_id}")
async def get_external_manual_account(
    account_id: int,
    current_user: models.User = Depends(auth.get_user_from_external_api_key),
    db: Session = Depends(database.get_db),
):
    """Get a single manual bank account by id."""
    account = (
        db.query(models.ManualBankAccount)
        .filter(
            models.ManualBankAccount.id == account_id,
            models.ManualBankAccount.user_id == current_user.id,
        )
        .first()
    )
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")
    return _serialize(account)


@router.post("")
async def create_external_manual_account(
    data: ExternalManualAccountCreate,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    """Create a new manual bank account."""
    account = models.ManualBankAccount(
        user_id=current_user.id,
        name=data.name,
        balance=data.balance,
        is_emergency_savings=data.is_emergency_savings,
        account_type=validated(data.account_type) if data.account_type else None,
    )
    db.add(account)
    db.commit()
    db.refresh(account)
    return _serialize(account)


@router.patch("/{account_id}")
async def update_external_manual_account(
    account_id: int,
    data: ExternalManualAccountUpdate,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    """Update a manual bank account's balance or type."""
    account = (
        db.query(models.ManualBankAccount)
        .filter(
            models.ManualBankAccount.id == account_id,
            models.ManualBankAccount.user_id == current_user.id,
        )
        .first()
    )
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")

    if data.balance is None and data.account_type is None and data.is_emergency_savings is None:
        raise HTTPException(status_code=400, detail="Provide balance, account_type or is_emergency_savings")
    if data.account_type is not None:
        account.account_type = validated(data.account_type)
    if data.is_emergency_savings is not None:
        account.is_emergency_savings = data.is_emergency_savings
    if data.balance is not None:
        account.balance = data.balance
    if account.is_emergency_savings and account_type(account) != SAVINGS:
        raise HTTPException(
            status_code=400,
            detail="Emergency fund must be a savings account. Choose Savings or Emergency fund.",
        )

    db.commit()
    db.refresh(account)
    return _serialize(account)


@router.post("/{account_id}/archive")
async def archive_external_manual_account(
    account_id: int,
    force: bool = Query(False),
    zero_balance: bool = Query(False),
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    account = (
        db.query(models.ManualBankAccount)
        .filter(
            models.ManualBankAccount.id == account_id,
            models.ManualBankAccount.user_id == current_user.id,
        )
        .first()
    )
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")
    if abs(account.balance or 0) > 0.009 and not (force or zero_balance):
        raise HTTPException(status_code=400, detail="Archive requires a zero balance unless force=true")
    if zero_balance:
        account.balance = 0
    account.is_archived = True
    account.archived_at = get_sast_now()
    db.commit()
    db.refresh(account)
    return _serialize(account)


@router.post("/{account_id}/unarchive")
async def unarchive_external_manual_account(
    account_id: int,
    current_user: models.User = Depends(auth.get_user_from_external_api_key_write),
    db: Session = Depends(database.get_db),
):
    account = (
        db.query(models.ManualBankAccount)
        .filter(
            models.ManualBankAccount.id == account_id,
            models.ManualBankAccount.user_id == current_user.id,
        )
        .first()
    )
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")
    account.is_archived = False
    account.archived_at = None
    db.commit()
    db.refresh(account)
    return _serialize(account)
