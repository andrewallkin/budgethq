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


def test_restore_then_sync_does_not_duplicate_pending_row():
    money = MoneyDb()
    money.add(
        models.PendingTransactionAnnotation(
            user_id=money.user.id,
            account_id=money.daily.id,
            pending_key="restore-once",
            status="pending",
            transaction_date=datetime(2027, 1, 1),
        )
    )
    money.debit(
        -80,
        day="2027-01-01",
        status="PENDING",
        investec_uuid="pending:restore-once",
        description="HOLD TO RESTORE",
    )
    dismiss_pending(money.db, money.user.id, "restore-once")
    restore_pending(money.db, money.user.id, "restore-once")
    before = (
        money.db.query(models.BankTransaction)
        .filter(models.BankTransaction.investec_uuid == "pending:restore-once")
        .count()
    )
    assert before == 1
    api_txn = {
        "accountId": money.daily.investec_account_id,
        "status": "PENDING",
        "type": "DEBIT",
        "transactionType": "Card",
        "description": "HOLD TO RESTORE",
        "amount": -80.0,
        "transactionDate": "2027-01-01",
    }
    upsert_pending_rows(money.db, money.user, money.daily, [api_txn])
    annotation = (
        money.db.query(models.PendingTransactionAnnotation)
        .filter(models.PendingTransactionAnnotation.pending_key == "restore-once")
        .one()
    )
    pending_rows = (
        money.db.query(models.BankTransaction)
        .filter(models.BankTransaction.investec_uuid.like("pending:%"))
        .all()
    )
    assert annotation.status == "pending"
    assert len(pending_rows) == 1
    assert pending_rows[0].investec_uuid == "pending:restore-once"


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


def test_mark_hidden_reviewed_does_not_change_period_figures():
    money = MoneyDb(start_day=20)
    money.plan(2027, 1, ("groceries", 1000.0), period_start_date=datetime(2026, 12, 20).date(), period_end_date=datetime(2027, 1, 19).date())
    money.debit(100, "groceries", day="2027-01-05")
    hidden = money.debit(40, "groceries", day="2027-01-06", hidden=True)
    before = period_figures(money.db, money.user, 2027, 1)
    transaction_mutations.mark_hidden_reviewed(money.db, money.user.id, [hidden.id])
    after = period_figures(money.db, money.user, 2027, 1)
    assert before == after