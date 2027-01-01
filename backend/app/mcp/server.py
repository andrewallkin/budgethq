from __future__ import annotations

import re

from fastmcp import FastMCP
from fastmcp.server.auth import MultiAuth
from fastmcp.server.auth.middleware import RequireAuthMiddleware
from mcp.server.sse import SseServerTransport
from starlette.responses import Response
from starlette.routing import Mount, Route
from starlette.types import Receive, Scope, Send

from app.config import get_settings
from app.mcp.external_tools import register_external_tools
from app.mcp.oauth_provider import SCOPE, OwnerOAuthProvider, metadata_url

INSTRUCTIONS = (
    "Tools for the connected BudgetHQ owner. Each tool returns the same JSON as the "
    "external API: investments_summary, investments_composition, categories, budget_summary, "
    "budget_comparison, list_transactions, get_transaction, "
    "patch_transactions_categories, patch_transaction_category, patch_transaction_hidden, "
    "post_apply_rules, post_transaction_link, patch_transaction_link, patch_waiting_for_cover, delete_transaction_link, list_manual_accounts, "
    "get_manual_account, post_manual_account, patch_manual_account, Investec banking tools, "
    "and Google Sheets investment tools (list_sheets_portfolios, holdings, trades, cash, "
    "prices, TFSA contributions, history, performance, rebalance). "
    "Sheets writes apply only to Google Sheets portfolios. Prefer create_sheets_transaction "
    "for share changes. Pass an explicit price_per_share from the broker; do not assume the "
    "Google Sheets mark. Use ticker (JSE:STX40 or NASDAQ:AAPL). If a buy ticker is new, pass "
    "etf_name and region so the holding and sheet row can be created. Sync prices before "
    "trusting sheet marks. TFSA deposits use save_sheets_tfsa_contributions. "
    "from_date is the external from query parameter. Do not invent transactions or balances. "
    "Money movements require Telegram approval after queueing; "
    "pending is not completed—verify with get_investec_movement. Do not use list_transactions "
    "as the primary source for live Investec movement verification."
)


def build_auth(base_url: str | None = None) -> MultiAuth:
    settings = get_settings()
    origin = (base_url or settings.mcp_oauth_base_url).rstrip("/")
    provider = OwnerOAuthProvider(origin)
    return MultiAuth(server=provider, verifiers=[], required_scopes=[SCOPE])


mcp = FastMCP(
    "budgethq",
    instructions=INSTRUCTIONS,
    auth=build_auth(),
)
register_external_tools(mcp)


class RewriteResourceMetadata:
    """Point ChatGPT at the protected-resource document served by this process."""

    def __init__(self, app, public_metadata_url: str) -> None:
        self.app = app
        self.public_metadata_url = public_metadata_url

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def send_wrapper(message: dict) -> None:
            if message["type"] == "http.response.start":
                headers = []
                for key, value in message.get("headers", []):
                    if key.lower() == b"www-authenticate":
                        text = re.sub(
                            r'resource_metadata="[^"]*"',
                            f'resource_metadata="{self.public_metadata_url}"',
                            value.decode(),
                        )
                        value = text.encode()
                    headers.append((key, value))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_wrapper)


def _mount_sse(app, server: FastMCP) -> None:
    message_path = "/messages/"
    sse = SseServerTransport(message_path)

    async def handle_sse(scope: Scope, receive: Receive, send: Send) -> Response:
        async with sse.connect_sse(scope, receive, send) as streams:
            await server._mcp_server.run(
                streams[0],
                streams[1],
                server._mcp_server.create_initialization_options(),
            )
        return Response()

    auth = server.auth
    resource_metadata = metadata_url(str(auth.base_url)) if auth is not None and auth.base_url else None
    scopes = list(auth.required_scopes or []) if auth is not None else []
    app.router.routes.append(
        Route(
            "/sse",
            endpoint=RequireAuthMiddleware(handle_sse, scopes, resource_metadata),
            methods=["GET"],
        )
    )
    app.router.routes.append(
        Mount(
            message_path,
            app=RequireAuthMiddleware(sse.handle_post_message, scopes, resource_metadata),
        )
    )


def build_http_app():
    settings = get_settings()
    app = mcp.http_app(transport="http", path="/mcp", stateless_http=True, json_response=True)
    _mount_sse(app, mcp)
    app.add_middleware(RewriteResourceMetadata, public_metadata_url=metadata_url(settings.mcp_oauth_base_url))
    return app


if __name__ == "__main__":
    import uvicorn

    settings = get_settings()
    uvicorn.run(build_http_app(), host=settings.app_host, port=settings.app_port)