"""Covers: which money can cover what, the limits, and waiting for cover."""
import pytest
from fastapi import HTTPException

from .money_db import MoneyDb

from app import models  # noqa: E402
from app.pending_transactions import apply_pending_annotations_to_posted  # noqa: E402
from app.transaction_links import (  # noqa: E402
    create_transaction_link,
    delete_transaction_link,
    get_links_for_transaction,
    resolve_cover_amount,
    uncovered_amount,
    update_transaction_link,
)
from app.transaction_mutations import (  # noqa: E402
    set_transaction_category,
    set_transaction_hidden,
    set_waiting_for_cover,
)


@pytest.fixture
def money():
    return MoneyDb()


def cover(money, credit, debit, amount=None):
    return create_transaction_link(money.db, money.user.id, debit.id, credit.id, amount)


def left(money, txn):
    return uncovered_amount(txn, get_links_for_transaction(money.db, money.user.id, txn.id))


def rejected(call, *args, status=400, **kwargs):
    with pytest.raises(HTTPException) as error:
        call(*args, **kwargs)
    assert error.value.status_code == status
    return error.value.detail


def test_amount_defaults_to_what_fits_on_both_sides():
    assert resolve_cover_amount(400, 200) == 200
    assert resolve_cover_amount(200, 400) == 200
    assert resolve_cover_amount(0.3, 0.1 + 0.2, 0.3) == 0.3


@pytest.mark.parametrize("amount", [0, -5, 0.001, 200.01, float("nan"), float("inf")])
def test_bad_amounts_are_rejected(amount):
    rejected(resolve_cover_amount, 200, 400, amount)


def test_one_credit_covers_petrol_and_groceries(money):
    friend = money.credit(500, "reimbursements")
    petrol, groceries = money.debit(300, "transport"), money.debit(450, "groceries")
    cover(money, friend, petrol)
    cover(money, friend, groceries, 150)
    assert (left(money, friend), left(money, petrol), left(money, groceries)) == (50, 0, 300)
    assert "R50.00" in rejected(cover, money, friend, money.debit(900), 50.01)


def test_several_credits_cover_one_debit_up_to_its_amount(money):
    debit = money.debit(100, "groceries")
    cover(money, money.credit(60, "refund"), debit)
    assert cover(money, money.credit(60, "other_income"), debit).amount == 40
    rejected(cover, money, money.credit(60, "refund"), debit)


@pytest.mark.parametrize("category", ["refund", "reimbursements", "other_income", "investment_income", "transfers", None])
@pytest.mark.parametrize("description", ["GOALSAVE", "TRANSFER FROM NORMAL SAVINGS", "RATES AND LEVIES", "x"])
def test_any_money_in_except_salary_can_cover_whatever_its_description(money, category, description):
    credit = money.credit(100, category, description=description)
    assert cover(money, credit, money.debit(100, "bills", description=description)).amount == 100


def test_windfall_covers_the_transfer_to_savings(money):
    gift = money.credit(5000, "other_income")
    cover(money, gift, money.debit(4000, "transfers"))
    assert left(money, gift) == 1000


def test_salary_cannot_cover(money):
    rejected(cover, money, money.credit(100, "salary"), money.debit(100, "bills"))


def test_covering_credit_cannot_become_salary(money):
    credit = money.credit(100, "refund")
    cover(money, credit, money.debit(100, "bills"))
    rejected(set_transaction_category, money.db, money.user.id, credit.id, "salary")


@pytest.mark.parametrize("fields", [{"status": "PENDING"}, {"hidden": True}, {"account": "savings"}])
def test_both_sides_must_be_posted_visible_and_daily(money, fields):
    if "account" in fields:
        fields = {"account": money.savings}
    rejected(cover, money, money.credit(100, "refund", **fields), money.debit(100, "bills"))
    rejected(cover, money, money.credit(100, "refund"), money.debit(100, "bills", **fields))


def test_directions_are_checked(money):
    credit, debit = money.credit(100), money.debit(100)
    rejected(cover, money, debit, credit)


def test_same_pair_twice_names_the_existing_cover(money):
    credit, debit = money.credit(100), money.debit(100)
    link = cover(money, credit, debit, 40)
    assert rejected(cover, money, credit, debit, 10, status=409)["existing_link_id"] == link.id


def test_another_users_transactions_are_not_found(money):
    credit, debit = money.credit(100), money.debit(100)
    rejected(create_transaction_link, money.db, money.user.id + 1, debit.id, credit.id, status=404)


def test_edit_amount_and_move_to_another_purchase(money):
    credit, first, second = money.credit(100), money.debit(80), money.debit(30)
    link = cover(money, credit, first)
    update_transaction_link(money.db, money.user.id, link.id, amount=25)
    assert (left(money, credit), left(money, first)) == (75, 55)
    update_transaction_link(money.db, money.user.id, link.id, debit_transaction_id=second.id)
    assert (left(money, first), left(money, second)) == (80, 5)
    rejected(update_transaction_link, money.db, money.user.id, link.id, amount=30.01)
    rejected(update_transaction_link, money.db, money.user.id, link.id)
    rejected(update_transaction_link, money.db, money.user.id + 1, link.id, amount=1, status=404)


def test_move_onto_an_already_covered_pair_is_rejected(money):
    credit, first, second = money.credit(100), money.debit(80), money.debit(80)
    link = cover(money, credit, first, 10)
    cover(money, credit, second, 10)
    rejected(
        update_transaction_link, money.db, money.user.id, link.id, debit_transaction_id=second.id, status=409
    )


def test_waiting_clears_only_when_fully_covered(money):
    debit = money.debit(100, "shopping_clothing")
    set_waiting_for_cover(money.db, money.user.id, debit.id, True, "Irregular Costs", note_given=True)
    first = cover(money, money.credit(60, "transfers"), debit)
    assert debit.waiting_for_cover is True
    cover(money, money.credit(40, "transfers"), debit)
    assert debit.waiting_for_cover is False
    assert debit.waiting_for_cover_note == "Irregular Costs"
    rejected(set_waiting_for_cover, money.db, money.user.id, debit.id, True)
    delete_transaction_link(money.db, money.user.id, first.id)
    assert (left(money, debit), debit.waiting_for_cover) == (60, False)


def test_only_daily_debits_can_wait(money):
    for txn in (money.credit(1), money.debit(1, account=money.savings)):
        rejected(set_waiting_for_cover, money.db, money.user.id, txn.id, True)
    debit = money.debit(1)
    rejected(set_waiting_for_cover, money.db, money.user.id, debit.id, True, "x" * 256, note_given=True)


def test_hiding_keeps_the_cover(money):
    credit, debit = money.credit(100), money.debit(100)
    cover(money, credit, debit)
    set_transaction_hidden(money.db, money.user.id, debit.id, True)
    assert left(money, credit) == 0


def test_marking_a_pending_row_also_marks_what_carries_over(money):
    annotation = money.add(
        models.PendingTransactionAnnotation(
            user_id=money.user.id, account_id=money.daily.id, pending_key="k", status="pending"
        )
    )
    row = money.debit(80, status="PENDING", investec_uuid="pending:k")
    set_waiting_for_cover(money.db, money.user.id, row.id, True, "Keean owes R80", note_given=True)
    assert (annotation.waiting_for_cover, annotation.waiting_for_cover_note) == (True, "Keean owes R80")
    # The café added a tip: the posted amount counts and the marker stays.
    posted = money.debit(88, description=row.description)
    apply_pending_annotations_to_posted(money.db, money.user, money.daily, posted)
    assert (posted.waiting_for_cover, posted.amount) == (True, 88)
