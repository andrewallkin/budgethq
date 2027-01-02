"""Atomic Investec account setting updates for UI and external API."""

from fastapi import HTTPException

from . import models
from .account_types import SAVINGS, account_type, check_primary_type, set_investec_account_type


def _clear_emergency_if_needed(user: models.User, account: models.InvestecAccount, new_type: str | None) -> None:
    if new_type is None:
        return
    if new_type != SAVINGS and user.emergency_fund_account_id == account.id:
        user.emergency_fund_account_id = None


def set_emergency_fund_account(db, user: models.User, account: models.InvestecAccount, enabled: bool) -> None:
    if enabled:
        if account_type(account) != SAVINGS:
            raise HTTPException(
                status_code=400,
                detail="Emergency fund must be a savings account. Choose Savings or Emergency fund.",
            )
        user.emergency_fund_account_id = account.id
    elif user.emergency_fund_account_id == account.id:
        user.emergency_fund_account_id = None


def patch_investec_account(
    db,
    user: models.User,
    account: models.InvestecAccount,
    *,
    is_primary=None,
    is_active=None,
    reference_name=None,
    account_type_value=None,
    is_emergency_fund_account=None,
) -> models.InvestecAccount:
    if is_primary:
        check_primary_type(account_type_value or account.account_type)

    if is_primary:
        db.query(models.InvestecAccount).filter(
            models.InvestecAccount.user_id == user.id,
            models.InvestecAccount.id != account.id,
        ).update({"is_primary": False})

    if is_primary is not None:
        account.is_primary = is_primary
    if account_type_value is not None:
        set_investec_account_type(db, user, account, account_type_value)
        _clear_emergency_if_needed(user, account, account_type(account))
    if is_active is not None:
        account.is_active = is_active
    if reference_name is not None:
        account.reference_name = reference_name
    if is_emergency_fund_account is not None:
        set_emergency_fund_account(db, user, account, bool(is_emergency_fund_account))

    db.commit()
    db.refresh(account)
    return account