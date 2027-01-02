#!/usr/bin/env python3
"""Synthetic banking UI seed for local isolated testing only."""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timedelta

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from app import models  # noqa: E402
from app.auth import get_password_hash  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.utils import get_sast_now  # noqa: E402

ALLOWED_HOSTS = {"localhost", "127.0.0.1", "postgres"}


def _assert_local_database(url: str) -> None:
    lowered = (url or "").lower()
    if not lowered:
        raise SystemExit("DATABASE_URL is not set; refusing to seed.")
    if "budgethq" in lowered and "ui-test" not in lowered and "test" not in lowered:
        pass
    host = lowered.split("@")[-1].split("/")[0].split(":")[0]
    db_name = lowered.rsplit("/", 1)[-1].split("?")[0]
    if host not in ALLOWED_HOSTS and host != "postgres":
        raise SystemExit(f"Refusing to seed non-local database host: {host}")
    if "amazonaws" in lowered or "prod" in db_name:
        raise SystemExit("Refusing to seed production-like database URL.")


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
            )
            db.add(user)
            db.flush()

        account = (
            db.query(models.InvestecAccount)
            .filter(models.InvestecAccount.user_id == user.id, models.InvestecAccount.account_name == "Daily Test")
            .first()
        )
        if not account:
            account = models.InvestecAccount(
                user_id=user.id,
                investec_account_id="test-daily-1",
                account_number="900001",
                account_name="Daily Test",
                reference_name="Daily Account",
                product_name="Private Bank",
                currency="ZAR",
                is_primary=True,
                is_active=True,
                account_type="transactional",
            )
            db.add(account)
            db.flush()

        now = get_sast_now()
        for idx, hidden in enumerate((False, True, True)):
            uuid = f"seed-txn-{idx}"
            if db.query(models.BankTransaction).filter(models.BankTransaction.investec_uuid == uuid).first():
                continue
            txn = models.BankTransaction(
                user_id=user.id,
                account_id=account.id,
                investec_uuid=uuid,
                transaction_type="DEBIT",
                status="POSTED",
                description=f"Seed purchase {idx + 1}",
                amount=-(100 + idx * 50),
                transaction_date=now - timedelta(days=idx),
                category="groceries" if idx == 0 else None,
                hidden=hidden,
                hidden_reviewed_at=None if hidden else None,
            )
            db.add(txn)

        db.commit()
        print(f"Seeded user {args.username} (password: {args.password})")
    finally:
        db.close()


if __name__ == "__main__":
    main()