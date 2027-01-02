"""Full Investec account sync with mocked API feeds (pending holds)."""
import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from app import investec_sync, models  # noqa: E402
from app.budget_figures import safe_to_spend  # noqa: E402
from app.pending_transactions import dismiss_pending  # noqa: E402

from tests.money_db import MoneyDb  # noqa: E402


@pytest.fixture
def money():
    return MoneyDb()


class _FeedQueue:
    """Each sync calls get_transactions twice (posted, then pending)."""

    def __init__(self, syncs: list[tuple[list, list]]):
        self._syncs = syncs
        self._calls = 0

    def get_transactions(self, account_id, from_date, to_date, include_pending=False):
        sync_idx = min(self._calls // 2, len(self._syncs) - 1)
        posted, pending = self._syncs[sync_idx]
        self._calls += 1
        return list(pending if include_pending else posted)


def _api_txn(money, *, description, amount=-50.0, day="2027-01-05", status="PENDING", running_balance=None, **extra):
    payload = {
        "accountId": money.daily.investec_account_id,
        "status": status,
        "type": "DEBIT",
        "transactionType": "Card",
        "description": description,
        "amount": amount,
        "transactionDate": day,
        **extra,
    }
    if running_balance is not None:
        payload["runningBalance"] = running_balance
    if status == "POSTED":
        payload.setdefault("postingDate", day)
    return payload


def _run_account_sync(money, monkeypatch, syncs: list[tuple[list, list]]):
    queue = _FeedQueue(syncs)
    service = MagicMock()
    service.return_value.get_transactions.side_effect = queue.get_transactions
    monkeypatch.setattr(investec_sync, "InvestecService", service)
    monkeypatch.setattr(investec_sync, "decrypt_api_key", lambda value: value or "key")
    money.user.investec_client_id = "client"
    money.user.investec_client_secret = "secret"
    money.user.investec_api_key = "api"
    money.daily.last_synced = None
    money.db.query(models.CategorizationRule).delete()
    investec_sync._sync_account_transactions(money.db, money.daily)
    money.db.commit()


def test_second_identical_hold_after_first_posts_syncs_pending_row(money, monkeypatch):
    money.plan(
        2027,
        1,
        ("groceries", 1000.0),
        period_start_date=datetime(2026, 12, 20).date(),
        period_end_date=datetime(2027, 1, 19).date(),
    )
    merchant = "TWIN STORE HOLD"
    amount = -50.0
    hold_a = _api_txn(money, description=merchant, amount=amount, running_balance=5000.0)
    posted_a = _api_txn(
        money,
        description=merchant,
        amount=amount,
        status="POSTED",
        running_balance=4950.0,
        uuid="posted-twin-a",
        postedOrder=1,
    )
    hold_b = _api_txn(money, description=merchant, amount=amount, running_balance=4900.0)
    _run_account_sync(money, monkeypatch, [([], [hold_a])])
    _run_account_sync(money, monkeypatch, [([posted_a], [])])
    _run_account_sync(money, monkeypatch, [([posted_a], [hold_b])])

    pending_rows = (
        money.db.query(models.BankTransaction)
        .filter(
            models.BankTransaction.investec_uuid.like("pending:%"),
            models.BankTransaction.description == merchant,
        )
        .all()
    )
    assert len(pending_rows) == 1
    assert pending_rows[0].running_balance == pytest.approx(4900.0)
    hold_day = datetime(2027, 1, 5).date()
    assert safe_to_spend(money.db, money.user, hold_day)["pending_disposable_spend"] == pytest.approx(50.0)


def test_dismissed_hold_carries_annotations_when_posting_in_full_sync(money, monkeypatch):
    merchant = "DISMISSED FULL SYNC"
    amount = -80.0
    hold = _api_txn(money, description=merchant, amount=amount)
    posted = _api_txn(
        money,
        description=merchant,
        amount=amount,
        status="POSTED",
        postingDate="2027-01-06",
        uuid="posted-dismissed-sync",
        postedOrder=2,
    )
    _run_account_sync(money, monkeypatch, [([], [hold])])
    annotation = money.db.query(models.PendingTransactionAnnotation).one()
    annotation.category = "groceries"
    annotation.note = "carry through sync"
    money.db.commit()
    dismiss_pending(money.db, money.user.id, annotation.pending_key)

    _run_account_sync(money, monkeypatch, [([posted], [])])

    annotation = money.db.query(models.PendingTransactionAnnotation).one()
    assert annotation.status == "applied"
    posted_row = (
        money.db.query(models.BankTransaction)
        .filter(models.BankTransaction.status == "POSTED", models.BankTransaction.description == merchant)
        .one()
    )
    assert posted_row.category == "groceries"
    assert posted_row.note == "carry through sync"