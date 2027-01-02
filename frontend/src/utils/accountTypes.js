export const ACCOUNT_TYPES = [
    { value: 'transactional', label: 'Transactional' },
    { value: 'savings', label: 'Savings' },
    { value: 'loan', label: 'Loan' },
]

export const ACCOUNT_KINDS = [
    { value: 'everyday', label: 'Everyday' },
    { value: 'savings', label: 'Savings' },
    { value: 'emergency_fund', label: 'Emergency fund' },
    { value: 'loan', label: 'Loan' },
]

export const accountTypeLabel = (value) => ACCOUNT_TYPES.find((type) => type.value === value)?.label || value

export const accountKindLabel = (value) => ACCOUNT_KINDS.find((kind) => kind.value === value)?.label || value

export function investecAccountKind(account) {
    if (!account?.account_type) return ''
    if (account.account_type === 'loan') return 'loan'
    if (account.is_emergency_fund_account && account.account_type === 'savings') return 'emergency_fund'
    if (account.account_type === 'savings') return 'savings'
    if (account.account_type === 'transactional') return 'everyday'
    return ''
}

export function manualAccountKind(account) {
    if (!account?.account_type) return ''
    if (account.account_type === 'loan') return 'loan'
    if (account.is_emergency_savings && account.account_type === 'savings') return 'emergency_fund'
    if (account.account_type === 'savings') return 'savings'
    if (account.account_type === 'transactional') return 'everyday'
    return ''
}

export function kindSetsUnderlyingType(currentType, nextKind) {
    if (!nextKind) return false
    if (nextKind === 'emergency_fund') return currentType !== 'savings'
    return currentType !== nextKind && !(nextKind === 'everyday' && currentType === 'transactional')
}

export function patchFromInvestecKind(kind) {
    switch (kind) {
        case 'everyday':
            return { account_type: 'transactional', is_emergency_fund_account: false }
        case 'savings':
            return { account_type: 'savings', is_emergency_fund_account: false }
        case 'emergency_fund':
            return { account_type: 'savings', is_emergency_fund_account: true }
        case 'loan':
            return { account_type: 'loan', is_emergency_fund_account: false }
        default:
            return {}
    }
}

export function patchFromManualKind(kind) {
    switch (kind) {
        case 'everyday':
            return { account_type: 'transactional', is_emergency_savings: false }
        case 'savings':
            return { account_type: 'savings', is_emergency_savings: false }
        case 'emergency_fund':
            return { account_type: 'savings', is_emergency_savings: true }
        case 'loan':
            return { account_type: 'loan', is_emergency_savings: false }
        default:
            return {}
    }
}

export function statusMarksForInvestec(account) {
    const marks = []
    const kind = investecAccountKind(account)
    const typeLabel = account.account_type ? accountTypeLabel(account.account_type) : null

    if (kind === 'everyday') {
        marks.push({ label: 'Everyday', className: 'text-[var(--paper-ink)]' })
    } else if (kind === 'savings') {
        marks.push({ label: 'Savings', className: 'text-[var(--paper-ink)]' })
    } else if (kind === 'loan') {
        marks.push({ label: 'Loan', className: 'text-[var(--paper-brick)]' })
    } else if (kind === 'emergency_fund') {
        marks.push({ label: 'Emergency fund', className: 'text-[var(--paper-olive)]' })
    } else if (typeLabel) {
        marks.push({ label: typeLabel, className: 'text-[var(--paper-ink)]' })
    }

    if (account.is_emergency_fund_account && kind !== 'emergency_fund') {
        marks.push({ label: 'Emergency fund', className: 'text-[var(--paper-olive)]' })
    }
    if (account.is_primary && kind === 'everyday') {
        marks.push({ label: 'Primary', className: 'text-[var(--paper-ink)]' })
    }
    return marks
}

export function statusMarksForManual(account) {
    const marks = []
    const kind = manualAccountKind(account)
    const typeLabel = account.account_type ? accountTypeLabel(account.account_type) : null

    if (kind === 'everyday') marks.push({ label: 'Everyday', className: 'text-[var(--paper-ink)]' })
    else if (kind === 'savings') marks.push({ label: 'Savings', className: 'text-[var(--paper-ink)]' })
    else if (kind === 'loan') marks.push({ label: 'Loan', className: 'text-[var(--paper-brick)]' })
    else if (kind === 'emergency_fund') marks.push({ label: 'Emergency fund', className: 'text-[var(--paper-olive)]' })
    else if (typeLabel) marks.push({ label: typeLabel, className: 'text-[var(--paper-ink)]' })

    if (account.is_emergency_savings && kind !== 'emergency_fund') {
        marks.push({ label: 'Emergency fund', className: 'text-[var(--paper-olive)]' })
    }
    return marks
}