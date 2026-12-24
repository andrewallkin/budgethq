export function tradeGrossValue(shares, price) {
    const sharesNum = Number(shares) || 0
    const priceNum = Number(price) || 0
    return sharesNum * priceNum
}

export function netSellProceeds(shares, price, fees) {
    return tradeGrossValue(shares, price) - (Number(fees) || 0)
}

export function buyCashCost(shares, price, fees) {
    return tradeGrossValue(shares, price) + (Number(fees) || 0)
}

export function accountValueWithCash(holdingsValue, cashBalance) {
    return (Number(holdingsValue) || 0) + (Number(cashBalance) || 0)
}
