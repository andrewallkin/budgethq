"""Migration 059: the 23 agreed savings tags become covers and no live figure moves."""
import pytest
import sqlalchemy as sa

from .money_db import MoneyDb

from app import models  # noqa: E402
from app.funding_to_covers import AGREED_COVERS, REVISION, WEDDING_DEBITS, ConversionError, convert  # noqa: E402
from app.money_model_log import revert  # noqa: E402

WEDDING = dict.fromkeys(WEDDING_DEBITS, 200.0) | {1380: 295.11, 1431: 248.49}


@pytest.fixture
def money():
    money = MoneyDb()
    money.plan(2027, 1, ("household_home", 2000), ("bills", 1000, {"allocation_tier": "fixed"}))
    money.pot = money.add(models.ManualBankAccount(user_id=money.user.id, name="Irregular Costs"))
    return money


def december(money):
    """The rows from section 3 of the issue, with their real ids and amounts."""
    pot, emergency = {"funded_by_manual_account_id": money.pot.id}, {"funded_by_investec_account_id": money.emergency.id}
    for credit_id, debits in AGREED_COVERS.items():
        credit_amount = 550.0 if credit_id == 1230 else sum(debits.values())
        day = "2026-12-29" if credit_id == 1482 else "2026-12-10"
        money.credit(credit_amount, "transfers", id=credit_id, day=day)
        for debit_id, amount in debits.items():
            if debit_id == 1332:
                debit = money.debit(amount, None, id=debit_id, day=day)
                money.split(debit, ("shopping_clothing", 3000.0), ("entertainment", 700.0), **pot)
            else:
                gross = 1575.0 if debit_id == 1477 else amount
                money.debit(gross, "household_home", id=debit_id, day=day, funded_amount=amount, **pot)
    money.credit(3143.60, "transfers", id=1375, day="2026-12-12")
    for debit_id, amount in WEDDING.items():
        gross = 700.0 if debit_id == 1380 else amount
        money.debit(gross, "irregular", id=debit_id, day="2026-12-12", funded_amount=amount, **emergency)


def run(money):
    with money.engine.begin() as conn:
        result = convert(conn)
    money.db.expire_all()
    return result


def links(money):
    return {
        (link.credit_transaction_id, link.debit_transaction_id): link.amount
        for link in money.db.query(models.TransactionLink)
    }


def test_all_23_tags_become_covers(money):
    december(money)
    assert run(money) == {"covers": 23, "waiting": 0, "left": 0}
    covers = links(money)
    assert covers[(1482, 1477)] == 675
    assert covers[(1230, 1240)] == 483.19
    assert covers[(1331, 1332)] == 3700
    assert covers[(1375, 1380)] == 295.11
    assert round(sum(amount for (credit, _), amount in covers.items() if credit == 1375), 2) == 3143.60
    assert money.db.get(models.BankTransaction, 1240).note == "Paid from Irregular Costs"
    assert money.db.query(models.TransactionSplit.funded_by_manual_account_id).distinct().all() == [(None,)]
    assert money.db.get(models.BankTransaction, 1477).funded_amount == 675  # kept for one release


def snapshot(money):
    with money.engine.connect() as conn:
        return {
            table.name: [tuple(row) for row in conn.execute(sa.select(table).order_by(*table.primary_key))]
            for table in models.Base.metadata.sorted_tables
        }


def test_downgrade_restores_every_row(money):
    december(money)
    money.cover(money.credit(10, "refund"), money.debit(10, "bills"), 10)
    before = snapshot(money)
    run(money)
    assert snapshot(money) != before
    with money.engine.begin() as conn:
        revert(conn, REVISION)
    assert snapshot(money) == before


def test_new_full_tag_in_a_live_period_becomes_waiting(money):
    debit = money.debit(300, "household_home", funded_by_manual_account_id=money.pot.id)
    assert run(money)["waiting"] == 1
    assert (debit.waiting_for_cover, debit.waiting_for_cover_note) == (True, "Irregular Costs")


def test_new_part_tag_in_a_live_period_stops_the_migration(money):
    money.debit(300, "household_home", funded_by_manual_account_id=money.pot.id, funded_amount=100)
    with pytest.raises(ConversionError, match="partly tagged"):
        run(money)


def test_unknown_tag_in_a_frozen_period_is_left_alone(money):
    debit = money.debit(300, "bills", day="2026-11-01", funded_by_manual_account_id=money.pot.id)
    assert run(money) == {"covers": 0, "waiting": 0, "left": 1}
    assert debit.funded_by_manual_account_id == money.pot.id


@pytest.mark.parametrize("change", ["amount", "missing credit", "already covered"])
def test_unexpected_data_stops_the_migration(money, change):
    december(money)
    if change == "amount":
        money.db.get(models.BankTransaction, 1477).funded_amount = 600
    elif change == "missing credit":
        money.db.delete(money.db.get(models.BankTransaction, 1482))
    else:
        money.cover(money.db.get(models.BankTransaction, 1482), money.db.get(models.BankTransaction, 1477), 100)
    money.db.commit()
    with pytest.raises(ConversionError):
        run(money)


def test_pending_tags_become_waiting(money):
    row = money.add(
        models.PendingTransactionAnnotation(
            user_id=money.user.id,
            account_id=money.daily.id,
            pending_key="k",
            status="pending",
            funded_by_manual_account_id=money.pot.id,
        )
    )
    run(money)
    assert (row.waiting_for_cover, row.waiting_for_cover_note) == (True, "Irregular Costs")
