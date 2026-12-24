import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from fastapi import FastAPI, Request
from fastapi.exceptions import HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from .config import get_settings
from .logging_config import configure_logging

configure_logging()

from .middleware.request_id import RequestIDMiddleware
from .middleware.logging import RequestLoggingMiddleware

# Import all routers
from .routers.auth import router as auth_router
from .routers.budget import router as budget_router
from .routers.emergency import router as emergency_router
from .routers.retirement import router as retirement_router
from .routers.portfolio import router as portfolio_router
from .routers.tfsa import router as tfsa_router
from .routers.etf import router as etf_router
from .routers.etf_transactions import router as etf_transactions_router
from .routers.sheets import router as sheets_router
from .routers.bonds import router as bonds_router
from .routers.bond_transactions import router as bond_transactions_router
from .routers.analytics import router as analytics_router
from .routers.admin import router as admin_router
from .routers.calculations import router as calculations_router
from .routers.payslip import router as payslip_router
from .routers.salary import router as salary_router
from .routers.investec import router as investec_router
from .routers.manual_accounts import router as manual_accounts_router
from .routers.investments import router as investments_router
from .routers.portfolio_cash import router as portfolio_cash_router
from .routers.investments_v2 import router as investments_v2_router
from .routers.external import router as external_router
from .routers.external_investments import router as external_investments_router
from .routers.external_budget import router as external_budget_router
from .routers.external_manual_accounts import router as external_manual_accounts_router
from .routers.external_investec import router as external_investec_router
from .routers.telegram_investec import router as telegram_investec_router

from . import database, models  # noqa: E402
from .scheduler import start_scheduler, stop_scheduler, sync_all_prices  # noqa: E402
from .telegram_registration import ensure_telegram_webhooks  # noqa: E402
from .routers.auth import _telegram_set_webhook  # noqa: E402

# Initialize DB
# Note: Database tables are now managed by Alembic migrations
# Run: docker-compose exec backend alembic upgrade head
# models.Base.metadata.create_all(bind=database.engine)


def _load_users_for_telegram_webhooks():
    db = database.SessionLocal()
    try:
        return db.query(models.User).all()
    finally:
        db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage application lifecycle - start/stop background tasks."""
    database.check_postgres_connection()
    settings = get_settings()
    # Startup: Start the price sync scheduler
    start_scheduler()
    # Run initial sync in the background so /api/health answers immediately;
    # slow Google API calls must not gate startup or the panel's health poll.
    initial_sync = asyncio.create_task(sync_all_prices())
    telegram_webhooks = asyncio.create_task(
        ensure_telegram_webhooks(
            _load_users_for_telegram_webhooks,
            settings.public_base_url,
            _telegram_set_webhook,
            asyncio.sleep,
        )
    )
    yield
    # Shutdown: Stop the scheduler
    stop_scheduler()
    initial_sync.cancel()
    telegram_webhooks.cancel()
    with suppress(asyncio.CancelledError, Exception):
        await initial_sync
    with suppress(asyncio.CancelledError, Exception):
        await telegram_webhooks


app = FastAPI(lifespan=lifespan)
logger = logging.getLogger(__name__)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """Log unhandled exceptions with traceback. Preserve HTTPException behavior."""
    if isinstance(exc, HTTPException):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
    request_id = getattr(request.state, "request_id", None)
    logger.exception(
        "Unhandled exception: %s: %s",
        type(exc).__name__,
        str(exc),
        extra={"request_id": request_id, "path": request.url.path, "method": request.method},
    )
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
    )


# Request ID first (runs last in stack = first to execute)
app.add_middleware(RequestIDMiddleware)
app.add_middleware(RequestLoggingMiddleware)

# CORS configuration (explicit allowlist; same-origin deployments need none)
_cors_origins = get_settings().cors_origin_list
if _cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )


@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


# Register all routers
app.include_router(auth_router, prefix="/api")
app.include_router(budget_router, prefix="/api")
app.include_router(emergency_router, prefix="/api")
app.include_router(retirement_router, prefix="/api")
app.include_router(portfolio_router, prefix="/api")
app.include_router(tfsa_router, prefix="/api")
app.include_router(etf_router, prefix="/api")
app.include_router(etf_transactions_router, prefix="/api")
app.include_router(sheets_router, prefix="/api")
app.include_router(bonds_router, prefix="/api")
app.include_router(bond_transactions_router, prefix="/api")
app.include_router(analytics_router, prefix="/api")
app.include_router(admin_router, prefix="/api")
app.include_router(calculations_router, prefix="/api")
app.include_router(payslip_router, prefix="/api/payslip", tags=["payslip"])
app.include_router(salary_router, prefix="/api")
app.include_router(investec_router)
app.include_router(manual_accounts_router, prefix="/api")
app.include_router(investments_router, prefix="/api")
app.include_router(portfolio_cash_router, prefix="/api")
app.include_router(investments_v2_router, prefix="/api")
app.include_router(external_router, prefix="/api")
app.include_router(external_investments_router, prefix="/api")
app.include_router(external_budget_router, prefix="/api")
app.include_router(external_manual_accounts_router, prefix="/api")
app.include_router(external_investec_router, prefix="/api")
app.include_router(telegram_investec_router, prefix="/api")

