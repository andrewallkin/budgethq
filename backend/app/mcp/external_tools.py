from __future__ import annotations

import asyncio
import base64
import inspect
from collections.abc import Callable
from typing import Any, Literal

import json

from fastapi import HTTPException
from fastapi import status as http_status
from fastapi.responses import JSONResponse, Response
from fastmcp import FastMCP

from app.database import SessionLocal
from app.mcp.auth import McpAuthError, require_mcp_user
from app.routers import (
    external,
    external_budget,
    external_investec,
    external_investments,
    external_manual_accounts,
)
from app.routers.external_budget import ExternalLinkCreate
from app.routers.external_investments import (
    ExternalAddTickerRequest,
    ExternalHoldingCreate,
    ExternalRebalanceRequest,
    ExternalTransactionCreate,
)
from app.routers.etf import ETFHoldingUpdate
from app.routers.investments import InvestmentCreateRequest, InvestmentUpdateRequest
from app.routers.portfolio_cash import CashAdjustRequest, CashAmountRequest
from app.routers.tfsa import TFSAContributionData

READ_ONLY = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "openWorldHint": False,
    "idempotentHint": True,
}
WRITE = {
    "readOnlyHint": False,
    "destructiveHint": False,
    "openWorldHint": False,
    "idempotentHint": False,
}
PATCH = {
    "readOnlyHint": False,
    "destructiveHint": False,
    "openWorldHint": False,
    "idempotentHint": True,
}
DELETE = {
    "readOnlyHint": False,
    "destructiveHint": True,
    "openWorldHint": False,
    "idempotentHint": True,
}

_HTTP_ERROR_CODES = {
    http_status.HTTP_401_UNAUTHORIZED: "unauthorized",
    http_status.HTTP_403_FORBIDDEN: "forbidden",
    http_status.HTTP_400_BAD_REQUEST: "bad_request",
    http_status.HTTP_404_NOT_FOUND: "not_found",
    http_status.HTTP_409_CONFLICT: "conflict",
}


def _run_route(operation: Callable[..., Any], **kwargs: Any) -> Any:
    if asyncio.iscoroutinefunction(operation):
        return asyncio.run(operation(**kwargs))
    return operation(**kwargs)


_OPTIONAL_PARAM_MARKERS = {"Query", "Header", "Cookie"}
_MISSING = object()


def _is_unresolved_query_depends(default: Any) -> bool:
    """True when a route default is still the FastAPI marker for the query-string dependency."""
    dependency = getattr(default, "dependency", None)
    return getattr(dependency, "__name__", "") == "_query_from_request"


def _optional_param_default(default: Any) -> Any:
    """Concrete value for an optional Query/Header/Cookie marker, or _MISSING when required."""
    if type(default).__name__ not in _OPTIONAL_PARAM_MARKERS:
        return _MISSING
    inner = getattr(default, "default", _MISSING)
    if inner is _MISSING or inner is Ellipsis:
        return _MISSING
    if type(inner).__name__ in {"PydanticUndefinedType", "UndefinedType", "RequiredParam"}:
        return _MISSING
    return inner


def _route_kwargs(operation: Callable[..., Any], *, user: Any, db: Any, extra: dict[str, Any]) -> dict[str, Any]:
    """Pass db and current_user only when the route function declares them.

    Route functions are called directly, so an omitted query argument would
    otherwise stay as the FastAPI ``Depends`` marker and be forwarded to Investec.
    """
    params = inspect.signature(operation).parameters
    accepts_any = any(param.kind == inspect.Parameter.VAR_KEYWORD for param in params.values())
    kwargs = dict(extra)
    if accepts_any or "db" in params:
        kwargs["db"] = db
    if accepts_any or "current_user" in params:
        kwargs["current_user"] = user
    for name, param in params.items():
        if name in kwargs:
            continue
        if _is_unresolved_query_depends(param.default):
            kwargs[name] = {}
            continue
        resolved = _optional_param_default(param.default)
        if resolved is not _MISSING:
            kwargs[name] = resolved
    return kwargs


def invoke_external(operation: Callable[..., Any], **kwargs: Any) -> dict:
    """Call one external API route function and return its JSON body."""
    try:
        user = require_mcp_user()
        with SessionLocal() as db:
            result = _run_route(operation, **_route_kwargs(operation, user=user, db=db, extra=kwargs))
    except McpAuthError as exc:
        return {"error": {"code": "unauthorized", "message": str(exc)}}
    except HTTPException as exc:
        code = _HTTP_ERROR_CODES.get(exc.status_code, "error")
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        return {"error": {"code": code, "message": detail}}
    if result is None:
        return {}
    if isinstance(result, JSONResponse):
        body = result.body
        if not body:
            return {}
        return json.loads(body)
    if isinstance(result, Response):
        return _file_payload(result)
    return result


def _file_payload(response: Response) -> dict:
    """A download, such as the PDF, as JSON."""
    disposition = response.headers.get("content-disposition", "")
    return {
        "filename": disposition.partition('filename="')[2].rstrip('"') or None,
        "content_type": response.media_type,
        "content_base64": base64.b64encode(response.body).decode("ascii"),
    }


def _given(**fields: Any) -> dict[str, Any]:
    """Only the fields the caller sent, so the rest stay unchanged."""
    return {name: value for name, value in fields.items() if value is not None}


def investments_summary(portfolio_id: int | None = None, slug: str | None = None) -> dict:
    """Same payload as GET /api/external/investments/summary."""
    return invoke_external(
        external.get_external_investments_summary,
        portfolio_id=portfolio_id,
        slug=slug,
    )


def investments_composition(
    since: str | None = None,
    portfolio_id: int | None = None,
    slug: str | None = None,
) -> dict:
    """Same payload as GET /api/external/investments/composition."""
    return invoke_external(
        external.get_external_investments_composition,
        since=since,
        portfolio_id=portfolio_id,
        slug=slug,
    )


def categories() -> dict:
    """Same payload as GET /api/external/categories."""
    return invoke_external(external_budget.get_external_categories)


def budget_summary() -> dict:
    """Same payload as GET /api/external/budget/summary."""
    return invoke_external(external_budget.get_external_budget_summary)


def budget_comparison(period: str | None = None) -> dict:
    """Same payload as GET /api/external/budget/comparison."""
    return invoke_external(external_budget.get_external_budget_comparison, period=period)


def list_transactions(
    from_date: str | None = None,
    to_date: str | None = None,
    category: list[str] | None = None,
    transaction_type: str | None = None,
    status: str | None = None,
    search: str | None = None,
    account_id: int | None = None,
    account_ids: list[int] | None = None,
    include_transfers: bool | None = None,
    include_hidden: bool = False,
    hidden_only: bool = False,
    hidden_unreviewed_only: bool = False,
    include_pending: bool = False,
    waiting_for_cover: bool | None = None,
    limit: int = 100,
    offset: int = 0,
) -> dict:
    """Same payload as GET /api/external/transactions.

    Leave include_transfers out to let BudgetHQ decide from the other filters.
    waiting_for_cover=true lists only debits kept out of Spent until they are covered.
    """
    return invoke_external(
        external_budget.get_external_transactions,
        from_date=from_date,
        to_date=to_date,
        category=category,
        transaction_type=transaction_type,
        status=status,
        search=search,
        account_id=account_id,
        account_ids=account_ids,
        include_transfers=include_transfers,
        include_hidden=include_hidden,
        hidden_only=hidden_only,
        hidden_unreviewed_only=hidden_unreviewed_only,
        include_pending=include_pending,
        waiting_for_cover=waiting_for_cover,
        limit=limit,
        offset=offset,
    )


def get_transaction(transaction_id: int) -> dict:
    """Same payload as GET /api/external/transactions/{transaction_id}."""
    return invoke_external(external_budget.get_external_transaction, transaction_id=transaction_id)


def patch_transactions_categories(updates: list[dict]) -> dict:
    """Same payload as PATCH /api/external/transactions/categories."""
    return invoke_external(external_budget.patch_external_transaction_categories, body={"updates": updates})


def patch_transaction_category(transaction_id: int, category: str) -> dict:
    """Same payload as PATCH /api/external/transactions/{transaction_id}/category."""
    return invoke_external(
        external_budget.patch_external_transaction_category,
        transaction_id=transaction_id,
        body={"category": category},
    )


def patch_transaction_hidden(transaction_id: int, hidden: bool) -> dict:
    """Same payload as PATCH /api/external/transactions/{transaction_id}/hidden."""
    return invoke_external(
        external_budget.patch_external_transaction_hidden,
        transaction_id=transaction_id,
        body={"hidden": hidden},
    )


def patch_transaction_note(transaction_id: int, note: str | None) -> dict:
    """Same payload as PATCH /api/external/transactions/{transaction_id}/note."""
    return invoke_external(
        external_budget.patch_external_transaction_note,
        transaction_id=transaction_id,
        body={"note": note},
    )


def patch_transaction_notes(updates: list[dict]) -> dict:
    """Same payload as PATCH /api/external/transactions/notes."""
    return invoke_external(external_budget.patch_external_transaction_notes, body={"updates": updates})


def review_hidden_transactions(action: str, transaction_ids: list[int] | None = None) -> dict:
    """Same payload as POST /api/external/transactions/hidden/review."""
    body: dict[str, Any] = {"action": action}
    if transaction_ids is not None:
        body["transaction_ids"] = transaction_ids
    return invoke_external(external_budget.review_external_hidden_transactions, body=body)


def post_apply_rules(
    rule_id: int | None = None,
    from_date: str | None = None,
    to_date: str | None = None,
    dry_run: bool = False,
) -> dict:
    """Same payload as POST /api/external/transactions/apply-rules."""
    body: dict[str, Any] = {"dry_run": dry_run}
    if rule_id is not None:
        body["rule_id"] = rule_id
    if from_date is not None:
        body["from_date"] = from_date
    if to_date is not None:
        body["to_date"] = to_date
    return invoke_external(external_budget.post_external_apply_rules, body=body)


def post_transaction_link(
    debit_transaction_id: int,
    credit_transaction_id: int,
    amount: float | None = None,
) -> dict:
    """Same payload as POST /api/external/transaction-links."""
    body = ExternalLinkCreate(
        debit_transaction_id=debit_transaction_id,
        credit_transaction_id=credit_transaction_id,
        amount=amount,
    )
    return invoke_external(external_budget.post_external_transaction_link, body=body)


def patch_transaction_link(
    link_id: int,
    amount: float | None = None,
    debit_transaction_id: int | None = None,
    credit_transaction_id: int | None = None,
) -> dict:
    """Same payload as PATCH /api/external/transaction-links/{link_id}.

    Change a cover's amount, or move it to another debit or credit. Fields left out stay as they are.
    """
    body = ExternalLinkCreate(
        amount=amount, debit_transaction_id=debit_transaction_id, credit_transaction_id=credit_transaction_id
    )
    return invoke_external(external_budget.patch_external_transaction_link, link_id=link_id, body=body)


def patch_waiting_for_cover(transaction_id: int, waiting_for_cover: bool, note: str | None = None) -> dict:
    """Same payload as PATCH /api/external/transactions/{transaction_id}/waiting-for-cover."""
    body: dict[str, Any] = {"waiting_for_cover": waiting_for_cover}
    if note is not None:
        body["note"] = note
    return invoke_external(
        external_budget.patch_external_waiting_for_cover, transaction_id=transaction_id, body=body
    )


def patch_receiving_account(
    transaction_id: int, account_id: int | None = None, not_my_account: bool = False, automatic: bool = False
) -> dict:
    """Same payload as PATCH /api/external/transactions/{transaction_id}/receiving-account.

    Send exactly one: account_id (a BudgetHQ id from list_account_settings), not_my_account=true when
    the money went to none of the user's accounts, or automatic=true to let BudgetHQ pair it again.
    """
    if [account_id is not None, not_my_account, automatic].count(True) != 1:
        message = "Send exactly one of account_id, not_my_account=true or automatic=true"
        return {"error": {"code": "bad_request", "message": message}}
    return invoke_external(
        external_budget.patch_external_receiving_account,
        transaction_id=transaction_id,
        body={"automatic": True} if automatic else {"account_id": account_id},
    )


def list_account_settings() -> dict:
    """Same payload as GET /api/external/investec/account-settings.

    account_type is null until the user sets it. Ask the user; never work it out from the name.
    """
    return invoke_external(external_investec.list_account_settings)


def patch_account_settings(
    account_id: int,
    account_type: str | None = None,
    is_emergency_fund_account: bool | None = None,
    is_primary: bool | None = None,
) -> dict:
    """Same payload as PATCH /api/external/investec/account-settings/{account_id}.

    account_type is transactional, savings or loan. It changes current and future budget figures.
    is_emergency_fund_account marks the savings account used on Emergency Savings (one per user).
    Set types only when the user says what the account is; never work it out from the name.
    """
    body = {}
    if account_type is not None:
        body["account_type"] = account_type
    if is_emergency_fund_account is not None:
        body["is_emergency_fund_account"] = is_emergency_fund_account
    if is_primary is not None:
        body["is_primary"] = is_primary
    return invoke_external(external_investec.update_account_settings, account_id=account_id, body=body)


def delete_transaction_link(link_id: int) -> dict:
    """Same payload as DELETE /api/external/transaction-links/{link_id}."""
    return invoke_external(external_budget.delete_external_transaction_link, link_id=link_id)


def list_manual_accounts(include_archived: bool = False) -> dict:
    """Same payload as GET /api/external/manual-accounts."""
    return invoke_external(
        external_manual_accounts.list_external_manual_accounts, include_archived=include_archived
    )


def get_manual_account(account_id: int) -> dict:
    """Same payload as GET /api/external/manual-accounts/{account_id}."""
    return invoke_external(external_manual_accounts.get_external_manual_account, account_id=account_id)


def post_manual_account(
    name: str, balance: float = 0, is_emergency_savings: bool = False, account_type: str | None = None
) -> dict:
    """Same payload as POST /api/external/manual-accounts.

    Leave account_type out unless the user says whether it is transactional, savings or a loan.
    """
    from app.routers.external_manual_accounts import ExternalManualAccountCreate

    data = ExternalManualAccountCreate(
        name=name,
        balance=balance,
        is_emergency_savings=is_emergency_savings,
        account_type=account_type,
    )
    return invoke_external(external_manual_accounts.create_external_manual_account, data=data)


def patch_manual_account(
    account_id: int,
    balance: float | None = None,
    account_type: str | None = None,
    is_emergency_savings: bool | None = None,
) -> dict:
    """Same payload as PATCH /api/external/manual-accounts/{account_id}."""
    from app.routers.external_manual_accounts import ExternalManualAccountUpdate

    data = ExternalManualAccountUpdate(
        balance=balance,
        account_type=account_type,
        is_emergency_savings=is_emergency_savings,
    )
    return invoke_external(external_manual_accounts.update_external_manual_account, account_id=account_id, data=data)


def list_investec_accounts(query: dict[str, str] | None = None) -> dict:
    """Same payload as GET /api/external/investec/accounts."""
    return invoke_external(external_investec.list_accounts, query=dict(query or {}))


def get_investec_account_balance(account_id: str, query: dict[str, str] | None = None) -> dict:
    """Same payload as GET /api/external/investec/accounts/{account_id}/balance."""
    return invoke_external(
        external_investec.get_account_balance,
        account_id=account_id,
        query=dict(query or {}),
    )


def list_investec_transactions(
    account_id: str,
    from_date: str | None = None,
    to_date: str | None = None,
    query: dict[str, str] | None = None,
) -> dict:
    """Same payload as GET /api/external/investec/accounts/{account_id}/transactions."""
    params = dict(query or {})
    if from_date is not None:
        params["fromDate"] = from_date
    if to_date is not None:
        params["toDate"] = to_date
    return invoke_external(external_investec.list_account_transactions, account_id=account_id, query=params)


def list_investec_pending_transactions(
    account_id: str,
    query: dict[str, str] | None = None,
) -> dict:
    """Same payload as GET /api/external/investec/accounts/{account_id}/pending-transactions."""
    return invoke_external(
        external_investec.list_pending_transactions,
        account_id=account_id,
        query=dict(query or {}),
    )


def list_investec_profiles(query: dict[str, str] | None = None) -> dict:
    """Same payload as GET /api/external/investec/profiles."""
    return invoke_external(external_investec.list_profiles, query=dict(query or {}))


def list_investec_profile_accounts(profile_id: str, query: dict[str, str] | None = None) -> dict:
    """Same payload as GET /api/external/investec/profiles/{profile_id}/accounts."""
    return invoke_external(
        external_investec.list_profile_accounts,
        profile_id=profile_id,
        query=dict(query or {}),
    )


def get_investec_authorisation_setup(
    profile_id: str,
    account_id: str,
    query: dict[str, str] | None = None,
) -> dict:
    """Same payload as GET .../profiles/{profile_id}/accounts/{account_id}/authorisation-setup."""
    return invoke_external(
        external_investec.get_authorisation_setup,
        profile_id=profile_id,
        account_id=account_id,
        query=dict(query or {}),
    )


def list_investec_profile_beneficiaries(
    profile_id: str,
    account_id: str,
    query: dict[str, str] | None = None,
) -> dict:
    """Same payload as GET .../profiles/{profile_id}/accounts/{account_id}/beneficiaries."""
    return invoke_external(
        external_investec.list_profile_beneficiaries,
        profile_id=profile_id,
        account_id=account_id,
        query=dict(query or {}),
    )


def list_investec_beneficiaries(query: dict[str, str] | None = None) -> dict:
    """Same payload as GET /api/external/investec/beneficiaries."""
    return invoke_external(external_investec.list_beneficiaries, query=dict(query or {}))


def list_investec_beneficiary_categories(
    profile_id: str | None = None,
    query: dict[str, str] | None = None,
) -> dict:
    """Same payload as GET /api/external/investec/beneficiary-categories."""
    params = dict(query or {})
    if profile_id is not None:
        params["profileId"] = profile_id
    return invoke_external(
        external_investec.list_beneficiary_categories,
        profile_id=profile_id,
        query=params,
    )


def get_investec_movement(movement_id: int) -> dict:
    """Same payload as GET /api/external/investec/movements/{movement_id}.

    Primary verification for create_investec_transfer/create_investec_payment: use the
    returned id (BudgetHQ movement row), not list_transactions. pending means awaiting
    Telegram approval. sent, failed, rejected, expired, and needs_authorisation are
    distinct outcomes; do not treat pending or approved as sent.
    """
    return invoke_external(external_investec.get_movement, movement_id=movement_id)


def create_investec_transfer(
    account_id: str,
    beneficiary_account_id: str,
    amount: str,
    my_reference: str,
    their_reference: str,
    idempotency_key: str | None = None,
) -> dict:
    """Same payload as POST /api/external/investec/accounts/{account_id}/transfers.

    Queues an own-account transfer (beneficiary_account_id must be another of your Investec
    accounts). Requires Telegram connected; queues approval in Telegram—chat consent does not
    execute. After calling, verify with get_investec_movement; do not blind retry—use
    idempotency_key when retrying the same logical transfer after ambiguity.
    """
    body = {
        "transferList": [
            {
                "beneficiaryAccountId": beneficiary_account_id,
                "amount": amount,
                "myReference": my_reference,
                "theirReference": their_reference,
            }
        ]
    }
    return invoke_external(
        external_investec.create_transfer,
        account_id=account_id,
        body=body,
        idempotency_key=idempotency_key,
    )


def create_investec_payment(
    account_id: str,
    beneficiary_id: str,
    amount: str,
    my_reference: str,
    their_reference: str,
    idempotency_key: str | None = None,
) -> dict:
    """Same payload as POST /api/external/investec/accounts/{account_id}/payments.

    Queues payment to an existing Investec beneficiary (does not create beneficiaries).
    Requires Telegram connected; user must Approve/Reject in Telegram. Verify with
    get_investec_movement; do not use list_transactions as primary live verification.
    """
    body = {
        "paymentList": [
            {
                "beneficiaryId": beneficiary_id,
                "amount": amount,
                "myReference": my_reference,
                "theirReference": their_reference,
            }
        ]
    }
    return invoke_external(
        external_investec.create_payment,
        account_id=account_id,
        body=body,
        idempotency_key=idempotency_key,
    )


def list_sheets_portfolios() -> dict:
    """Same payload as GET /api/external/investments/portfolios."""
    return invoke_external(external_investments.list_external_sheets_portfolios)


def get_sheets_portfolio(portfolio: str) -> dict:
    """Same payload as GET /api/external/investments/portfolios/{portfolio}."""
    return invoke_external(external_investments.get_external_sheets_portfolio, portfolio=portfolio)


def create_sheets_portfolio(
    name: str,
    currency_code: str | None = None,
    target_allocation_enabled: bool | None = None,
    sheet_name: str | None = None,
) -> dict:
    """Same payload as POST /api/external/investments/portfolios."""
    return invoke_external(
        external_investments.create_external_sheets_portfolio,
        request=InvestmentCreateRequest(
            name=name,
            currency_code=currency_code,
            target_allocation_enabled=target_allocation_enabled,
            sheet_name=sheet_name,
        ),
    )


def patch_sheets_portfolio(
    portfolio: str,
    name: str | None = None,
    currency_code: str | None = None,
    target_allocation_enabled: bool | None = None,
) -> dict:
    """Same payload as PATCH /api/external/investments/portfolios/{portfolio}."""
    return invoke_external(
        external_investments.patch_external_sheets_portfolio,
        portfolio=portfolio,
        request=InvestmentUpdateRequest(
            name=name,
            currency_code=currency_code,
            target_allocation_enabled=target_allocation_enabled,
        ),
    )


def delete_sheets_portfolio(portfolio: str, confirm: bool = False) -> dict:
    """Same payload as DELETE /api/external/investments/portfolios/{portfolio}."""
    return invoke_external(
        external_investments.delete_external_sheets_portfolio,
        portfolio=portfolio,
        confirm=confirm,
    )


def investments_fx_rates() -> dict:
    """Same payload as GET /api/external/investments/fx-rates."""
    return invoke_external(external_investments.get_external_investment_fx_rates)


def list_sheets_holdings(
    portfolio: str,
    ticker: str | None = None,
    include_closed: bool = False,
) -> dict:
    """Same payload as GET /api/external/investments/portfolios/{portfolio}/holdings."""
    return invoke_external(
        external_investments.list_external_holdings,
        portfolio=portfolio,
        ticker=ticker,
        include_closed=include_closed,
    )


def create_sheets_holding(
    portfolio: str,
    etf_name: str,
    region: str,
    ticker: str | None = None,
    jse_ticker: str | None = None,
    shares: float = 0,
    target_percentage: float = 0.0,
    cost_basis: float | None = None,
    instrument_type: str | None = "etf",
) -> dict:
    """Register a ticker with shares=0. Record fills with create_sheets_transaction."""
    return invoke_external(
        external_investments.create_external_holding,
        portfolio=portfolio,
        payload=ExternalHoldingCreate(
            ticker=ticker,
            jse_ticker=jse_ticker,
            etf_name=etf_name,
            region=region,
            shares=shares,
            target_percentage=target_percentage,
            cost_basis=cost_basis,
            instrument_type=instrument_type,
        ),
    )


def update_sheets_holding(
    portfolio: str,
    holding_id: int,
    shares: float | None = None,
    target_percentage: float | None = None,
    region: str | None = None,
    instrument_type: str | None = None,
) -> dict:
    """Same payload as PUT .../holdings/{holding_id}."""
    return invoke_external(
        external_investments.update_external_holding,
        portfolio=portfolio,
        holding_id=holding_id,
        update=ETFHoldingUpdate(
            shares=shares,
            target_percentage=target_percentage,
            region=region,
            instrument_type=instrument_type,
        ),
    )


def delete_sheets_holding(
    portfolio: str,
    holding_id: int,
    delete_from_sheet: bool = True,
) -> dict:
    """Same payload as DELETE .../holdings/{holding_id}."""
    return invoke_external(
        external_investments.delete_external_holding,
        portfolio=portfolio,
        holding_id=holding_id,
        delete_from_sheet=delete_from_sheet,
    )


def update_sheets_cost_basis(portfolio: str, holding_id: int, cost_basis: float) -> dict:
    """Same payload as PUT .../holdings/{holding_id}/cost-basis."""
    return invoke_external(
        external_investments.update_external_cost_basis,
        portfolio=portfolio,
        holding_id=holding_id,
        data={"cost_basis": cost_basis},
    )


def list_sheets_transactions(portfolio: str, holding_id: int | None = None) -> dict:
    """Same payload as GET .../transactions."""
    return invoke_external(
        external_investments.list_external_transactions,
        portfolio=portfolio,
        holding_id=holding_id,
    )


def create_sheets_transaction(
    portfolio: str,
    transaction_type: str,
    holding_id: int | None = None,
    ticker: str | None = None,
    jse_ticker: str | None = None,
    etf_name: str | None = None,
    region: str | None = None,
    instrument_type: str | None = "stock",
    shares: float | None = None,
    price_per_share: float | None = None,
    transaction_date: str | None = None,
    total_cost_basis: float | None = None,
    new_shares: float | None = None,
    fees: float | None = 0,
    proceeds_destination: str | None = None,
    idempotency_key: str | None = None,
) -> dict:
    """Same payload as POST .../transactions. Prefer an explicit price_per_share from the broker."""
    return invoke_external(
        external_investments.create_external_transaction,
        portfolio=portfolio,
        payload=ExternalTransactionCreate(
            holding_id=holding_id,
            ticker=ticker,
            jse_ticker=jse_ticker,
            etf_name=etf_name,
            region=region,
            instrument_type=instrument_type,
            transaction_type=transaction_type,
            shares=shares,
            price_per_share=price_per_share,
            transaction_date=transaction_date,
            total_cost_basis=total_cost_basis,
            new_shares=new_shares,
            fees=fees,
            proceeds_destination=proceeds_destination,
        ),
        idempotency_key=idempotency_key,
    )


def delete_sheets_transaction(portfolio: str, transaction_id: int) -> dict:
    """Same payload as DELETE .../transactions/{transaction_id}."""
    return invoke_external(
        external_investments.delete_external_transaction,
        portfolio=portfolio,
        transaction_id=transaction_id,
    )


def get_sheets_cash(portfolio: str) -> dict:
    """Same payload as GET .../cash."""
    return invoke_external(external_investments.get_external_cash, portfolio=portfolio)


def list_sheets_cash_movements(portfolio: str) -> dict:
    """Same payload as GET .../cash/movements."""
    return invoke_external(external_investments.list_external_cash_movements, portfolio=portfolio)


def fund_sheets_cash(portfolio: str, amount: float, movement_date: str | None = None) -> dict:
    """Same payload as POST .../cash/fund."""
    return invoke_external(
        external_investments.fund_external_cash,
        portfolio=portfolio,
        request=CashAmountRequest(amount=amount, movement_date=movement_date),
    )


def withdraw_sheets_cash(portfolio: str, amount: float, movement_date: str | None = None) -> dict:
    """Same payload as POST .../cash/withdraw."""
    return invoke_external(
        external_investments.withdraw_external_cash,
        portfolio=portfolio,
        request=CashAmountRequest(amount=amount, movement_date=movement_date),
    )


def adjust_sheets_cash(portfolio: str, cash_balance: float, movement_date: str | None = None) -> dict:
    """Same payload as POST .../cash/adjust."""
    return invoke_external(
        external_investments.adjust_external_cash,
        portfolio=portfolio,
        request=CashAdjustRequest(cash_balance=cash_balance, movement_date=movement_date),
    )


def delete_sheets_cash_movement(portfolio: str, movement_id: int) -> dict:
    """Same payload as DELETE .../cash/movements/{movement_id}."""
    return invoke_external(
        external_investments.delete_external_cash_movement,
        portfolio=portfolio,
        movement_id=movement_id,
    )


def sync_sheets_prices(portfolio: str) -> dict:
    """Same payload as POST .../prices/sync."""
    return invoke_external(external_investments.sync_external_prices, portfolio=portfolio)


def sheets_price_last_sync() -> dict:
    """Same payload as GET /api/external/investments/prices/last-sync."""
    return invoke_external(external_investments.get_external_price_last_sync)


def get_sheets_prices(portfolio: str) -> dict:
    """Same payload as GET .../prices."""
    return invoke_external(external_investments.get_external_sheet_prices, portfolio=portfolio)


def add_sheets_ticker(portfolio: str, etf_name: str, ticker: str | None = None, jse_ticker: str | None = None) -> dict:
    """Same payload as POST .../prices/add-ticker."""
    return invoke_external(
        external_investments.add_external_ticker_to_sheet,
        portfolio=portfolio,
        request=ExternalAddTickerRequest(ticker=ticker, jse_ticker=jse_ticker, etf_name=etf_name),
    )


def get_sheets_tfsa_contributions() -> dict:
    """Same payload as GET /api/external/investments/tfsa/contributions."""
    return invoke_external(external_investments.get_external_tfsa_contributions)


def save_sheets_tfsa_contributions(
    historical_contributions: list[dict],
    deposits: list[dict],
) -> dict:
    """Same payload as POST /api/external/investments/tfsa/contributions."""
    return invoke_external(
        external_investments.save_external_tfsa_contributions,
        data=TFSAContributionData(
            historical_contributions=historical_contributions,
            deposits=deposits,
        ),
    )


def get_sheets_history(portfolio: str, range: str = "1m") -> dict:
    """Same payload as GET .../history."""
    return invoke_external(
        external_investments.get_external_portfolio_history,
        portfolio=portfolio,
        range=range,
    )


def get_sheets_attribution(portfolio: str) -> dict:
    """Same payload as GET .../attribution."""
    return invoke_external(external_investments.get_external_attribution, portfolio=portfolio)


def get_sheets_growth_breakdown(portfolio: str) -> dict:
    """Same payload as GET .../growth-breakdown."""
    return invoke_external(external_investments.get_external_growth_breakdown, portfolio=portfolio)


def get_sheets_daily_summary(
    portfolio: str,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict:
    """Same payload as GET .../daily-summary."""
    return invoke_external(
        external_investments.get_external_daily_summaries,
        portfolio=portfolio,
        start_date=start_date,
        end_date=end_date,
    )


def get_sheets_monthly_summary(portfolio: str, year: int | None = None) -> dict:
    """Same payload as GET .../monthly-summary."""
    return invoke_external(
        external_investments.get_external_monthly_summaries,
        portfolio=portfolio,
        year=year,
    )


def get_sheets_holding_price_history(portfolio: str, holding_id: int, range: str = "6m") -> dict:
    """Same payload as GET .../holdings/{holding_id}/price-history."""
    return invoke_external(
        external_investments.get_external_holding_price_history,
        portfolio=portfolio,
        holding_id=holding_id,
        range=range,
    )


def get_sheets_performance(portfolio: str, range: str = "6m") -> dict:
    """Same payload as GET .../performance."""
    return invoke_external(
        external_investments.get_external_performance,
        portfolio=portfolio,
        range=range,
    )


def rebalance_sheets_portfolio(portfolio: str, threshold: float = 5.0) -> dict:
    """Same payload as POST .../rebalance. Read-only calculation."""
    return invoke_external(
        external_investments.rebalance_external_portfolio,
        portfolio=portfolio,
        request=ExternalRebalanceRequest(threshold=threshold),
    )


def budget_safe_to_spend() -> dict:
    """Same payload as GET /api/external/budget/safe-to-spend."""
    return invoke_external(external_budget.get_external_safe_to_spend)


def budget_period_pdf(year: int, month: int) -> dict:
    """The PDF from GET /api/external/budget/period/{year}/{month}/pdf, as base64 with its filename.

    year and month are the period's end month.
    """
    return invoke_external(external_budget.get_external_period_pdf, year=year, month=month)


def patch_budget_period_dates(year: int, month: int, period_start_date: str, period_end_date: str) -> dict:
    """Same payload as PATCH /api/external/budget/period/{year}/{month}/dates. Dates are YYYY-MM-DD."""
    data = external_budget.ExternalPeriodDatesUpdate(
        period_start_date=period_start_date, period_end_date=period_end_date
    )
    return invoke_external(external_budget.patch_external_period_dates, year=year, month=month, data=data)


def delete_budget_period_dates(year: int, month: int) -> dict:
    """Same payload as DELETE /api/external/budget/period/{year}/{month}/dates. Restores the normal dates."""
    return invoke_external(external_budget.delete_external_period_dates, year=year, month=month)


def patch_budget_line(
    year: int,
    month: int,
    line_id: int,
    name: str | None = None,
    amount: float | None = None,
    transaction_category: str | None = None,
    allocation_tier: str | None = None,
    excluded: bool | None = None,
) -> dict:
    """Same payload as PATCH /api/external/budget/period/{year}/{month}/lines/{line_id}.

    allocation_tier is fixed or disposable. Fields left out stay as they are.
    """
    body = _given(
        name=name,
        amount=amount,
        transaction_category=transaction_category,
        allocation_tier=allocation_tier,
        excluded=excluded,
    )
    return invoke_external(
        external_budget.patch_external_budget_line, year=year, month=month, line_id=line_id, body=body
    )


def delete_duplicate_warning(transaction_id: int) -> dict:
    """Same payload as DELETE /api/external/transactions/{transaction_id}/duplicate-warning.

    Only when the user confirms it is a genuine transaction and not a second copy.
    """
    return invoke_external(external_budget.delete_external_duplicate_warning, transaction_id=transaction_id)


def put_transaction_splits(transaction_id: int, splits: list[dict]) -> dict:
    """Same payload as PUT /api/external/transactions/{transaction_id}/splits.

    Replaces every split. Each needs an amount and a category. An empty list removes them.
    """
    return invoke_external(
        external_budget.put_external_transaction_splits, transaction_id=transaction_id, body={"splits": splits}
    )


def patch_transaction_period(transaction_id: int, budget_period_override: str | None = None) -> dict:
    """Same payload as PATCH /api/external/transactions/{transaction_id}/period.

    Moves a transaction to another budget period (YYYY-MM). Leave it out to use the transaction's own date.
    """
    return invoke_external(
        external_budget.patch_external_transaction_period,
        transaction_id=transaction_id,
        body={"budget_period_override": budget_period_override},
    )


def list_pending_annotations(include_dismissed: bool = False) -> dict:
    """Same payload as GET /api/external/pending-transactions: BudgetHQ's own notes on pending charges."""
    return invoke_external(
        external_budget.get_external_pending_transactions, include_dismissed=include_dismissed
    )


def patch_pending_transaction(
    pending_key: str,
    category: str | None = None,
    note: str | None = None,
    waiting_for_cover: bool | None = None,
    waiting_for_cover_note: str | None = None,
) -> dict:
    """Same payload as PATCH /api/external/pending-transactions/{pending_key}.

    note is the general note. waiting_for_cover_note says who or what will cover the charge.
    Fields left out stay as they are; send an empty string to clear a category or note.
    """
    body = _given(
        category=category,
        note=note,
        waiting_for_cover=waiting_for_cover,
        waiting_for_cover_note=waiting_for_cover_note,
    )
    return invoke_external(external_budget.patch_external_pending_transaction, pending_key=pending_key, body=body)


def dismiss_pending_transaction(pending_key: str) -> dict:
    """Same payload as POST /api/external/pending-transactions/{pending_key}/dismiss."""
    return invoke_external(external_budget.dismiss_external_pending_transaction, pending_key=pending_key)


def restore_pending_transaction(pending_key: str) -> dict:
    """Same payload as POST /api/external/pending-transactions/{pending_key}/restore."""
    return invoke_external(external_budget.restore_external_pending_transaction, pending_key=pending_key)


def list_rules() -> dict:
    """Same payload as GET /api/external/rules."""
    return invoke_external(external_budget.list_external_rules)


def post_rule(
    pattern: str,
    category: str,
    priority: int = 0,
    transaction_type: str | None = None,
    account_id: int | None = None,
    amount_min: float | None = None,
    amount_max: float | None = None,
) -> dict:
    """Same payload as POST /api/external/rules."""
    body = _given(
        pattern=pattern,
        category=category,
        priority=priority,
        transaction_type=transaction_type,
        account_id=account_id,
        amount_min=amount_min,
        amount_max=amount_max,
    )
    return invoke_external(external_budget.create_external_rule, body=body)


def patch_rule(
    rule_id: int,
    pattern: str | None = None,
    category: str | None = None,
    priority: int | None = None,
    is_active: bool | None = None,
    transaction_type: str | None = None,
    account_id: int | None = None,
    amount_min: float | None = None,
    amount_max: float | None = None,
    clear: list[Literal["transaction_type", "account_id", "amount_min", "amount_max"]] | None = None,
) -> dict:
    """Same payload as PATCH /api/external/rules/{rule_id}.

    Fields left out stay as they are. Name a condition in clear to remove it from the rule.
    """
    body = _given(
        pattern=pattern,
        category=category,
        priority=priority,
        is_active=is_active,
        transaction_type=transaction_type,
        account_id=account_id,
        amount_min=amount_min,
        amount_max=amount_max,
    )
    body |= dict.fromkeys(clear or [])
    return invoke_external(external_budget.patch_external_rule, rule_id=rule_id, body=body)


def delete_rule(rule_id: int) -> dict:
    """Same payload as DELETE /api/external/rules/{rule_id}."""
    return invoke_external(external_budget.delete_external_rule, rule_id=rule_id)


def archive_manual_account(account_id: int, force: bool = False, zero_balance: bool = False) -> dict:
    """Same payload as POST /api/external/manual-accounts/{account_id}/archive.

    An account with money in it needs zero_balance=true (sets it to 0) or force=true (keeps it).
    """
    return invoke_external(
        external_manual_accounts.archive_external_manual_account,
        account_id=account_id,
        force=force,
        zero_balance=zero_balance,
    )


def unarchive_manual_account(account_id: int) -> dict:
    """Same payload as POST /api/external/manual-accounts/{account_id}/unarchive."""
    return invoke_external(external_manual_accounts.unarchive_external_manual_account, account_id=account_id)


def sync_investec(
    account_ids: list[int] | None = None,
    include_balances: bool = True,
    from_date: str | None = None,
    to_date: str | None = None,
    months: int | None = None,
) -> dict:
    """Same payload as POST /api/external/investec/sync. account_ids are BudgetHQ ids."""
    body = external_investec.ExternalSyncRequest(
        account_ids=account_ids, include_balances=include_balances, from_date=from_date, to_date=to_date, months=months
    )
    return invoke_external(external_investec.trigger_external_sync, body=body)


def investec_sync_status() -> dict:
    """Same payload as GET /api/external/investec/sync/status."""
    return invoke_external(external_investec.external_sync_status)


def reconcile_investec(account_id: int, from_date: str, to_date: str) -> dict:
    """Same payload as GET /api/external/investec/reconcile. Writes nothing.

    account_id is the BudgetHQ id from list_account_settings. Dates are YYYY-MM-DD.
    accounts_without_type lists accounts whose type the user still has to set.
    """
    return invoke_external(
        external_investec.reconcile_investec_account, account_id=account_id, from_date=from_date, to_date=to_date
    )


TOOL_ROUTE_HANDLERS: dict[str, Callable[..., Any]] = {
    "investments_summary": external.get_external_investments_summary,
    "investments_composition": external.get_external_investments_composition,
    "list_sheets_portfolios": external_investments.list_external_sheets_portfolios,
    "get_sheets_portfolio": external_investments.get_external_sheets_portfolio,
    "create_sheets_portfolio": external_investments.create_external_sheets_portfolio,
    "patch_sheets_portfolio": external_investments.patch_external_sheets_portfolio,
    "delete_sheets_portfolio": external_investments.delete_external_sheets_portfolio,
    "investments_fx_rates": external_investments.get_external_investment_fx_rates,
    "list_sheets_holdings": external_investments.list_external_holdings,
    "create_sheets_holding": external_investments.create_external_holding,
    "update_sheets_holding": external_investments.update_external_holding,
    "delete_sheets_holding": external_investments.delete_external_holding,
    "update_sheets_cost_basis": external_investments.update_external_cost_basis,
    "list_sheets_transactions": external_investments.list_external_transactions,
    "create_sheets_transaction": external_investments.create_external_transaction,
    "delete_sheets_transaction": external_investments.delete_external_transaction,
    "get_sheets_cash": external_investments.get_external_cash,
    "list_sheets_cash_movements": external_investments.list_external_cash_movements,
    "fund_sheets_cash": external_investments.fund_external_cash,
    "withdraw_sheets_cash": external_investments.withdraw_external_cash,
    "adjust_sheets_cash": external_investments.adjust_external_cash,
    "delete_sheets_cash_movement": external_investments.delete_external_cash_movement,
    "sync_sheets_prices": external_investments.sync_external_prices,
    "sheets_price_last_sync": external_investments.get_external_price_last_sync,
    "get_sheets_prices": external_investments.get_external_sheet_prices,
    "add_sheets_ticker": external_investments.add_external_ticker_to_sheet,
    "get_sheets_tfsa_contributions": external_investments.get_external_tfsa_contributions,
    "save_sheets_tfsa_contributions": external_investments.save_external_tfsa_contributions,
    "get_sheets_history": external_investments.get_external_portfolio_history,
    "get_sheets_attribution": external_investments.get_external_attribution,
    "get_sheets_growth_breakdown": external_investments.get_external_growth_breakdown,
    "get_sheets_daily_summary": external_investments.get_external_daily_summaries,
    "get_sheets_monthly_summary": external_investments.get_external_monthly_summaries,
    "get_sheets_holding_price_history": external_investments.get_external_holding_price_history,
    "get_sheets_performance": external_investments.get_external_performance,
    "rebalance_sheets_portfolio": external_investments.rebalance_external_portfolio,
    "categories": external_budget.get_external_categories,
    "budget_summary": external_budget.get_external_budget_summary,
    "budget_comparison": external_budget.get_external_budget_comparison,
    "list_transactions": external_budget.get_external_transactions,
    "get_transaction": external_budget.get_external_transaction,
    "patch_transactions_categories": external_budget.patch_external_transaction_categories,
    "patch_transaction_category": external_budget.patch_external_transaction_category,
    "patch_transaction_hidden": external_budget.patch_external_transaction_hidden,
    "patch_transaction_note": external_budget.patch_external_transaction_note,
    "patch_transaction_notes": external_budget.patch_external_transaction_notes,
    "review_hidden_transactions": external_budget.review_external_hidden_transactions,
    "post_apply_rules": external_budget.post_external_apply_rules,
    "post_transaction_link": external_budget.post_external_transaction_link,
    "patch_transaction_link": external_budget.patch_external_transaction_link,
    "patch_waiting_for_cover": external_budget.patch_external_waiting_for_cover,
    "patch_receiving_account": external_budget.patch_external_receiving_account,
    "list_account_settings": external_investec.list_account_settings,
    "patch_account_settings": external_investec.update_account_settings,
    "delete_transaction_link": external_budget.delete_external_transaction_link,
    "list_manual_accounts": external_manual_accounts.list_external_manual_accounts,
    "get_manual_account": external_manual_accounts.get_external_manual_account,
    "post_manual_account": external_manual_accounts.create_external_manual_account,
    "patch_manual_account": external_manual_accounts.update_external_manual_account,
    "list_investec_accounts": external_investec.list_accounts,
    "get_investec_account_balance": external_investec.get_account_balance,
    "list_investec_transactions": external_investec.list_account_transactions,
    "list_investec_pending_transactions": external_investec.list_pending_transactions,
    "list_investec_profiles": external_investec.list_profiles,
    "list_investec_profile_accounts": external_investec.list_profile_accounts,
    "get_investec_authorisation_setup": external_investec.get_authorisation_setup,
    "list_investec_profile_beneficiaries": external_investec.list_profile_beneficiaries,
    "list_investec_beneficiaries": external_investec.list_beneficiaries,
    "list_investec_beneficiary_categories": external_investec.list_beneficiary_categories,
    "get_investec_movement": external_investec.get_movement,
    "create_investec_transfer": external_investec.create_transfer,
    "create_investec_payment": external_investec.create_payment,
    "budget_safe_to_spend": external_budget.get_external_safe_to_spend,
    "budget_period_pdf": external_budget.get_external_period_pdf,
    "patch_budget_period_dates": external_budget.patch_external_period_dates,
    "delete_budget_period_dates": external_budget.delete_external_period_dates,
    "patch_budget_line": external_budget.patch_external_budget_line,
    "delete_duplicate_warning": external_budget.delete_external_duplicate_warning,
    "put_transaction_splits": external_budget.put_external_transaction_splits,
    "patch_transaction_period": external_budget.patch_external_transaction_period,
    "list_pending_annotations": external_budget.get_external_pending_transactions,
    "patch_pending_transaction": external_budget.patch_external_pending_transaction,
    "dismiss_pending_transaction": external_budget.dismiss_external_pending_transaction,
    "restore_pending_transaction": external_budget.restore_external_pending_transaction,
    "list_rules": external_budget.list_external_rules,
    "post_rule": external_budget.create_external_rule,
    "patch_rule": external_budget.patch_external_rule,
    "delete_rule": external_budget.delete_external_rule,
    "archive_manual_account": external_manual_accounts.archive_external_manual_account,
    "unarchive_manual_account": external_manual_accounts.unarchive_external_manual_account,
    "sync_investec": external_investec.trigger_external_sync,
    "investec_sync_status": external_investec.external_sync_status,
    "reconcile_investec": external_investec.reconcile_investec_account,
}


def register_external_tools(mcp: FastMCP) -> None:
    read_tools = [
        investments_summary,
        investments_composition,
        list_sheets_portfolios,
        get_sheets_portfolio,
        investments_fx_rates,
        list_sheets_holdings,
        list_sheets_transactions,
        get_sheets_cash,
        list_sheets_cash_movements,
        sheets_price_last_sync,
        get_sheets_prices,
        get_sheets_tfsa_contributions,
        get_sheets_history,
        get_sheets_attribution,
        get_sheets_growth_breakdown,
        get_sheets_daily_summary,
        get_sheets_monthly_summary,
        get_sheets_holding_price_history,
        get_sheets_performance,
        rebalance_sheets_portfolio,
        categories,
        budget_summary,
        budget_comparison,
        list_transactions,
        get_transaction,
        list_account_settings,
        list_manual_accounts,
        get_manual_account,
        list_investec_accounts,
        get_investec_account_balance,
        list_investec_transactions,
        list_investec_pending_transactions,
        list_investec_profiles,
        list_investec_profile_accounts,
        get_investec_authorisation_setup,
        list_investec_profile_beneficiaries,
        list_investec_beneficiaries,
        list_investec_beneficiary_categories,
        get_investec_movement,
        budget_safe_to_spend,
        budget_period_pdf,
        list_pending_annotations,
        list_rules,
        investec_sync_status,
        reconcile_investec,
    ]
    for tool in read_tools:
        mcp.tool(annotations=READ_ONLY)(tool)

    mcp.tool(annotations=PATCH)(patch_budget_period_dates)
    mcp.tool(annotations=DELETE)(delete_budget_period_dates)
    mcp.tool(annotations=PATCH)(patch_budget_line)
    mcp.tool(annotations=PATCH)(delete_duplicate_warning)
    mcp.tool(annotations=DELETE)(put_transaction_splits)
    mcp.tool(annotations=PATCH)(patch_transaction_period)
    mcp.tool(annotations=PATCH)(patch_pending_transaction)
    mcp.tool(annotations=PATCH)(dismiss_pending_transaction)
    mcp.tool(annotations=PATCH)(restore_pending_transaction)
    mcp.tool(annotations=WRITE)(post_rule)
    mcp.tool(annotations=PATCH)(patch_rule)
    mcp.tool(annotations=DELETE)(delete_rule)
    mcp.tool(annotations=PATCH)(archive_manual_account)
    mcp.tool(annotations=PATCH)(unarchive_manual_account)
    mcp.tool(annotations=WRITE)(sync_investec)
    mcp.tool(annotations=PATCH)(patch_transactions_categories)
    mcp.tool(annotations=PATCH)(patch_transaction_category)
    mcp.tool(annotations=PATCH)(patch_transaction_link)
    mcp.tool(annotations=PATCH)(patch_waiting_for_cover)
    mcp.tool(annotations=PATCH)(patch_receiving_account)
    mcp.tool(annotations=PATCH)(patch_account_settings)
    mcp.tool(annotations=PATCH)(patch_transaction_hidden)
    mcp.tool(annotations=PATCH)(patch_transaction_note)
    mcp.tool(annotations=PATCH)(patch_transaction_notes)
    mcp.tool(annotations=WRITE)(review_hidden_transactions)
    mcp.tool(annotations=PATCH)(patch_manual_account)
    mcp.tool(annotations=PATCH)(patch_sheets_portfolio)
    mcp.tool(annotations=PATCH)(update_sheets_holding)
    mcp.tool(annotations=PATCH)(update_sheets_cost_basis)
    mcp.tool(annotations=WRITE)(post_apply_rules)
    mcp.tool(annotations=WRITE)(post_transaction_link)
    mcp.tool(annotations=WRITE)(post_manual_account)
    mcp.tool(annotations=WRITE)(create_investec_transfer)
    mcp.tool(annotations=WRITE)(create_investec_payment)
    mcp.tool(annotations=WRITE)(create_sheets_portfolio)
    mcp.tool(annotations=WRITE)(create_sheets_holding)
    mcp.tool(annotations=WRITE)(create_sheets_transaction)
    mcp.tool(annotations=WRITE)(fund_sheets_cash)
    mcp.tool(annotations=WRITE)(withdraw_sheets_cash)
    mcp.tool(annotations=WRITE)(adjust_sheets_cash)
    mcp.tool(annotations=WRITE)(sync_sheets_prices)
    mcp.tool(annotations=WRITE)(add_sheets_ticker)
    mcp.tool(annotations=WRITE)(save_sheets_tfsa_contributions)
    mcp.tool(annotations=DELETE)(delete_transaction_link)
    mcp.tool(annotations=DELETE)(delete_sheets_portfolio)
    mcp.tool(annotations=DELETE)(delete_sheets_holding)
    mcp.tool(annotations=DELETE)(delete_sheets_transaction)
    mcp.tool(annotations=DELETE)(delete_sheets_cash_movement)