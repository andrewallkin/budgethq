const SHARE_COUNT_EPSILON = 1e-8

export function shareCountDelta(currentShares, newShares) {
    const current = Number(currentShares)
    const next = Number(newShares)
    if (!Number.isFinite(current) || !Number.isFinite(next)) return null
    return next - current
}

export function hasShareCountChange(currentShares, newShares) {
    const delta = shareCountDelta(currentShares, newShares)
    return delta !== null && Math.abs(delta) > SHARE_COUNT_EPSILON
}

export function formatSignedShareDelta(delta, formatNumber) {
    if (delta === null || !Number.isFinite(delta) || Math.abs(delta) <= SHARE_COUNT_EPSILON) {
        return '0'
    }
    const formatted = formatNumber(Math.abs(delta), {
        minimumFractionDigits: 0,
        maximumFractionDigits: 4,
    })
    return `${delta > 0 ? '+' : '−'}${formatted}`
}
