#!/usr/bin/env python3
"""Synthetic banking UI seed for local isolated testing only."""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date, datetime, timedelta

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from app import models  # noqa: E402
from app.auth import create_external_api_key_material, get_password_hash  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.utils import get_sast_now  # noqa: E402

ALLOWED_HOSTS = {"localhost", "127.0.0.1", "postgres"}


def _assert_local_database(url: str) -> None:
    lowered = (url or "").lower()
    if not lowered:
        raise SystemExit("DATABASE_URL is not set; refusing to seed.")
    host = lowered.split("@")[-1].split("/")[0].split(":")[0]
    db_name = lowered.rsplit("/", 1)[-1].split("?")[0]
    if host not in ALLOWED_HOSTS and host != "postgres":
        raise SystemExit(f"Refusing to seed non-local database host: {host}")
    if "amazonaws" in lowered or "prod" in db_name:
        raise SystemExit("Refusing to seed production-like database URL.")


def _upsert_account(db, user, investec_account_id, **fields):
    row = (
        db.query(models.InvestecAccount)
        .filter(
            models.InvestecAccount.user_id == user.id,
            models.InvestecAccount.investec_account_id == investec_account_id,
        )
        .first()
    )
    if not row:
        row = models.InvestecAccount(user_id=user.id, investec_account_id=investec_account_id, **fields)
        db.add(row)
        db.flush()
    else:
        for key, value in fields.items():
            setattr(row, key, value)
    return row


def _upsert_txn(db, user, investec_uuid, account_id, **fields):
    txn = (
        db.query(models.BankTransaction)
        .filter(
            models.BankTransaction.user_id == user.id,
            models.BankTransaction.investec_uuid == investec_uuid,
        )
        .first()
    )
    if not txn:
        txn = models.BankTransaction(
            user_id=user.id,
            account_id=account_id,
            investec_uuid=investec_uuid,
            **fields,
        )
        db.add(txn)
        db.flush()
    else:
        for key, value in fields.items():
            setattr(txn, key, value)
    return txn


def _upsert_pending(db, user, account, pending_key, status, row_fields, annotation_fields):
    annotation = (
        db.query(models.PendingTransactionAnnotation)
        .filter(
            models.PendingTransactionAnnotation.user_id == user.id,
            models.PendingTransactionAnnotation.pending_key == pending_key,
        )
        .first()
    )
    now = get_sast_now()
    if not annotation:
        annotation = models.PendingTransactionAnnotation(
            user_id=user.id,
            account_id=account.id,
            pending_key=pending_key,
            status=status,
            first_seen_at=now,
            last_seen_at=now,
            **annotation_fields,
        )
        db.add(annotation)
    else:
        annotation.status = status
        annotation.last_seen_at = now
        for key, value in annotation_fields.items():
            setattr(annotation, key, value)

    pending_row = None
    if status == "pending":
        pending_row = _upsert_txn(
            db,
            user,
            f"pending:{pending_key}",
            account.id,
            status="PENDING",
            synced_at=now,
            **row_fields,
        )
        annotation.held_description = None
        annotation.held_amount = None
        annotation.held_transaction_type = None
    elif status == "dismissed":
        annotation.held_description = row_fields.get("description")
        annotation.held_amount = row_fields.get("amount")
        annotation.held_transaction_type = row_fields.get("transaction_type", "DEBIT")
        annotation.transaction_date = row_fields.get("transaction_date")
        existing = (
            db.query(models.BankTransaction)
            .filter(models.BankTransaction.investec_uuid == f"pending:{pending_key}")
            .first()
        )
        if existing:
            db.delete(existing)
    elif status == "expired":
        existing = (
            db.query(models.BankTransaction)
            .filter(models.BankTransaction.investec_uuid == f"pending:{pending_key}")
            .first()
        )
        if existing:
            db.delete(existing)
    db.flush()
    return annotation, pending_row


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--username", default="banking-ui-test")
    parser.add_argument("--password", default="banking-ui-test-password")
    args = parser.parse_args()

    _assert_local_database(os.environ.get("DATABASE_URL", ""))

    db = SessionLocal()
    try:
        user = db.query(models.User).filter(models.User.username == args.username).first()
        if not user:
            user = models.User(
                username=args.username,
                hashed_password=get_password_hash(args.password),
                budget_period_start_day=20,
            )
            db.add(user)
            db.flush()
        else:
            user.budget_period_start_day = 20

        write_key, write_prefix, write_hash = create_external_api_key_material()
        ro_key, ro_prefix, ro_hash = create_external_api_key_material()
        user.external_api_key_prefix = write_prefix
        user.external_api_key_hash = write_hash
        user.external_api_key_ro_prefix = ro_prefix
        user.external_api_key_ro_hash = ro_hash

        daily = _upsert_account(
            db,
            user,
            "test-daily-1",
            account_number="900001",
            account_name="Daily Test",
            reference_name="Daily Account",
            product_name="Private Bank",
            currency="ZAR",
            is_primary=True,
            is_active=True,
            account_type="transactional",
        )
        savings = _upsert_account(
            db,
            user,
            "test-savings-1",
            account_number="900002",
            account_name="Normal Savings",
            reference_name="Normal Savings",
            product_name="Private Bank",
            currency="ZAR",
            is_primary=False,
            is_active=True,
            account_type="savings",
        )
        loan = _upsert_account(
            db,
            user,
            "test-loan-1",
            account_number="900003",
            account_name="Vehicle Finance",
            reference_name="Vehicle Finance",
            product_name="Private Bank",
            currency="ZAR",
            is_primary=False,
            is_active=True,
            account_type="loan",
        )
        unset = _upsert_account(
            db,
            user,
            "test-unset-1",
            account_number="900004",
            account_name="Side Account",
            reference_name="Side Account",
            product_name="Private Bank",
            currency="ZAR",
            is_primary=False,
            is_active=True,
            account_type=None,
        )
        user.emergency_fund_account_id = savings.id

        manual = (
            db.query(models.ManualBankAccount)
            .filter(models.ManualBankAccount.user_id == user.id, models.ManualBankAccount.name == "Cash jar")
            .first()
        )
        if not manual:
            manual = models.ManualBankAccount(
                user_id=user.id,
                name="Cash jar",
                balance=500.0,
                account_type="savings",
                is_emergency_savings=False,
            )
            db.add(manual)

        db.query(models.BankTransaction).filter(
            models.BankTransaction.user_id == user.id,
            models.BankTransaction.investec_uuid.like("seed-txn-%"),
        ).delete(synchronize_session=False)

        now = get_sast_now()
        today = now.replace(hour=12, minute=0, second=0, microsecond=0)
        period_start = datetime(2026, 12, 20, 12, 0, 0)
        period_end = datetime(2027, 1, 19, 12, 0, 0)

        budget = (
            db.query(models.Budget)
            .filter(
                models.Budget.user_id == user.id,
                models.Budget.period_end_year == 2027,
                models.Budget.period_end_month == 1,
            )
            .first()
        )
        if not budget:
            budget = models.Budget(
                user_id=user.id,
                salary=50000.0,
                period_end_year=2027,
                period_end_month=1,
                period_start_date=date(2026, 12, 20),
                period_end_date=date(2027, 1, 19),
            )
            db.add(budget)
            db.flush()
            db.add(
                models.BudgetCategory(
                    budget_id=budget.id,
                    name="Food",
                    amount=6000.0,
                    transaction_category="groceries",
                    type="needs",
                    allocation_tier="disposable",
                    position=0,
                )
            )
            db.add(
                models.BudgetCategory(
                    budget_id=budget.id,
                    name="Fun",
                    amount=3000.0,
                    transaction_category="dining_takeaways",
                    type="wants",
                    allocation_tier="disposable",
                    position=1,
                )
            )

        past_budget = (
            db.query(models.Budget)
            .filter(
                models.Budget.user_id == user.id,
                models.Budget.period_end_year == 2026,
                models.Budget.period_end_month == 12,
            )
            .first()
        )
        if not past_budget:
            db.add(
                models.Budget(
                    user_id=user.id,
                    salary=48000.0,
                    period_end_year=2026,
                    period_end_month=12,
                    period_start_date=date(2026, 11, 20),
                    period_end_date=date(2026, 12, 19),
                )
            )

        visible = _upsert_txn(
            db,
            user,
            "seed-visible-groceries",
            daily.id,
            transaction_type="DEBIT",
            status="POSTED",
            description="Seed purchase 1",
            amount=-100.0,
            transaction_date=today,
            category="groceries",
            category_source="user",
            hidden=False,
        )

        hidden_dup = _upsert_txn(
            db,
            user,
            "seed-hidden-dup",
            daily.id,
            transaction_type="DEBIT",
            status="POSTED",
            description="Seed purchase 1 (hidden copy)",
            amount=-100.0,
            transaction_date=today - timedelta(hours=1),
            category="groceries",
            hidden=True,
            hidden_reviewed_at=None,
            possible_duplicate_of_id=visible.id,
        )

        hidden_solo = _upsert_txn(
            db,
            user,
            "seed-hidden-solo",
            daily.id,
            transaction_type="DEBIT",
            status="POSTED",
            description="Mystery fee",
            amount=-35.0,
            transaction_date=today - timedelta(days=1),
            category="bills",
            hidden=True,
            hidden_reviewed_at=None,
        )

        _upsert_txn(
            db,
            user,
            "seed-hidden-reviewed",
            daily.id,
            transaction_type="DEBIT",
            status="POSTED",
            description="Old duplicate (reviewed)",
            amount=-50.0,
            transaction_date=today - timedelta(days=2),
            category="bills",
            hidden=True,
            hidden_reviewed_at=now - timedelta(days=1),
        )

        visible_warn = _upsert_txn(
            db,
            user,
            "seed-visible-dup-warn",
            daily.id,
            transaction_type="DEBIT",
            status="POSTED",
            description="COFFEE SHOP DUPLICATE",
            amount=-45.0,
            transaction_date=today,
            category="dining_takeaways",
            possible_duplicate_of_id=hidden_dup.id,
        )

        split_parent = _upsert_txn(
            db,
            user,
            "seed-split-parent",
            daily.id,
            transaction_type="DEBIT",
            status="POSTED",
            description="Split trolley shop",
            amount=-344.0,
            transaction_date=today,
            category="groceries",
        )
        existing_splits = (
            db.query(models.TransactionSplit)
            .filter(models.TransactionSplit.transaction_id == split_parent.id)
            .count()
        )
        if existing_splits == 0:
            db.add(
                models.TransactionSplit(
                    user_id=user.id,
                    transaction_id=split_parent.id,
                    category="groceries",
                    amount=200.0,
                )
            )
            db.add(
                models.TransactionSplit(
                    user_id=user.id,
                    transaction_id=split_parent.id,
                    category="household_home",
                    amount=144.0,
                )
            )

        cover_credit = _upsert_txn(
            db,
            user,
            "seed-cover-credit",
            daily.id,
            transaction_type="CREDIT",
            status="POSTED",
            description="Friend paid back",
            amount=80.0,
            transaction_date=today,
            category="reimbursements",
        )
        cover_debit = _upsert_txn(
            db,
            user,
            "seed-cover-debit",
            daily.id,
            transaction_type="DEBIT",
            status="POSTED",
            description="Lunch tabs",
            amount=-80.0,
            transaction_date=today,
            category="dining_takeaways",
            waiting_for_cover=False,
        )
        if not db.query(models.TransactionLink).filter(
            models.TransactionLink.credit_transaction_id == cover_credit.id,
            models.TransactionLink.debit_transaction_id == cover_debit.id,
        ).first():
            db.add(
                models.TransactionLink(
                    user_id=user.id,
                    credit_transaction_id=cover_credit.id,
                    debit_transaction_id=cover_debit.id,
                    amount=80.0,
                    link_type="offset",
                )
            )

        waiting_debit = _upsert_txn(
            db,
            user,
            "seed-waiting-debit",
            daily.id,
            transaction_type="DEBIT",
            status="POSTED",
            description="Clothes on layby",
            amount=-320.0,
            transaction_date=today,
            category="shopping_clothing",
            waiting_for_cover=True,
            waiting_for_cover_note="December bonus",
        )

        loan_payment = _upsert_txn(
            db,
            user,
            "seed-loan-payment",
            daily.id,
            transaction_type="DEBIT",
            status="POSTED",
            description="VF DEBIT ORDER",
            amount=-4000.0,
            transaction_date=today,
            category="loan_repayment",
            receiving_account_id=loan.id,
            receiving_account_source="user",
        )

        _upsert_txn(
            db,
            user,
            "seed-ambiguous-move",
            daily.id,
            transaction_type="DEBIT",
            status="POSTED",
            description="MOVE TO SAVINGS",
            amount=-500.0,
            transaction_date=today,
            category="transfers",
            receiving_account_id=None,
            receiving_account_source="ambiguous",
        )

        hold_date = today - timedelta(days=1)
        _upsert_pending(
            db,
            user,
            daily,
            "seed-hold-waiting",
            "pending",
            {
                "transaction_type": "DEBIT",
                "description": "AE LONGSHIPS DR FC",
                "amount": -424.28,
                "transaction_date": hold_date,
            },
            {
                "waiting_for_cover": True,
                "waiting_for_cover_note": "Year-end bonus",
                "note": None,
                "transaction_date": hold_date,
            },
        )
        _upsert_pending(
            db,
            user,
            daily,
            "seed-hold-note",
            "pending",
            {
                "transaction_type": "DEBIT",
                "description": "STATIONERY ONLINE",
                "amount": -189.0,
                "transaction_date": hold_date,
            },
            {
                "waiting_for_cover": False,
                "note": "Office petty cash",
                "transaction_date": hold_date,
            },
        )
        long_desc = (
            "INTERNATIONAL WAREHOUSE SUPPLY CO PTY LTD INVOICE REF 88492-A LONG DESCRIPTION FOR UI GRID"
        )
        _upsert_pending(
            db,
            user,
            daily,
            "seed-hold-long-desc",
            "pending",
            {
                "transaction_type": "DEBIT",
                "description": long_desc,
                "amount": -1299.99,
                "transaction_date": hold_date,
            },
            {"waiting_for_cover": False, "note": None, "transaction_date": hold_date},
        )
        _upsert_pending(
            db,
            user,
            daily,
            "seed-hold-credit",
            "pending",
            {
                "transaction_type": "CREDIT",
                "description": "SALARY ADVANCE REVERSAL",
                "amount": 2500.0,
                "transaction_date": hold_date,
            },
            {"waiting_for_cover": False, "note": "Expected payroll correction", "transaction_date": hold_date},
        )
        _upsert_pending(
            db,
            user,
            daily,
            "seed-hold-dismissed",
            "dismissed",
            {
                "transaction_type": "DEBIT",
                "description": "OLD AUTH HOLD",
                "amount": -55.0,
                "transaction_date": hold_date - timedelta(days=5),
            },
            {"dismissed_at": now - timedelta(days=2)},
        )
        _upsert_pending(
            db,
            user,
            daily,
            "seed-hold-expired",
            "expired",
            {
                "transaction_type": "DEBIT",
                "description": "EXPIRED PETROL HOLD",
                "amount": -300.0,
                "transaction_date": hold_date - timedelta(days=20),
            },
            {},
        )

        split_parent.note = "Split example for modal"
        visible_warn.note = "Visible duplicate warning row"

        db.commit()
        print(f"Seeded user {args.username} (password: {args.password})")
        print(f"  external write API key: {write_key}")
        print(f"  external read-only API key: {ro_key}")
        print(f"  accounts: daily={daily.id}, savings={savings.id}, loan={loan.id}, unset={unset.id}")
        print(f"  sample split txn id={split_parent.id}, covered debit={cover_debit.id}")
    finally:
        db.close()


if __name__ == "__main__":
    main()