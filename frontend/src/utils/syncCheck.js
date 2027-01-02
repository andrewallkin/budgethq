const DAILY_KEY = 'budgethq.syncCheckDaily.v1'
const DISMISS_KEY = 'budgethq.syncCheckDismiss.v1'

export function sastCalendarDay(date = new Date()) {
    return new Intl.DateTimeFormat('en-CA', {
        timeZone: 'Africa/Johannesburg',
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
    }).format(date)
}

/** Worth a top-of-page warning; hidden duplicates alone do not qualify. */
export function reconcileHasProblem(result) {
    if (!result || typeof result !== 'object') return false
    if (result.in_sync === false) return true
    if ((result.ambiguous_matches?.length ?? 0) > 0) return true
    if ((result.ambiguous_payments?.length ?? 0) > 0) return true
    return false
}

export function syncProblemFingerprint(summary) {
    if (!summary) return ''
    const accounts = (summary.problems || [])
        .map((item) => item.id)
        .sort((a, b) => a - b)
        .join(',')
    return `${summary.fromDate}|${summary.toDate}|${accounts}`
}

export function readDailySyncSummary() {
    if (typeof window === 'undefined') return null
    try {
        const raw = window.localStorage.getItem(DAILY_KEY)
        return raw ? JSON.parse(raw) : null
    } catch {
        return null
    }
}

export function writeDailySyncSummary(summary) {
    if (typeof window === 'undefined') return
    try {
        window.localStorage?.setItem?.(DAILY_KEY, JSON.stringify(summary))
    } catch {
        // Test environments may not implement Storage fully.
    }
}

export function readDismissedSyncFingerprint() {
    if (typeof window === 'undefined') return null
    return window.sessionStorage.getItem(DISMISS_KEY)
}

export function writeDismissedSyncFingerprint(fingerprint) {
    if (typeof window === 'undefined') return
    try {
        if (!fingerprint) window.sessionStorage?.removeItem?.(DISMISS_KEY)
        else window.sessionStorage?.setItem?.(DISMISS_KEY, fingerprint)
    } catch {
        // ignore
    }
}

export function summaryFromManualResults(fromDate, toDate, checked) {
    const problems = checked
        .filter((item) => !item.error && reconcileHasProblem(item.result))
        .map((item) => ({ id: item.id, name: item.name }))
    return {
        day: sastCalendarDay(),
        fromDate,
        toDate,
        problems,
    }
}