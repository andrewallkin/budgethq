"""Unit tests for per-period budget resolution."""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.budget_plans import choose_plan


TODAY = date(2026, 1, 15)


class TestChoosePlan:
    def test_unsaved_next_period_inherits_current(self):
        choice = choose_plan([(2026, 1)], 2026, 2, 1, TODAY)
        assert choice.plan_source == "inherited"
        assert (choice.source_year, choice.source_month) == (2026, 1)
        assert choice.editable is True

    def test_saved_future_period_does_not_follow_later_current_edits(self):
        choice = choose_plan([(2026, 1), (2026, 2)], 2026, 3, 1, TODAY)
        assert choice.plan_source == "inherited"
        assert (choice.source_year, choice.source_month) == (2026, 2)

        february = choose_plan([(2026, 1), (2026, 2)], 2026, 2, 1, TODAY)
        assert february.plan_source == "saved"
        assert (february.source_year, february.source_month) == (2026, 2)

    def test_gap_before_a_later_saved_period_keeps_the_earlier_plan(self):
        choice = choose_plan([(2026, 1), (2026, 3)], 2026, 2, 1, TODAY)
        assert choice.plan_source == "inherited"
        assert (choice.source_year, choice.source_month) == (2026, 1)

    def test_month_before_the_earliest_saved_plan_is_carried_back(self):
        choice = choose_plan([(2026, 1)], 2025, 12, 1, TODAY)
        assert choice.plan_source == "carried_back"
        assert (choice.source_year, choice.source_month) == (2026, 1)
        assert choice.editable is False

    def test_carried_back_stays_on_the_earliest_plan_after_later_saves(self):
        choice = choose_plan([(2026, 1), (2026, 2)], 2025, 11, 1, TODAY)
        assert choice.plan_source == "carried_back"
        assert (choice.source_year, choice.source_month) == (2026, 1)
        assert choice.editable is False

    def test_no_saved_plan_is_empty_and_current_is_editable(self):
        choice = choose_plan([], 2026, 1, 1, TODAY)
        assert choice.plan_source == "empty"
        assert choice.source_year is None
        assert choice.editable is True

    def test_finished_period_is_not_editable_even_when_saved(self):
        choice = choose_plan([(2025, 12)], 2025, 12, 1, TODAY)
        assert choice.plan_source == "saved"
        assert choice.editable is False

    def test_current_saved_period_is_editable(self):
        choice = choose_plan([(2026, 1)], 2026, 1, 1, TODAY)
        assert choice.plan_source == "saved"
        assert choice.editable is True
