import asyncio
import base64
import contextlib
import inspect
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from fastapi import HTTPException
from fastapi import status as http_status
from mcp.shared.auth import OAuthClientInformationFull
from pydantic import AnyUrl
from starlette.applications import Starlette
from starlette.testclient import TestClient

from app.mcp import external_tools
from app.mcp.auth import McpAuthError
from app.mcp.external_tools import (
    TOOL_ROUTE_HANDLERS,
    budget_summary,
    categories,
    invoke_external,
    investments_summary,
    register_external_tools,
)
from app.mcp.oauth_provider import SCOPE, OwnerOAuthProvider
from app.mcp.oauth_store import MemoryOAuthRepository
from app.routers import external, external_budget, external_investec, external_investments, external_manual_accounts

from .money_db import MoneyDb

AUTHORIZE = {
    "client_id": "chatgpt",
    "redirect_uri": "https://chatgpt.com/connector/oauth/callback",
    "response_type": "code",
    "code_challenge": "a" * 43,
    "code_challenge_method": "S256",
    "state": "xyz",
    "scope": SCOPE,
    "resource": "http://127.0.0.1:8000/mcp",
}


def _provider(owner_id: int | None) -> OwnerOAuthProvider:
    provider = OwnerOAuthProvider(
        "http://127.0.0.1:8000",
        repository=MemoryOAuthRepository(),
        owner_lookup=lambda _request: owner_id,
    )
    client = OAuthClientInformationFull(
        client_id="chatgpt",
        redirect_uris=[AnyUrl("https://chatgpt.com/connector/oauth/callback")],
        token_endpoint_auth_method="none",
        scope=SCOPE,
    )
    asyncio.run(provider.register_client(client))
    return provider


def _client(provider: OwnerOAuthProvider) -> TestClient:
    return TestClient(Starlette(routes=provider.get_routes("/mcp")))


def test_metadata_advertises_public_pkce_and_refresh() -> None:
    response = _client(_provider(None)).get("/.well-known/oauth-authorization-server")

    assert response.status_code == 200
    body = response.json()
    assert "none" in body["token_endpoint_auth_methods_supported"]
    assert body["code_challenge_methods_supported"] == ["S256"]
    assert "refresh_token" in body["grant_types_supported"]
    assert body["authorization_endpoint"] == "http://127.0.0.1:8000/authorize"


def test_anonymous_authorize_does_not_issue_a_code() -> None:
    provider = _provider(None)
    response = _client(provider).post("/authorize", params=AUTHORIZE, data={"decision": "allow"})

    assert response.status_code == 200
    assert "Sign in first" in response.text
    assert provider.repository.codes == {}


def test_owner_approval_issues_a_code_for_that_user_only() -> None:
    provider = _provider(7)
    response = _client(provider).post("/authorize", params=AUTHORIZE, data={"decision": "allow"}, follow_redirects=False)

    assert response.status_code == 302
    location = response.headers["location"]
    assert "code=" in location
    raw_code = location.split("code=", 1)[1].split("&", 1)[0]
    stored = provider.repository.get_code(raw_code, "chatgpt")
    assert stored is not None
    assert stored.user_id == 7

    client = asyncio.run(provider.get_client("chatgpt"))
    token = asyncio.run(provider.exchange_authorization_code(client, stored.code))
    assert provider.repository.user_id_for_access_token(token.access_token) == 7
    assert provider.repository.get_code(raw_code, "chatgpt") is None


@pytest.mark.parametrize(
    "tool_fn,route_path,kwargs,expected",
    [
        (
            investments_summary,
            "app.routers.external.get_external_investments_summary",
            {},
            {"total_value_base": 1.0},
        ),
        (
            budget_summary,
            "app.routers.external_budget.get_external_budget_summary",
            {},
            {"income": 100.0},
        ),
    ],
)
def test_tool_returns_external_route_payload(monkeypatch, tool_fn, route_path, kwargs, expected) -> None:
    monkeypatch.setattr("app.mcp.external_tools.require_mcp_user", lambda: MagicMock())
    seen: dict = {}

    async def fake_route(**call_kwargs):
        seen.update(call_kwargs)
        return expected

    monkeypatch.setattr(route_path, fake_route)
    assert tool_fn(**kwargs) == expected
    assert "db" in seen
    assert "current_user" in seen


def test_categories_calls_the_route_without_a_database_session(monkeypatch) -> None:
    monkeypatch.setattr("app.mcp.external_tools.require_mcp_user", lambda: object())

    payload = categories()

    assert payload["categories"]
    assert payload["categories"][0]["slug"]


def test_invoke_external_passes_database_and_user(monkeypatch) -> None:
    user = object()
    monkeypatch.setattr("app.mcp.external_tools.require_mcp_user", lambda: user)
    seen = {}

    async def operation(**kwargs):
        seen.update(kwargs)
        return {"ok": True}

    assert invoke_external(operation) == {"ok": True}
    assert seen["current_user"] is user
    assert "db" in seen


def test_invoke_external_maps_auth_failure(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.mcp.external_tools.require_mcp_user",
        MagicMock(side_effect=McpAuthError("Missing Authorization bearer token")),
    )
    assert invoke_external(lambda **kwargs: {"ok": True}) == {
        "error": {"code": "unauthorized", "message": "Missing Authorization bearer token"}
    }


def test_invoke_external_maps_http_exception(monkeypatch) -> None:
    monkeypatch.setattr("app.mcp.external_tools.require_mcp_user", lambda: MagicMock())

    async def operation(**_kwargs):
        raise HTTPException(status_code=http_status.HTTP_404_NOT_FOUND, detail="missing")

    assert invoke_external(operation) == {"error": {"code": "not_found", "message": "missing"}}


def test_mcp_server_fastmcp_name_and_multiauth() -> None:
    from fastmcp import FastMCP
    from fastmcp.server.auth import MultiAuth

    from app.mcp import server
    from app.mcp.oauth_provider import OwnerOAuthProvider

    assert server.mcp.name == "budgethq"
    assert isinstance(server.mcp.auth, MultiAuth)
    assert isinstance(server.mcp.auth.server, OwnerOAuthProvider)


EXTERNAL_MODULES = (external, external_budget, external_investec, external_investments, external_manual_accounts)


def test_every_external_route_has_a_tool() -> None:
    """Add a tool in the same change as a route. Only the markdown docs pages have none."""
    routes = {
        route.endpoint
        for module in EXTERNAL_MODULES
        for route in module.router.routes
        if not route.path.endswith("/docs")
    }
    missing = routes - set(TOOL_ROUTE_HANDLERS.values())
    assert sorted(route.__name__ for route in missing) == []
    assert set(TOOL_ROUTE_HANDLERS.values()) <= routes


def test_every_tool_is_registered() -> None:
    from fastmcp import FastMCP

    mcp = FastMCP("test")
    register_external_tools(mcp)
    assert {tool.name for tool in asyncio.run(mcp.list_tools())} == set(TOOL_ROUTE_HANDLERS)


# Options a tool leaves out on purpose.
NOT_IN_TOOLS = {
    "query",  # the raw query string passed through to Investec
    "created_from_correction",
}


@pytest.mark.parametrize("name", sorted(TOOL_ROUTE_HANDLERS))
def test_tools_offer_every_query_option_of_their_route(name) -> None:
    def options(function):
        return set(inspect.signature(function).parameters)

    bodies = {"db", "current_user", "body", "data", "request", "payload", "update"}
    assert options(TOOL_ROUTE_HANDLERS[name]) - bodies - NOT_IN_TOOLS <= options(getattr(external_tools, name))


@pytest.fixture
def owner(monkeypatch):
    """The tools run as this user, against the test database."""
    money = MoneyDb()
    monkeypatch.setattr(external_tools, "require_mcp_user", lambda: money.user)
    monkeypatch.setattr(external_tools, "SessionLocal", lambda: contextlib.nullcontext(money.db))
    return money


def test_cover_tools_can_move_a_cover_and_find_waiting_debits(owner) -> None:
    first, second = owner.debit(50, "gifts"), owner.debit(60, "gifts")
    credit = owner.credit(50, "reimbursements")
    link = external_tools.post_transaction_link(first.id, credit.id)
    moved = external_tools.patch_transaction_link(link["link_id"], debit_transaction_id=second.id)
    assert (moved["debit_transaction_id"], moved["amount"]) == (second.id, 50)
    external_tools.patch_waiting_for_cover(first.id, True, "Keean")
    waiting = external_tools.list_transactions(waiting_for_cover=True)["transactions"]
    assert [row["id"] for row in waiting] == [first.id]


def test_receiving_account_tool_needs_one_clear_choice(owner) -> None:
    debit = owner.debit(50, None)
    assert external_tools.patch_receiving_account(debit.id)["error"]["code"] == "bad_request"
    assert external_tools.patch_receiving_account(debit.id, owner.loan.id, automatic=True)["error"]
    external_tools.patch_receiving_account(debit.id, owner.loan.id)
    assert (debit.receiving_account_id, debit.category) == (owner.loan.id, "loan_repayment")
    external_tools.patch_receiving_account(debit.id, not_my_account=True)
    assert (debit.receiving_account_id, debit.receiving_account_source) == (None, "user")
    external_tools.patch_receiving_account(debit.id, automatic=True)
    assert debit.receiving_account_source is None


def test_pdf_tool_returns_the_file(owner) -> None:
    result = external_tools.budget_period_pdf(2027, 1)
    assert (result["filename"], result["content_type"]) == ("budgethq-2027-01.pdf", "application/pdf")
    assert base64.b64decode(result["content_base64"]).startswith(b"%PDF")


def test_note_hidden_review_and_duplicate_tools(owner) -> None:
    txn = owner.debit(25, "groceries", hidden=True)
    noted = external_tools.patch_transaction_note(txn.id, "Petty cash")
    assert noted["note"] == "Petty cash"
    kept = external_tools.review_hidden_transactions("keep_hidden", [txn.id])
    assert kept["action"] == "keep_hidden" and kept["count"] == 1
    original = owner.debit(30, "dining_takeaways", day="2027-01-08")
    flagged = owner.debit(30, "dining_takeaways", day="2027-01-08")
    flagged.possible_duplicate_of_id = original.id
    owner.db.flush()
    cleared = external_tools.delete_duplicate_warning(flagged.id)
    assert cleared["possible_duplicate_of_id"] is None


def test_rule_tool_changes_only_what_it_is_given(owner) -> None:
    rule = external_tools.post_rule("spar", "groceries", account_id=owner.daily.id, amount_min=5)
    changed = external_tools.patch_rule(rule["id"], is_active=False, clear=["account_id"])
    assert (changed["is_active"], changed["account_id"], changed["amount_min"]) == (False, None, 5)
    assert external_tools.list_rules()["rules"][0]["pattern"] == "spar"
    assert external_tools.delete_rule(rule["id"])["deleted"] is True


def test_mcp_oauth_models_use_expected_tables() -> None:
    from app.models import McpOAuthClient, McpOAuthGrant

    assert McpOAuthClient.__tablename__ == "mcp_oauth_clients"
    assert McpOAuthGrant.__tablename__ == "mcp_oauth_grants"