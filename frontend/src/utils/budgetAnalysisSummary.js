import { EXPENSE_CATEGORIES } from './transactionCategories'
import {
    isEligibleSavingsFundingTransfer,
    isRoutineNonLinkableTransferDescription,
} from './transactionLinkEligibility'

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

function countsTowardTotalSpent(txn, monthly) {
    if (!txn || txn.hidden || txn.transaction_type !== 'DEBIT') return false
    if (!txn.category) return true
    if (txn.category === 'transfers') return false
    if (!EXPENSE_CATEGORIES.includes(txn.category)) return false
    if (SAVINGS_OR_LOAN.has(txn.category) && !isBudgetedCategory(monthly, txn.category)) return false
    return true
}

function creditKind(txn, primaryAccountId) {
    if (!txn || txn.hidden || txn.transaction_type !== 'CREDIT') return null
    if (txn.category === 'refund' || txn.category === 'reimbursements') return txn.category
    if (txn.category !== 'transfers') return null
    if (isRoutineNonLinkableTransferDescription(txn.description)) return null
    const linked = (txn.linked_debits || []).length > 0
    if (linked || isEligibleSavingsFundingTransfer(txn, primaryAccountId)) return 'transfers'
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
 * Available adds refund credits, reimbursement credits, and savings-funding
 * transfer credits once each.
 * Remaining is available minus total spent.
 */
export function buildBudgetAnalysis(budget, transactions, primaryAccountId) {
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

    txns.forEach((txn) => {
        if (!countsTowardTotalSpent(txn, monthly)) return
        const gross = debitGross(txn)
        const category = txn.category || 'uncategorized'
        grossByCategory[category] = (grossByCategory[category] || 0) + gross
        totalSpent += gross
        if (isBudgetedCategory(monthly, category)) {
            const net = netDebit(txn)
            netByCategory[category] += net
            spentInBudget += net
        }
    })

    let refunds = 0
    let reimbursements = 0
    let savingsFunding = 0
    const credits = []

    txns.forEach((txn) => {
        const kind = creditKind(txn, primaryAccountId)
        if (!kind) return
        const amount = debitGross(txn)
        const allocated = (txn.linked_debits || []).reduce((sum, link) => sum + (Number(link.link_amount) || 0), 0)
        if (kind === 'refund') refunds += amount
        else if (kind === 'reimbursements') reimbursements += amount
        else savingsFunding += amount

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

    return {
        monthly,
        budgeted,
        spentInBudget,
        totalSpent,
        refunds,
        reimbursements,
        savingsFunding,
        available,
        remaining: available - totalSpent,
        netByCategory,
        grossByCategory,
        credits,
        linkedTotal: credits.reduce((sum, credit) => sum + credit.allocated, 0),
        creditsOpen: credits.reduce((sum, credit) => sum + credit.stillOpen, 0),
        creditsReceived: credits.reduce((sum, credit) => sum + credit.amount, 0),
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
