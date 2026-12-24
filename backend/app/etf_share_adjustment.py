"""Share-count corrections for ETF/stock holdings.

Adjustments set a holding to a broker-reported total. They are distinct from
BUY/SELL cash transactions: no price is required, and cost basis scales so
average cost per share stays the same.
"""

SHARE_COUNT_EPSILON = 1e-8


class ShareAdjustmentError(ValueError):
    """Raised when a share-count adjustment cannot be applied."""


def share_delta(current_shares: float, new_shares: float) -> float:
    return float(new_shares) - float(current_shares)


def apply_share_count_adjustment(holding, new_shares: float) -> dict:
    current_shares = float(holding.shares or 0)
    target_shares = float(new_shares)

    if current_shares <= SHARE_COUNT_EPSILON:
        raise ShareAdjustmentError(
            "Cannot adjust a holding with 0 shares. Use Buy to add shares."
        )
    if target_shares < 0:
        raise ShareAdjustmentError("New share count cannot be negative")

    delta = share_delta(current_shares, target_shares)
    if abs(delta) <= SHARE_COUNT_EPSILON:
        raise ShareAdjustmentError("New share count must be different from the current holding")

    holding.shares = 0.0 if target_shares <= SHARE_COUNT_EPSILON else target_shares
    return {
        "delta": delta,
        "shares_before": current_shares,
        "shares_after": holding.shares,
        "cost_basis_before": float(holding.cost_basis or 0),
    }


def scaled_cost_basis(cost_basis: float, shares_before: float, shares_after: float) -> float:
    if shares_before <= SHARE_COUNT_EPSILON:
        return 0.0
    return float(cost_basis or 0) * (float(shares_after) / float(shares_before))


def reverse_share_count_adjustment(holding, signed_delta: float, cost_basis_delta: float = 0.0) -> None:
    shares_after = float(holding.shares or 0)
    shares_before = shares_after - float(signed_delta)
    if shares_before < -SHARE_COUNT_EPSILON:
        raise ShareAdjustmentError(
            "Cannot delete adjustment: would result in negative shares"
        )

    holding.shares = 0.0 if shares_before <= SHARE_COUNT_EPSILON else shares_before
    holding.cost_basis = max(0.0, float(holding.cost_basis or 0) - float(cost_basis_delta or 0))
