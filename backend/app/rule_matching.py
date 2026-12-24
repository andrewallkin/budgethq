"""Shared categorization-rule matching, honoring an optional transaction-type filter."""
import re


def matches_rule_pattern(description, pattern: str) -> bool:
    """Case-insensitive regex match with substring fallback (moved from investec sync/router)."""
    if not description or not pattern:
        return False
    try:
        return bool(re.search(pattern, description, re.IGNORECASE))
    except re.error:
        return pattern.lower() in description.lower()


def rule_applies_to_type(rule, transaction_type) -> bool:
    if not getattr(rule, "transaction_type", None):
        return True
    return bool(transaction_type) and rule.transaction_type == transaction_type


def rule_applies_to_account(rule, account_id) -> bool:
    rule_account = getattr(rule, "account_id", None)
    if not rule_account:
        return True
    return account_id is not None and int(rule_account) == int(account_id)


def rule_applies_to_amount(rule, amount) -> bool:
    if amount is None:
        return True
    value = abs(float(amount))
    amount_min = getattr(rule, "amount_min", None)
    amount_max = getattr(rule, "amount_max", None)
    if amount_min is not None and value < float(amount_min):
        return False
    if amount_max is not None and value > float(amount_max):
        return False
    return True


def get_matching_rule(description, transaction_type, rules, amount=None, account_id=None):
    for rule in rules:
        if not rule_applies_to_type(rule, transaction_type):
            continue
        if not rule_applies_to_account(rule, account_id):
            continue
        if not rule_applies_to_amount(rule, amount):
            continue
        if matches_rule_pattern(description, rule.pattern):
            return rule
    return None


def validate_rule_pattern(pattern: str) -> None:
    import re
    from fastapi import HTTPException

    if not pattern:
        raise HTTPException(status_code=400, detail="Rule pattern is required")
    try:
        re.compile(pattern)
    except re.error as exc:
        raise HTTPException(status_code=400, detail=f"Invalid regex pattern: {exc}") from exc
