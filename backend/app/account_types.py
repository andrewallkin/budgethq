"""What kind of account this is: day-to-day, savings or a loan."""

import re

TRANSACTIONAL, SAVINGS, LOAN = "transactional", "savings", "loan"
ACCOUNT_TYPES = (TRANSACTIONAL, SAVINGS, LOAN)
_LOAN_WORDS = re.compile(r"\b(loan|finance|instalment|installment|credit)\b", re.IGNORECASE)


def guess_account_type(*names: str | None, is_primary: bool = False) -> str:
    """A starting point only, from the bank's own product and account names. The user can change it."""
    if is_primary:
        return TRANSACTIONAL
    return LOAN if _LOAN_WORDS.search(" ".join(name for name in names if name)) else SAVINGS


def account_type(account) -> str:
    return guess_account_type(
        account.product_name, account.account_name, account.reference_name, is_primary=bool(account.is_primary)
    )
