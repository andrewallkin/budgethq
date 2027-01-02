const STORAGE_KEY = 'budgethq.accountLocalMeta.v1'

const emptyMeta = () => ({
    clearedEmergencyAccountId: null,
})

export function readAccountLocalMeta() {
    if (typeof window === 'undefined') return emptyMeta()
    try {
        const raw = window.localStorage.getItem(STORAGE_KEY)
        if (!raw) return emptyMeta()
        const parsed = JSON.parse(raw)
        return {
            clearedEmergencyAccountId: parsed.clearedEmergencyAccountId ?? null,
        }
    } catch {
        return emptyMeta()
    }
}

function writeAccountLocalMeta(meta) {
    try {
        window.localStorage?.setItem?.(STORAGE_KEY, JSON.stringify(meta))
    } catch {
        // ignore incomplete Storage in tests
    }
}

export function isInvestecEmergencyCleared(accountId) {
    return readAccountLocalMeta().clearedEmergencyAccountId === accountId
}

export function setInvestecEmergencyCleared(accountId) {
    const meta = readAccountLocalMeta()
    meta.clearedEmergencyAccountId = accountId
    writeAccountLocalMeta(meta)
}

export function clearInvestecEmergencyCleared() {
    const meta = readAccountLocalMeta()
    meta.clearedEmergencyAccountId = null
    writeAccountLocalMeta(meta)
}

export function withInvestecEmergencyOverlay(account) {
    if (!account) return account
    if (isInvestecEmergencyCleared(account.id)) {
        return { ...account, is_emergency_fund_account: false }
    }
    return account
}
