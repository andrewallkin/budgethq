import { EXPENSE_CATEGORIES } from './transactionCategories'

const EPSILON = 0.009
const SAVINGS_OR_LOAN = new Set(['savings', 'loan_repayment'])

function debitGross(txn) {
    return Math.abs(Number(txn.amount) || 0)
}

function linkedOnDebit(txn) {
    return (txn.linked_credits || []).reduce((sum, link) => sum + (Number(link.link_amount) || 0), 0)
}

function netDebit(txn) {
    if (txn.effective_amount != null && txn.effective_amount !== '') {
        return Math.max(0, Number(txn.effective_amount) || 0)
    }
    return Math.max(0, debitGross(txn) - linkedOnDebit(txn))
}

function includedBudgetByCategory(budget) {
    const monthly = { uncategorized: 0 }
    EXPENSE_CATEGORIES.forEach((key) => { monthly[key] = 0 })
    if (!budget) return monthly

    const items = [...(budget.needs || []), ...(budget.wants || []), ...(budget.savings || [])]
    items.forEach((item) => {
        if (item.excluded) return
        const category = item.transaction_category || 'uncategorized'
        if (Object.prototype.hasOwnProperty.call(monthly, category)) {
            monthly[category] += Number(item.amount) || 0
        }
    })
    return monthly
}

function isBudgetedCategory(monthly, category) {
    return EXPENSE_CATEGORIES.includes(category) && (monthly[category] || 0) > EPSILON
}

function goalsaveFunded(txn) {
    if (!txn?.funded_by_manual_account_id && !txn?.funded_by_investec_account_id) return 0
    const gross = debitGross(txn)
    if (txn.funded_amount == null || txn.funded_amount === '') return gross
    return Math.min(gross, Math.max(0, Number(txn.funded_amount) || 0))
}

function splitIsFunded(split) {
    return Boolean(split?.funded_by_manual_account_id || split?.funded_by_investec_account_id)
}

function countsTowardTotalSpent(txn, monthly) {
    if (!txn || txn.hidden || txn.transaction_type !== 'DEBIT') return false
    if (txn.status === 'PENDING') return false
    if ((txn.splits || []).length > 0) return true
    if (!txn.category) return true
    if (txn.category === 'transfers') return false
    if (!EXPENSE_CATEGORIES.includes(txn.category)) return false
    if (SAVINGS_OR_LOAN.has(txn.category) && !isBudgetedCategory(monthly, txn.category)) return false
    return true
}

function creditKind(txn) {
    if (!txn || txn.hidden || txn.transaction_type !== 'CREDIT') return null
    if (txn.category === 'refund' || txn.category === 'reimbursements') return txn.category
    if (txn.category !== 'transfers') return null
    if ((txn.linked_debits || []).length > 0) return 'transfers'
    return null
}

function creditStatus(amount, allocated) {
    if (allocated <= EPSILON) return 'unlinked'
    if (allocated + EPSILON >= amount) return 'full'
    return 'partial'
}

function expenseCoverage(link, debitById) {
    const debit = debitById.get(link.transaction_id)
    const linkAmount = Number(link.link_amount) || 0
    const debitTotal = debit ? debitGross(debit) : Math.abs(Number(link.amount) || 0)
    if (debit) {
        const covered = linkedOnDebit(debit)
        const fullyCovered = covered + EPSILON >= debitGross(debit) && debitGross(debit) > 0
        return {
            linkAmount,
            debitTotal,
            fullyCovered,
            stillOpen: fullyCovered ? 0 : Math.max(0, debitGross(debit) - covered),
        }
    }
    const fullyCovered = debitTotal > 0 && linkAmount + EPSILON >= debitTotal
    return {
        linkAmount,
        debitTotal,
        fullyCovered,
        stillOpen: null,
    }
}

/**
 * Plan vs cash figures for Budget analysis.
 *
 * Budgeted is included monthly pots only.
 * Spent in the budget is net of linked credits, and only in those pots.
 * Total spent is gross expense debits before links, including uncategorised
 * and unbudgeted expenses, excluding internal transfers and savings or loan
 * debits that are not in the budget.
 * Available adds refund credits, reimbursement credits, and the linked
 * amount of transfer credits. Unlinked transfers stay out.
 * Remaining is available minus total spent.
 */
export function buildBudgetAnalysis(budget, transactions) {
    const monthly = includedBudgetByCategory(budget)
    const budgeted = EXPENSE_CATEGORIES.reduce((sum, key) => sum + (monthly[key] || 0), 0)
    const txns = transactions || []
    const debitById = new Map(
        txns.filter((txn) => txn.transaction_type === 'DEBIT').map((txn) => [txn.id, txn])
    )

    const netByCategory = {}
    const grossByCategory = { uncategorized: 0 }
    EXPENSE_CATEGORIES.forEach((key) => {
        netByCategory[key] = 0
        grossByCategory[key] = 0
    })

    let totalSpent = 0
    let spentInBudget = 0

    let goalSaveFunded = 0

    txns.forEach((txn) => {
        if (!countsTowardTotalSpent(txn, monthly)) return
        const splits = txn.splits || []
        if (splits.length > 0) {
            splits.forEach((split) => {
                const amount = Math.abs(Number(split.amount) || 0)
                const category = split.category || 'uncategorized'
                if (splitIsFunded(split)) {
                    goalSaveFunded += amount
                    return
                }
                grossByCategory[category] = (grossByCategory[category] || 0) + amount
                totalSpent += amount
                if (isBudgetedCategory(monthly, category) || category === 'uncategorized') {
                    netByCategory[category] = (netByCategory[category] || 0) + amount
                    if (isBudgetedCategory(monthly, category)) spentInBudget += amount
                }
            })
            return
        }
        const gross = debitGross(txn)
        const funded = goalsaveFunded(txn)
        goalSaveFunded += funded
        const category = txn.category || 'uncategorized'
        grossByCategory[category] = (grossByCategory[category] || 0) + gross
        totalSpent += gross
        if (isBudgetedCategory(monthly, category)) {
            const net = txn.effective_amount != null && txn.effective_amount !== ''
                ? netDebit(txn)
                : Math.max(0, netDebit(txn) - funded)
            netByCategory[category] += net
            spentInBudget += net
        }
    })

    let refunds = 0
    let reimbursements = 0
    let savingsFunding = 0
    const credits = []

    txns.forEach((txn) => {
        const kind = creditKind(txn)
        if (!kind) return
        const amount = debitGross(txn)
        const allocated = (txn.linked_debits || []).reduce((sum, link) => sum + (Number(link.link_amount) || 0), 0)
        if (kind === 'refund') refunds += amount
        else if (kind === 'reimbursements') reimbursements += amount
        else savingsFunding += allocated

        credits.push({
            id: txn.id,
            description: txn.description || 'Credit',
            date: txn.transaction_date,
            kind,
            amount,
            allocated,
            stillOpen: Math.max(0, amount - allocated),
            status: creditStatus(amount, allocated),
            expenses: (txn.linked_debits || []).map((link) => ({
                id: link.link_id,
                description: link.description || 'Expense',
                category: link.category,
                ...expenseCoverage(link, debitById),
            })),
        })
    })

    credits.sort((a, b) => {
        const da = a.date ? new Date(a.date) : new Date(0)
        const db = b.date ? new Date(b.date) : new Date(0)
        return db - da
    })

    const available = budgeted + refunds + reimbursements + savingsFunding
    const items = [...(budget?.needs || []), ...(budget?.wants || []), ...(budget?.savings || [])]
    const FIXED_DEFAULTS = new Set(['bills', 'subscriptions', 'savings', 'loan_repayment'])
    const categoryAmounts = {}
    items.forEach((item) => {
        if (item.excluded) return
        const category = item.transaction_category || 'uncategorized'
        const tier = item.allocation_tier || (item.type === 'savings' || FIXED_DEFAULTS.has(category) ? 'fixed' : 'disposable')
        if (!categoryAmounts[category]) categoryAmounts[category] = { fixed: 0, disposable: 0 }
        categoryAmounts[category][tier] += Number(item.amount) || 0
    })
    const sharesFor = (category) => {
        const amounts = categoryAmounts[category]
        if (!amounts || (amounts.fixed + amounts.disposable) <= EPSILON) {
            return FIXED_DEFAULTS.has(category) ? { fixed: 1, disposable: 0 } : { fixed: 0, disposable: 1 }
        }
        const total = amounts.fixed + amounts.disposable
        return { fixed: amounts.fixed / total, disposable: amounts.disposable / total }
    }
    const tierFor = (category) => {
        const shares = sharesFor(category)
        if (shares.fixed > 0 && shares.disposable > 0) return 'mixed'
        return shares.fixed > 0 ? 'fixed' : 'disposable'
    }
    let disposableBudgeted = 0
    let disposableSpent = 0
    let fixedBudgeted = 0
    let fixedSpent = 0
    EXPENSE_CATEGORIES.forEach((key) => {
        const shares = sharesFor(key)
        const amounts = categoryAmounts[key]
        if (amounts && amounts.fixed > 0 && amounts.disposable > 0) {
            fixedBudgeted += amounts.fixed
            disposableBudgeted += amounts.disposable
            fixedSpent += (netByCategory[key] || 0) * shares.fixed
            disposableSpent += (netByCategory[key] || 0) * shares.disposable
            return
        }
        if (tierFor(key) === 'fixed') {
            fixedBudgeted += monthly[key] || 0
            fixedSpent += netByCategory[key] || 0
        } else {
            disposableBudgeted += monthly[key] || 0
            disposableSpent += netByCategory[key] || 0
        }
    })
    disposableSpent += netByCategory.uncategorized || 0

    return {
        monthly,
        budgeted,
        spentInBudget,
        totalSpent,
        refunds,
        reimbursements,
        savingsFunding,
        goalSaveFunded,
        available,
        remaining: available - totalSpent,
        netByCategory,
        grossByCategory,
        credits,
        linkedTotal: credits.reduce((sum, credit) => sum + credit.allocated, 0),
        creditsOpen: credits.reduce((sum, credit) => sum + credit.stillOpen, 0),
        creditsReceived: credits.reduce((sum, credit) => sum + credit.amount, 0),
        disposableBudgeted,
        disposableSpent,
        disposableRemaining: disposableBudgeted - disposableSpent,
        fixedBudgeted,
        fixedSpent,
        categoryTier: Object.fromEntries(EXPENSE_CATEGORIES.concat(['uncategorized']).map((key) => [key, tierFor(key)])),
    }
}

export function debitsForCategory(transactions, category) {
    return (transactions || [])
        .filter((txn) => txn.transaction_type === 'DEBIT' && !txn.hidden && txn.category === category)
        .sort((a, b) => {
            const da = a.transaction_date ? new Date(a.transaction_date) : new Date(0)
            const db = b.transaction_date ? new Date(b.transaction_date) : new Date(0)
            return db - da
        })
}
