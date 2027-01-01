"""Issues #123 and #126 phase 1: matching the Investec feed on its own fields."""
import sys
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app.investec_matching import EXACT, NATIVE, REISSUED, match_posted_batch
from app.investec_reconcile import compare_feed, hidden_pairs
from app.investec_sync import _ingest_posted_transactions

WINDOW = ("2026-12-20", "2027-01-01")


def _feed(day="2026-12-30", native="B", order=2752, running=500.0, **extra):
    return {
        "accountId": "acc-1",
        "type": "DEBIT",
        "amount": 1575.0,
        "description": "LUNGI",
        "transactionDate": day,
        "postingDate": day,
        "valueDate": day,
        "uuid": native,
        "postedOrder": order,
        "runningBalance": running,
        **extra,
    }


def _row(id=1, day="2026-12-30", native="A", order=2750, running=900.0, **extra):
    moment = datetime.strptime(day, "%Y-%m-%d")
    values = dict(
        id=id,
        user_id=1,
        transaction_type="DEBIT",
        amount=1575.0,
        description="LUNGI",
        transaction_date=moment,
        posting_date=moment,
        value_date=moment,
        investec_native_uuid=native,
        investec_posted_order=order,
        investec_uuid=f"stored-{id}",
        occurrence_index=1,
        running_balance=running,
        hidden=False,
        category="household_home",
        note="keep me",
    )
    values.update(extra)
    return SimpleNamespace(**values)


def _match(feed, rows, window=WINDOW):
    return match_posted_batch(feed, rows, *window)


def test_native_id_wins():
    row = _row(native="B")
    assert _match([_feed()], [row])[0].kind == NATIVE


def test_reissued_row_matches_even_when_the_label_and_description_change():
    row = _row()
    [match] = _match([_feed(description="Expanded text", transactionType="Deposits")], [row])
    assert (match.row, match.kind) == (row, REISSUED)


def test_description_never_changes_the_result():
    for text in ("LUNGI", "SOMETHING ELSE", ""):
        row = _row()
        assert _match([_feed(description=text)], [row])[0].row is row


def test_credit_never_matches_debit():
    assert _match([_feed(type="CREDIT")], [_row()])[0].row is None


def test_second_genuine_same_day_payment_is_new():
    row = _row()
    results = _match([_feed(native="A", order=2750), _feed(native="B")], [row])
    assert [m.row for m in results] == [row, None]


def test_two_stored_copies_and_one_new_id_is_covered_not_merged():
    [match] = _match([_feed(native="C")], [_row(1), _row(2, native="B2", order=2751, running=800.0)])
    assert match.row is None
    assert match.ambiguous and match.covered


def test_shifted_date_matches_when_the_old_row_left_the_feed():
    row = _row(day="2026-12-28")
    [match] = _match([_feed(day="2026-12-30")], [row])
    assert (match.row, match.kind) == (row, REISSUED)


def test_three_day_shift_does_not_match():
    assert _match([_feed(day="2026-12-30")], [_row(day="2026-12-27")])[0].row is None


def test_real_transfers_on_different_days_stay_separate_when_the_first_was_not_fetched():
    monday = _row(day="2026-12-28", amount=5000.0)
    wednesday = _feed(day="2026-12-30", amount=5000.0)
    [match] = _match([wednesday], [monday], ("2026-12-29", "2026-12-30"))
    assert match.row is None and not match.candidates


def test_two_real_transfers_on_the_same_day_keep_their_own_rows():
    rows = [_row(836, native="X", order=1), _row(837, native="Y", order=2)]
    results = _match([_feed(native="X", order=1), _feed(native="Y", order=2)], rows)
    assert [m.row.id for m in results] == [836, 837]


def test_several_date_shifted_candidates_are_ambiguous():
    rows = [_row(1, day="2026-12-28"), _row(2, day="2026-12-29", native="A2", order=2751, running=800.0)]
    [match] = _match([_feed(day="2026-12-30")], rows)
    assert match.row is None and len(match.candidates) == 2 and not match.covered


def test_running_balance_narrows_several_candidates():
    rows = [_row(1, day="2026-12-28"), _row(2, day="2026-12-29", native="A2", order=2751, running=500.0)]
    assert _match([_feed(day="2026-12-30")], rows)[0].row is rows[1]


def test_leftover_of_a_cleaned_up_pair_does_not_swallow_the_next_payment():
    visible = _row(1477)
    hidden = _row(1491, native="B", order=2752, running=500.0, hidden=True)
    feed = [_feed(), _feed(day="2026-12-31", native="NEW", order=1, running=100.0)]
    results = _match(feed, [visible, hidden])
    assert results[0].row is hidden
    assert results[1].row is None


def test_legacy_rows_pair_in_order():
    rows = [_row(1, native=None, order=None, running=None), _row(2, native=None, order=None, running=None)]
    results = _match([_feed(native="X", order=1), _feed(native="Y", order=2)], rows)
    assert [(m.row.id, m.kind) for m in results] == [(1, EXACT), (2, EXACT)]


def _ingest(feed, rows, mode, taken=False):
    db = MagicMock()
    user = SimpleNamespace(id=1, pending_hold_expiry_days=14)
    account = SimpleNamespace(id=10, investec_account_id="acc-1")
    with patch("app.investec_sync._posted_rows_for_account", return_value=rows), \
         patch("app.investec_sync.get_settings", return_value=SimpleNamespace(investec_sync_merge_mode=mode)), \
         patch("app.investec_sync.apply_pending_annotations_to_posted"), \
         patch("app.investec_sync.rule_matching.get_matching_rule", return_value=None), \
         patch("app.investec_sync._native_id_taken", return_value=taken):
        return _ingest_posted_transactions(db, user, account, feed, [], *WINDOW)[0]


def test_apply_mode_refreshes_identity_and_keeps_user_data():
    row = _row(hidden=True)
    feed = [_feed(description="Expanded text")]
    assert _ingest(feed, [row], "apply") == 0
    assert (row.investec_native_uuid, row.investec_posted_order, row.running_balance) == ("B", 2752, 500.0)
    assert row.description == "Expanded text"
    assert (row.category, row.note, row.hidden) == ("household_home", "keep me", True)
    assert _ingest(feed, [row], "apply") == 0


def test_log_only_mode_changes_nothing_on_the_stored_row_and_still_inserts():
    row = _row()
    assert _ingest([_feed()], [row], "log_only") == 1
    assert (row.investec_native_uuid, row.running_balance) == ("A", 900.0)


def test_inserted_possible_duplicate_points_at_the_stored_row():
    db = MagicMock()
    with patch("app.investec_sync.apply_pending_annotations_to_posted"), \
         patch("app.investec_sync._posted_rows_for_account", return_value=[_row(7)]), \
         patch("app.investec_sync.get_settings", return_value=SimpleNamespace(investec_sync_merge_mode="log_only")), \
         patch("app.investec_sync.rule_matching.get_matching_rule", return_value=None), \
         patch("app.investec_sync._native_id_taken", return_value=False):
        _ingest_posted_transactions(
            db, SimpleNamespace(id=1, pending_hold_expiry_days=14),
            SimpleNamespace(id=10, investec_account_id="acc-1"), [_feed()], [], *WINDOW,
        )
    assert db.add.call_args_list[0].args[0].possible_duplicate_of_id == 7


def test_native_id_held_by_another_row_is_never_overwritten_or_inserted():
    row = _row()
    assert _ingest([_feed()], [row], "apply", taken=True) == 0
    assert row.investec_native_uuid == "A"
    assert row.running_balance == 900.0


def test_native_id_held_by_a_hidden_duplicate_matches_that_row():
    visible, hidden = _row(1), _row(2, native="B", order=2752, hidden=True)
    assert _ingest([_feed()], [visible, hidden], "apply") == 0
    assert visible.investec_native_uuid == "A"


def _compare(feed, rows):
    day = date(2026, 12, 30)
    return compare_feed(feed, rows, day, day, date(2026, 12, 23), date(2027, 1, 1))


def test_reconcile_in_sync():
    result = _compare([_feed()], [_row(native="B", running=500.0)])
    assert result["in_sync"] is True
    assert (result["feed_count"], result["db_count"]) == (1, 1)
    assert result["running_balance_mismatches"] == []


def test_reconcile_reports_extra_and_missing():
    result = _compare([_feed()], [_row(1, native="B"), _row(2, native="C", order=9, running=1.0)])
    assert [r["transaction_id"] for r in result["extra_in_budgethq"]] == [2]
    assert result["in_sync"] is False
    assert len(_compare([_feed()], [])["missing_from_budgethq"]) == 1


def test_reconcile_shows_which_row_of_a_hidden_pair_holds_the_final_id():
    visible = _row(1477)
    hidden = _row(1491, native="B", hidden=True)
    result = _compare([_feed()], [visible])
    assert result["in_sync"] is False  # the stored balance is out of date
    assert result["running_balance_mismatches"][0]["investec_running_balance"] == pytest.approx(500.0)
    day = date(2026, 12, 30)
    [pair] = hidden_pairs([_feed()], [visible], [hidden], day, day)
    assert pair["visible"]["transaction_id"] == 1477
    assert pair["hidden"]["transaction_id"] == 1491
    assert pair["final_id_held_by"] == "hidden"
