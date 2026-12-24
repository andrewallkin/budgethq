import { EARNINGS_CATEGORIES, OFFSET_CATEGORIES } from './transactionCategories'

const MONTH_NAMES =
    'JANUARY|FEBRUARY|MARCH|APRIL|MAY|JUNE|JULY|AUGUST|SEPTEMBER|OCTOBER|NOVEMBER|DECEMBER'
const MONTH_ABBREV = 'JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC'

const ROUTINE_NON_LINKABLE_PATTERNS = [
    new RegExp(`\\b(?:${MONTH_NAMES})\\s+SPENDING\\s+TRANSFER\\b`, 'i'),
    new RegExp(`\\b(?:${MONTH_NAMES})\\s+DEBIT\\s+ORDERS\\s+TRANSFER\\b`, 'i'),
    new RegExp(`\\bVF\\s+(?:${MONTH_ABBREV})\\s+REPAYMENT\\s+EXTRA\\s+TRANSFER\\b`, 'i'),
]

export function isRoutineNonLinkableTransferDescription(description) {
    const text = description || ''
    return ROUTINE_NON_LINKABLE_PATTERNS.some((pattern) => pattern.test(text))
}

export function isEligibleSavingsFundingTransfer(txn, primaryAccountId) {
    return false
}

export function creditMayPassThrough(txn) {
    return Boolean(txn && txn.transaction_type === 'CREDIT' && EARNINGS_CATEGORIES.includes(txn.category))
}

export function creditMayLinkToDebit(txn, primaryAccountId) {
    if (!txn || txn.transaction_type !== 'CREDIT') {
        return false
    }
    if (OFFSET_CATEGORIES.includes(txn.category)) {
        return true
    }
    return isEligibleSavingsFundingTransfer(txn, primaryAccountId)
}