"""Budget periods before 2027-01 are saved once and shown exactly as saved."""

from __future__ import annotations

from datetime import date

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from .budget_period import adjacent_period
from .legacy_budget_figures import (
    LegacyPeriod,
    api_comparison,
    api_safe_to_spend,
    earliest_transaction_date,
    page_figures,
    user_ids_with_transactions,
)
from .utils import get_sast_now

FIRST_LIVE_PERIOD = (2027, 1)
FIRST_FROZEN_PERIOD = (2026, 6)

_JSON = sa.JSON().with_variant(JSONB(), "postgresql")
FROZEN_PERIODS = sa.table(
    "frozen_budget_periods",
    sa.column("id", sa.Integer),
    sa.column("user_id", sa.Integer),
    sa.column("period_end_year", sa.Integer),
    sa.column("period_end_month", sa.Integer),
    sa.column("is_baseline", sa.Boolean),
    sa.column("payload", _JSON),
    sa.column("api_response", _JSON),
    sa.column("captured_at", sa.DateTime),
)


def is_before_live(year: int, month: int) -> bool:
    return (year, month) < FIRST_LIVE_PERIOD


def periods_to_save(earliest: date | None) -> list[tuple[int, int]]:
    """Every period with bank data up to the baseline, and at least 2026-06 onwards."""
    first = FIRST_FROZEN_PERIOD
    if earliest is not None:
        # A period ending next month may hold this date, never one before it.
        first = min(first, (earliest.year, earliest.month))
    periods = []
    current = first
    while current <= FIRST_LIVE_PERIOD:
        periods.append(current)
        current = adjacent_period(*current, 1)
    return periods


def capture_frozen_periods(conn) -> int:
    """Save each user's periods. Called once, by the migration that creates the table."""
    saved = 0
    for user_id in user_ids_with_transactions(conn):
        for year, month in periods_to_save(earliest_transaction_date(conn, user_id)):
            period = LegacyPeriod(conn, user_id, year, month)
            conn.execute(
                FROZEN_PERIODS.insert().values(
                    user_id=user_id,
                    period_end_year=year,
                    period_end_month=month,
                    is_baseline=(year, month) == FIRST_LIVE_PERIOD,
                    payload=page_figures(period),
                    api_response={
                        "comparison": api_comparison(period),
                        "safe_to_spend": api_safe_to_spend(period),
                    },
                    captured_at=get_sast_now(),
                )
            )
            saved += 1
    return saved
