"""Custom budget period helpers."""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.budget_period import period_key_for, periods_overlap


def test_period_key_pads_month():
    assert period_key_for(2026, 1) == "2026-01"
    assert period_key_for(2026, 12) == "2026-12"


def test_periods_overlap_detects_shared_days():
    assert periods_overlap(date(2026, 12, 15), date(2027, 1, 24), date(2027, 1, 22), date(2027, 2, 21))
    assert not periods_overlap(date(2026, 12, 15), date(2027, 1, 21), date(2027, 1, 22), date(2027, 2, 21))
