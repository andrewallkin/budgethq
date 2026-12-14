"""
Background scheduler for periodic ETF price updates and historical tracking.
- Fetches prices from Google Sheets every 5 minutes
- Records hourly portfolio snapshots
- Creates daily and monthly summaries
- Cleans up old hourly data
"""

import logging
from datetime import datetime, timezone
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy.orm import Session

from .database import SessionLocal
from .sheets_service import get_sheets_service
from .utils import get_sast_now
from . import models
from . import history
from .investec_sync import sync_investec_accounts, sync_investec_transactions
from .services.sygnia import run_scheduled_sygnia_sync
from .telegram_registration import expire_due_movements, movement_edit_bubble


# Initialize logger
logger = logging.getLogger(__name__)

# Global scheduler instance
scheduler: AsyncIOScheduler = None

# Track last sync time globally
last_sync_time: datetime = None


def get_last_sync_time() -> datetime:
    """Get the last successful sync time."""
    global last_sync_time
    return last_sync_time


def set_last_sync_time(time: datetime = None):
    """Set the last sync time. If no time provided, uses current UTC time."""
    global last_sync_time
    last_sync_time = time if time else get_sast_now()


async def sync_all_prices():
    """
    Background task to sync prices from each user's Google Sheets.
    This runs every 5 minutes and processes each user individually.
    """
    import time
    global last_sync_time

    job_name = "price_sync"
    start = time.monotonic()
    logger.info("Job started: %s", job_name, extra={"job": job_name})

    # Always update last sync time, even if no prices found
    now = get_sast_now()
    last_sync_time = now

    # Create database session
    db: Session = SessionLocal()

    try:
        # Get all user/portfolio pairs that have ETF holdings.
        portfolio_rows = db.query(
            models.ETFHolding.user_id,
            models.ETFHolding.portfolio_id,
        ).distinct().all()

        if not portfolio_rows:
            duration_ms = int((time.monotonic() - start) * 1000)
            logger.info(
                "Job completed: %s",
                job_name,
                extra={"job": job_name, "duration_ms": duration_ms, "result": "no_users"},
            )
            return

        total_updated = 0

        for user_id, portfolio_id in portfolio_rows:
            try:
                sheets_service = get_sheets_service(user_id, portfolio_id)

                if not sheets_service.is_available():
                    logger.warning(
                        "Google Sheets service not available, skipping",
                        extra={"user_id": user_id, "job": job_name},
                    )
                    continue

                # Get prices from this user's sheet
                user_prices = sheets_service.get_all_etf_prices()

                if not user_prices:
                    logger.debug("No prices found", extra={"user_id": user_id})
                    continue

                prices_map = {p['jse_ticker']: p['current_price'] for p in user_prices}

                # Update only this portfolio's holdings.
                user_holdings = db.query(models.ETFHolding).filter(
                    models.ETFHolding.user_id == user_id,
                    models.ETFHolding.portfolio_id == portfolio_id,
                ).all()

                user_updated = 0
                for holding in user_holdings:
                    if holding.jse_ticker in prices_map:
                        new_price = prices_map[holding.jse_ticker]
                        if new_price is not None:
                            holding.current_price = new_price
                            holding.price_updated_at = now
                            user_updated += 1

                logger.debug(
                    "Holdings updated",
                    extra={"user_id": user_id, "portfolio_id": portfolio_id, "holdings_updated": user_updated},
                )
                total_updated += user_updated

            except Exception as e:
                logger.exception(
                    "Price sync for user failed: %s: %s",
                    type(e).__name__,
                    e,
                    extra={"user_id": user_id, "portfolio_id": portfolio_id, "job": job_name},
                )
                continue

        db.commit()
        duration_ms = int((time.monotonic() - start) * 1000)
        logger.info(
            "Job completed: %s",
            job_name,
            extra={
                "job": job_name,
                "duration_ms": duration_ms,
                "holdings_updated": total_updated,
                "portfolio_syncs_processed": len(portfolio_rows),
            },
        )

    except Exception as e:
        logger.exception(
            "Job failed: %s: %s: %s",
            job_name,
            type(e).__name__,
            e,
            extra={"job": job_name},
        )
        db.rollback()
    finally:
        db.close()


async def record_hourly_snapshot():
    """
    Record hourly snapshots of ETF prices and portfolio values.
    Runs every hour on the hour.
    """
    import time
    job_name = "hourly_snapshot"
    start = time.monotonic()
    logger.info("Job started: %s", job_name, extra={"job": job_name})
    
    db: Session = SessionLocal()
    
    try:
        stats = history.record_hourly_snapshot(db)
        duration_ms = int((time.monotonic() - start) * 1000)
        logger.info(
            "Job completed: %s",
            job_name,
            extra={
                "job": job_name,
                "duration_ms": duration_ms,
                "prices_recorded": stats.get("prices_recorded", 0),
                "portfolios_processed": stats.get("portfolios_processed", 0),
                "holdings_recorded": stats.get("holdings_recorded", 0),
            },
        )
    except Exception as e:
        logger.exception(
            "Job failed: %s: %s: %s",
            job_name,
            type(e).__name__,
            e,
            extra={"job": job_name},
        )
        db.rollback()
    finally:
        db.close()


async def create_daily_summary():
    """
    Create end-of-day summary from hourly snapshots.
    Runs daily at 17:30 SAST (15:30 UTC) after JSE market close.
    """
    import time
    job_name = "daily_summary"
    start = time.monotonic()
    logger.info("Job started: %s", job_name, extra={"job": job_name})
    
    db: Session = SessionLocal()
    
    try:
        stats = history.create_daily_summary(db)
        duration_ms = int((time.monotonic() - start) * 1000)
        logger.info(
            "Job completed: %s",
            job_name,
            extra={
                "job": job_name,
                "duration_ms": duration_ms,
                "summaries_created": stats.get("summaries_created", 0),
            },
        )
    except Exception as e:
        logger.exception(
            "Job failed: %s: %s: %s",
            job_name,
            type(e).__name__,
            e,
            extra={"job": job_name},
        )
        db.rollback()
    finally:
        db.close()


async def create_monthly_summary():
    """
    Create monthly summary from daily summaries for the previous month.
    Runs on the 1st of each month at 00:00 UTC.
    """
    import time
    job_name = "monthly_summary"
    start = time.monotonic()
    logger.info("Job started: %s", job_name, extra={"job": job_name})
    
    db: Session = SessionLocal()
    
    try:
        # Get previous month
        now = get_sast_now()
        if now.month == 1:
            year = now.year - 1
            month = 12
        else:
            year = now.year
            month = now.month - 1
        
        stats = history.create_monthly_summary(db, year, month)
        duration_ms = int((time.monotonic() - start) * 1000)
        logger.info(
            "Job completed: %s",
            job_name,
            extra={
                "job": job_name,
                "duration_ms": duration_ms,
                "summaries_created": stats.get("summaries_created", 0),
                "year": year,
                "month": month,
            },
        )
    except Exception as e:
        logger.exception(
            "Job failed: %s: %s: %s",
            job_name,
            type(e).__name__,
            e,
            extra={"job": job_name},
        )
        db.rollback()
    finally:
        db.close()


async def expire_investec_approvals():
    """Mark expired pending movements and stale approved rows; update Telegram bubbles."""
    import time
    from datetime import timezone

    job_name = "expire_investec_approvals"
    start = time.monotonic()

    db: Session = SessionLocal()
    now = datetime.now(timezone.utc)

    try:
        def edit_bubble(movement, state):
            movement_edit_bubble(db, movement, state)

        expired, failed = expire_due_movements(db, now, edit_bubble)
        if expired or failed:
            duration_ms = int((time.monotonic() - start) * 1000)
            logger.info(
                "Job completed: %s expired=%s failed=%s",
                job_name,
                expired,
                failed,
                extra={
                    "job": job_name,
                    "duration_ms": duration_ms,
                    "expired": expired,
                    "failed": failed,
                },
            )
    except Exception as e:
        logger.exception(
            "Job failed: %s: %s: %s",
            job_name,
            type(e).__name__,
            e,
            extra={"job": job_name},
        )
        db.rollback()
    finally:
        db.close()


async def cleanup_old_data():
    """
    Clean up old hourly data (older than 90 days).
    Runs weekly on Sunday at 03:00 SAST (01:00 UTC).
    """
    import time
    job_name = "cleanup_old_data"
    start = time.monotonic()
    logger.info("Job started: %s", job_name, extra={"job": job_name})
    
    db: Session = SessionLocal()
    
    try:
        stats = history.cleanup_old_hourly_data(db, retention_days=90)
        duration_ms = int((time.monotonic() - start) * 1000)
        logger.info(
            "Job completed: %s",
            job_name,
            extra={
                "job": job_name,
                "duration_ms": duration_ms,
                "portfolio_deleted": stats.get("portfolio_deleted", 0),
                "holding_deleted": stats.get("holding_deleted", 0),
                "price_deleted": stats.get("price_deleted", 0),
            },
        )
    except Exception as e:
        logger.exception(
            "Job failed: %s: %s: %s",
            job_name,
            type(e).__name__,
            e,
            extra={"job": job_name},
        )
        db.rollback()
    finally:
        db.close()


def start_scheduler():
    """Start the background scheduler."""
    global scheduler
    
    if scheduler is not None:
        logger.warning("Scheduler already running")
        return
    
    scheduler = AsyncIOScheduler()
    
    # Job 1: Sync prices every 5 minutes (on the clock: :00, :05, :10...)
    scheduler.add_job(
        sync_all_prices,
        trigger=CronTrigger(minute='*/5'),
        id='sync_etf_prices',
        name='Sync ETF prices from Google Sheets',
        replace_existing=True
    )
    
    # Job 2: Record snapshot every hour on the hour
    scheduler.add_job(
        record_hourly_snapshot,
        trigger=CronTrigger(minute='0'),
        id='record_hourly_snapshot',
        name='Record portfolio snapshot',
        replace_existing=True
    )
    
    # Job 3: Create daily summary at 17:30 SAST (15:30 UTC) after JSE close
    scheduler.add_job(
        create_daily_summary,
        trigger=CronTrigger(hour=15, minute=30),  # 15:30 UTC = 17:30 SAST
        id='create_daily_summary',
        name='Create daily portfolio summary',
        replace_existing=True
    )
    
    # Job 4: Create monthly summary on 1st of each month at midnight UTC
    scheduler.add_job(
        create_monthly_summary,
        trigger=CronTrigger(day=1, hour=0, minute=0),
        id='create_monthly_summary',
        name='Create monthly portfolio summary',
        replace_existing=True
    )
    
    # Job 5: Cleanup old data every Sunday at 01:00 UTC (03:00 SAST)
    scheduler.add_job(
        cleanup_old_data,
        trigger=CronTrigger(day_of_week='sun', hour=1, minute=0),
        id='cleanup_old_data',
        name='Clean up old hourly data (90 day retention)',
        replace_existing=True
    )

    # Job 6: Sync Investec account balances every hour
    scheduler.add_job(
        sync_investec_accounts,
        trigger=CronTrigger(hour='*/1'),
        id='sync_investec_accounts',
        name='Sync Investec account balances',
        replace_existing=True
    )

    # Job 7: Sync Investec transactions every 15 minutes
    scheduler.add_job(
        sync_investec_transactions,
        trigger=CronTrigger(minute='*/15'),
        id='sync_investec_transactions',
        name='Sync Investec transactions',
        replace_existing=True
    )

    # Job 8: Sync Sygnia accounts daily at 05:00 SAST (03:00 UTC)
    scheduler.add_job(
        run_scheduled_sygnia_sync,
        trigger=CronTrigger(hour=3, minute=0),  # 03:00 UTC = 05:00 SAST
        id='sygnia_daily_sync',
        name='Sync Sygnia investment accounts',
        replace_existing=True
    )

    # Job 9: Expire Investec Telegram approvals every 5 minutes.
    # Pending approvals last 15 minutes, so this still closes them soon after
    # they lapse. A stuck approved row (no Investec response for 2 minutes)
    # is marked failed on the next run.
    scheduler.add_job(
        expire_investec_approvals,
        trigger=IntervalTrigger(minutes=5),
        id='expire_investec_approvals',
        name='Expire Investec movement approvals',
        replace_existing=True,
    )

    scheduler.start()

    logger.info("Background scheduler started with the following jobs:")
    logger.info("  - Price sync: every 5 minutes (on the clock)")
    logger.info("  - Portfolio snapshot: every hour (on the clock)")
    logger.info("  - Daily summary: daily at 17:30 SAST (15:30 UTC)")
    logger.info("  - Monthly summary: 1st of month at 00:00 UTC")
    logger.info("  - Data cleanup: Sundays at 03:00 SAST (01:00 UTC)")
    logger.info("  - Investec account sync: every hour")
    logger.info("  - Investec transaction sync: every 15 minutes")
    logger.info("  - Sygnia account sync: daily at 05:00 SAST (03:00 UTC)")
    logger.info("  - Investec approval expiry: every 5 minutes")


def stop_scheduler():
    """Stop the background scheduler."""
    global scheduler
    
    if scheduler:
        scheduler.shutdown()
        scheduler = None
        logger.info("Background scheduler stopped")

