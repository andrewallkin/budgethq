"""Phase 1 banking UI backend behaviour."""
import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app import models, transaction_mutations, transaction_notes
from app.budget_figures import period_figures
from app.pending_transactions import (
    apply_pending_annotations_to_posted,
    dismiss_pending,
    list_pending_annotations,
    restore_pending,
    upsert_pending_rows,
)
from app.transaction_notes import set_transaction_note

from tests.money_db import MoneyDb


def test_include_dismissed_filter_uses_pending_and_dismissed_only():
    db = MagicMock()
    query = MagicMock()
    db.query.return_value = query
    query.filter.return_value = query
    query.all.return_value = []

    from app.pending_transactions import list_pending_annotations

    list_pending_annotations(db, 1, include_dismissed=True)
    filter_args = [call.args[0] for call in query.filter.call_args_list]
    combined = " ".join(str(arg) for arg in filter_args).lower()
    assert "status in" in combined


def test_note_length_validation():
    with pytest.raises(HTTPException) as exc:
        transaction_notes.clean_transaction_note("x" * 256)
    assert exc.value.status_code == 422


def test_mark_hidden_reviewed_sets_timestamp():
    db = MagicMock()
    txn = MagicMock()
    txn.hidden = True
    txn.hidden_reviewed_at = None
    db.query.return_value.filter.return_value.all.return_value = [txn]
    transaction_mutations.mark_hidden_reviewed(db, 1, [5])
    assert txn.hidden_reviewed_at is not None
    db.commit.assert_called_once()


def test_restore_hidden_clears_flags():
    db = MagicMock()
    txn = MagicMock()
    txn.hidden = True
    txn.hidden_reviewed_at = object()
    db.query.return_value.filter.return_value.first.return_value = txn
    transaction_mutations.restore_hidden_transaction(db, 1, 5)
    assert txn.hidden is False
    assert txn.hidden_reviewed_at is None


def test_pending_general_note_carries_to_posted():
    money = MoneyDb()
    money.add(
        models.PendingTransactionAnnotation(
            user_id=money.user.id,
            account_id=money.daily.id,
            pending_key="carry-note",
            status="pending",
            note="Paid from Irregular Costs GoalSave",
            transaction_date=datetime(2027, 1, 1),
        )
    )
    money.debit(
        50,
        "groceries",
        day="2027-01-01",
        status="PENDING",
        investec_uuid="pending:carry-note",
        description="STATIONERY",
    )
    posted = money.debit(50, "groceries", day="2027-01-02", description="STATIONERY")
    apply_pending_annotations_to_posted(money.db, money.user, money.daily, posted)
    assert posted.note == "Paid from Irregular Costs GoalSave"


def test_dismiss_pending_keeps_description_in_list():
    money = MoneyDb()
    money.add(
        models.PendingTransactionAnnotation(
            user_id=money.user.id,
            account_id=money.daily.id,
            pending_key="dismiss-me",
            status="pending",
            transaction_date=datetime(2027, 1, 1),
        )
    )
    money.debit(
        424.28,
        day="2027-01-01",
        status="PENDING",
        investec_uuid="pending:dismiss-me",
        description="AE LONGSHIPS DR FC",
    )
    dismiss_pending(money.db, money.user.id, "dismiss-me")
    rows = list_pending_annotations(money.db, money.user.id, include_dismissed=True)
    dismissed = next(row for row in rows if row["pending_key"] == "dismiss-me")
    assert dismissed["description"] == "AE LONGSHIPS DR FC"
    assert dismissed["amount"] == pytest.approx(424.28)


def test_transaction_note_does_not_change_period_figures():
    money = MoneyDb(start_day=20)
    money.plan(2027, 1, ("groceries", 1000.0), period_start_date=datetime(2026, 12, 20).date(), period_end_date=datetime(2027, 1, 19).date())
    txn = money.debit(100, "groceries", day="2027-01-05")
    before = period_figures(money.db, money.user, 2027, 1)
    set_transaction_note(money.db, money.user.id, txn.id, "Paid from petty cash")
    after = period_figures(money.db, money.user, 2027, 1)
    assert before == after


def test_hidden_row_keeps_duplicate_target_in_serializer():
    money = MoneyDb()
    original = money.debit(100, "groceries", day="2027-01-01")
    hidden = money.debit(100, "groceries", day="2027-01-01", hidden=True, possible_duplicate_of_id=original.id)
    dup_id = transaction_mutations.open_duplicate_warning(hidden, {hidden.id})
    assert dup_id == original.id


def _hold_api_txn(money, description, amount=-80.0, day="2027-01-01", running_balance=None):
    payload = {
        "accountId": money.daily.investec_account_id,
        "status": "PENDING",
        "type": "DEBIT",
        "transactionType": "Card",
        "description": description,
        "amount": amount,
        "transactionDate": day,
    }
    if running_balance is not None:
        payload["runningBalance"] = running_balance
    return payload


def test_restore_then_sync_does_not_duplicate_pending_row():
    money = MoneyDb()
    api_txn = _hold_api_txn(money, "HOLD TO RESTORE")
    upsert_pending_rows(money.db, money.user, money.daily, [api_txn])
    annotation = money.db.query(models.PendingTransactionAnnotation).one()
    pending_key = annotation.pending_key
    dismiss_pending(money.db, money.user.id, pending_key)
    restore_pending(money.db, money.user.id, pending_key)
    before = (
        money.db.query(models.BankTransaction)
        .filter(models.BankTransaction.investec_uuid == f"pending:{pending_key}")
        .count()
    )
    assert before == 1
    upsert_pending_rows(money.db, money.user, money.daily, [api_txn])
    annotation = (
        money.db.query(models.PendingTransactionAnnotation)
        .filter(models.PendingTransactionAnnotation.pending_key == pending_key)
        .one()
    )
    pending_rows = (
        money.db.query(models.BankTransaction)
        .filter(models.BankTransaction.investec_uuid.like("pending:%"))
        .all()
    )
    assert annotation.status == "pending"
    assert len(pending_rows) == 1
    assert pending_rows[0].investec_uuid == f"pending:{pending_key}"


def test_two_identical_holds_same_day_keep_separate_running_balances():
    money = MoneyDb()
    description = "DUPLICATE MERCHANT HOLD"
    txns = [
        _hold_api_txn(money, description, amount=-40.0, running_balance=5000.0),
        _hold_api_txn(money, description, amount=-40.0, running_balance=4960.0),
    ]
    upsert_pending_rows(money.db, money.user, money.daily, txns)
    pending_rows = (
        money.db.query(models.BankTransaction)
        .filter(models.BankTransaction.investec_uuid.like("pending:%"))
        .order_by(models.BankTransaction.running_balance)
        .all()
    )
    assert len(pending_rows) == 2
    assert pending_rows[0].running_balance == pytest.approx(4960.0)
    assert pending_rows[1].running_balance == pytest.approx(5000.0)
    assert pending_rows[0].investec_uuid != pending_rows[1].investec_uuid


def test_dismissed_hold_annotation_applies_when_charge_posts():
    money = MoneyDb()
    money.add(
        models.PendingTransactionAnnotation(
            user_id=money.user.id,
            account_id=money.daily.id,
            pending_key="dismiss-then-post",
            status="pending",
            category="groceries",
            note="Kept note",
            transaction_date=datetime(2027, 1, 1),
        )
    )
    money.debit(
        -55,
        day="2027-01-01",
        status="PENDING",
        investec_uuid="pending:dismiss-then-post",
        description="OLD AUTH HOLD",
    )
    dismiss_pending(money.db, money.user.id, "dismiss-then-post")
    posted = money.debit(-55, "bills", day="2027-01-03", description="OLD AUTH HOLD", status="POSTED")
    apply_pending_annotations_to_posted(money.db, money.user, money.daily, posted)
    assert posted.category == "groceries"
    assert posted.note == "Kept note"
    annotation = (
        money.db.query(models.PendingTransactionAnnotation)
        .filter(models.PendingTransactionAnnotation.pending_key == "dismiss-then-post")
        .one()
    )
    assert annotation.status == "applied"
    assert annotation.matched_transaction_id == posted.id
    lingering = (
        money.db.query(models.BankTransaction)
        .filter(models.BankTransaction.investec_uuid.like("pending:dismiss-then-post%"))
        .count()
    )
    assert lingering == 0


def test_live_pending_wins_over_dismissed_when_charge_posts():
    money = MoneyDb()
    merchant = "COFFEE SHOP HOLD"
    live_txn = _hold_api_txn(money, merchant, amount=-30.0)
    dismissed_txn = _hold_api_txn(money, merchant, amount=-30.0, running_balance=100.0)
    upsert_pending_rows(money.db, money.user, money.daily, [live_txn, dismissed_txn])
    pending_rows = (
        money.db.query(models.BankTransaction)
        .filter(models.BankTransaction.investec_uuid.like("pending:%"))
        .all()
    )
    dismissed_row = next(
        row for row in pending_rows if row.running_balance is not None and abs(row.running_balance - 100.0) < 0.001
    )
    live_row = next(row for row in pending_rows if row.id != dismissed_row.id)
    dismissed_key = dismissed_row.investec_uuid.removeprefix("pending:")
    live_key = live_row.investec_uuid.removeprefix("pending:")
    money.db.query(models.PendingTransactionAnnotation).filter(
        models.PendingTransactionAnnotation.pending_key == dismissed_key
    ).update({"category": "bills", "note": "wrong hold"})
    money.db.query(models.PendingTransactionAnnotation).filter(
        models.PendingTransactionAnnotation.pending_key == live_key
    ).update({"category": "groceries", "note": "right hold", "waiting_for_cover": True})
    money.db.commit()
    dismiss_pending(money.db, money.user.id, dismissed_key)
    posted = money.debit(-30, "uncategorized", day="2027-01-03", description=merchant, status="POSTED")
    apply_pending_annotations_to_posted(money.db, money.user, money.daily, posted)
    assert posted.category == "groceries"
    assert posted.note == "right hold"
    assert posted.waiting_for_cover is True
    applied = (
        money.db.query(models.PendingTransactionAnnotation)
        .filter(models.PendingTransactionAnnotation.status == "applied")
        .one()
    )
    assert applied.pending_key == live_key


def test_restore_applied_pending_rejects_without_changes():
    money = MoneyDb()
    posted = money.debit(55, "groceries", day="2027-01-03")
    money.add(
        models.PendingTransactionAnnotation(
            user_id=money.user.id,
            account_id=money.daily.id,
            pending_key="already-posted",
            status="applied",
            matched_transaction_id=posted.id,
            held_description="OLD HOLD",
            held_amount=-55.0,
            held_transaction_type="DEBIT",
        )
    )
    with pytest.raises(HTTPException) as exc:
        restore_pending(money.db, money.user.id, "already-posted")
    assert exc.value.status_code == 400
    annotation = money.db.query(models.PendingTransactionAnnotation).one()
    assert annotation.status == "applied"
    assert (
        money.db.query(models.BankTransaction)
        .filter(models.BankTransaction.investec_uuid == "pending:already-posted")
        .count()
    ) == 0


def test_restore_pending_already_pending_is_harmless():
    money = MoneyDb()
    upsert_pending_rows(money.db, money.user, money.daily, [_hold_api_txn(money, "ACTIVE HOLD")])
    key = money.db.query(models.PendingTransactionAnnotation).one().pending_key
    restored_at_before = money.db.query(models.PendingTransactionAnnotation).one().restored_at
    result = restore_pending(money.db, money.user.id, key)
    assert result["status"] == "pending"
    assert result["transaction_id"] is not None
    annotation = money.db.query(models.PendingTransactionAnnotation).one()
    assert annotation.restored_at == restored_at_before


def test_restore_pending_row_owned_by_user_and_account():
    money = MoneyDb()
    upsert_pending_rows(money.db, money.user, money.daily, [_hold_api_txn(money, "RESTORE OWNERSHIP")])
    key = money.db.query(models.PendingTransactionAnnotation).one().pending_key
    dismiss_pending(money.db, money.user.id, key)
    result = restore_pending(money.db, money.user.id, key)
    row = money.db.query(models.BankTransaction).filter(models.BankTransaction.id == result["transaction_id"]).one()
    assert row.user_id == money.user.id
    assert row.account_id == money.daily.id


def test_dismissed_holds_expire_when_missing_from_sync():
    money = MoneyDb()
    upsert_pending_rows(money.db, money.user, money.daily, [_hold_api_txn(money, "VANISHING HOLD")])
    key = money.db.query(models.PendingTransactionAnnotation).one().pending_key
    dismiss_pending(money.db, money.user.id, key)
    upsert_pending_rows(money.db, money.user, money.daily, [])
    annotation = money.db.query(models.PendingTransactionAnnotation).one()
    assert annotation.status == "expired"
    rows = list_pending_annotations(money.db, money.user.id, include_dismissed=True)
    assert rows == []


def test_dismissed_applies_before_expire_when_missing_same_sync():
    money = MoneyDb()
    upsert_pending_rows(money.db, money.user, money.daily, [_hold_api_txn(money, "POST SAME SYNC")])
    key = money.db.query(models.PendingTransactionAnnotation).one().pending_key
    money.db.query(models.PendingTransactionAnnotation).filter_by(pending_key=key).update(
        {"category": "groceries", "note": "carry"}
    )
    money.db.commit()
    dismiss_pending(money.db, money.user.id, key)
    posted = money.debit(-80, "bills", day="2027-01-03", description="POST SAME SYNC", status="POSTED")
    apply_pending_annotations_to_posted(money.db, money.user, money.daily, posted)
    upsert_pending_rows(money.db, money.user, money.daily, [])
    annotation = money.db.query(models.PendingTransactionAnnotation).one()
    assert annotation.status == "applied"
    assert posted.category == "groceries"
    assert posted.note == "carry"


def test_legacy_dismissed_without_snapshot_keeps_null_description_in_api():
    money = MoneyDb()
    money.add(
        models.PendingTransactionAnnotation(
            user_id=money.user.id,
            account_id=money.daily.id,
            pending_key="pre-064-dismissed",
            status="dismissed",
            dismissed_at=datetime(2027, 1, 1),
        )
    )
    rows = list_pending_annotations(money.db, money.user.id, include_dismissed=True)
    assert rows[0]["description"] is None
    assert rows[0]["amount"] is None


def test_pending_hold_counts_once_through_hold_dismiss_restore_and_post():
    from app.budget_figures import period_figures, safe_to_spend

    money = MoneyDb()
    money.plan(2027, 1, ("groceries", 1000.0), period_start_date=datetime(2026, 12, 20).date(), period_end_date=datetime(2027, 1, 19).date())
    hold_day = datetime(2027, 1, 5).date()
    upsert_pending_rows(
        money.db,
        money.user,
        money.daily,
        [_hold_api_txn(money, "BUDGET HOLD", amount=-100.0, day="2027-01-05")],
    )
    key = money.db.query(models.PendingTransactionAnnotation).one().pending_key
    money.db.query(models.PendingTransactionAnnotation).filter_by(pending_key=key).update({"category": "groceries"})
    money.db.commit()
    pending_spend = safe_to_spend(money.db, money.user, hold_day)["pending_disposable_spend"]
    assert pending_spend == pytest.approx(100.0)
    dismiss_pending(money.db, money.user.id, key)
    assert safe_to_spend(money.db, money.user, hold_day)["pending_disposable_spend"] == 0.0
    restore_pending(money.db, money.user.id, key)
    assert safe_to_spend(money.db, money.user, hold_day)["pending_disposable_spend"] == pytest.approx(100.0)
    posted = money.debit(100, "groceries", day="2027-01-06", description="BUDGET HOLD", status="POSTED")
    apply_pending_annotations_to_posted(money.db, money.user, money.daily, posted)
    money.db.commit()
    assert safe_to_spend(money.db, money.user, hold_day)["pending_disposable_spend"] == 0.0
    figures = period_figures(money.db, money.user, 2027, 1, hold_day)
    assert figures["spent"] == pytest.approx(100.0)


def test_mark_hidden_reviewed_does_not_change_period_figures():
    money = MoneyDb(start_day=20)
    money.plan(2027, 1, ("groceries", 1000.0), period_start_date=datetime(2026, 12, 20).date(), period_end_date=datetime(2027, 1, 19).date())
    money.debit(100, "groceries", day="2027-01-05")
    hidden = money.debit(40, "groceries", day="2027-01-06", hidden=True)
    before = period_figures(money.db, money.user, 2027, 1)
    transaction_mutations.mark_hidden_reviewed(money.db, money.user.id, [hidden.id])
    after = period_figures(money.db, money.user, 2027, 1)
    assert before == after