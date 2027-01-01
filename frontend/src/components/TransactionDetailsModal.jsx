import { useEffect, useState } from 'react'
import axios from 'axios'
import { Trash2, Eye, EyeOff } from 'lucide-react'
import BlurredValue from './BlurredValue'
import { formatCurrency, formatDateSafe } from '../utils/numberFormatting'
import CoverEditor from './CoverEditor'
import ReceivingAccount from './ReceivingAccount'
import WaitingForCover from './WaitingForCover'
import { CATEGORIES, CATEGORY_LABELS, EXPENSE_CATEGORIES } from '../utils/transactionCategories'
import {
    PaperDialog,
    paperBtnDanger,
    paperBtnGhost,
    paperDivider,
    paperEyebrow,
    paperMoney,
    paperMoneyTone,
} from './appUi'

function DetailRow({ label, children }) {
    return (
        <div className="flex items-start justify-between gap-4 py-3">
            <span className="text-sm text-[var(--paper-muted)]">{label}</span>
            <span className="max-w-[60%] text-right text-sm text-[var(--paper-ink)]">{children}</span>
        </div>
    )
}

export default function TransactionDetailsModal({
    isOpen,
    onClose,
    transaction,
    account,
    onDelete,
    deletingId,
    onTransactionUpdated,
    onOpenTransaction,
    primaryAccountId = null,
}) {
    const [showLinkPicker, setShowLinkPicker] = useState(false)
    const [hiding, setHiding] = useState(false)
    const [hideError, setHideError] = useState('')
    const [periodOverride, setPeriodOverride] = useState('')
    const [splitRows, setSplitRows] = useState([])
    const [splitError, setSplitError] = useState('')
    const [note, setNote] = useState('')
    const [createRule, setCreateRule] = useState(false)
    const [periodError, setPeriodError] = useState('')

    useEffect(() => {
        setPeriodOverride(transaction?.budget_period_override || '')
        setNote(transaction?.note || '')
        const existing = transaction?.splits || []
        setSplitRows(
            existing.length > 0
                ? existing.map((split) => ({
                    amount: String(split.amount ?? ''),
                    category: split.category || 'groceries',
                }))
                : [
                    { amount: '', category: transaction?.category && EXPENSE_CATEGORIES.includes(transaction.category) ? transaction.category : 'groceries' },
                    { amount: '', category: 'household_home' },
                ]
        )
        setSplitError('')
        setCreateRule(false)
    }, [transaction?.id, transaction?.budget_period_override, transaction?.note, transaction?.splits, transaction?.category])

    if (!transaction) return null

    const isCredit = transaction.transaction_type === 'CREDIT'
    const isDebit = transaction.transaction_type === 'DEBIT'
    const confidence = transaction.ai_category_confidence
    const isCovered = Boolean(transaction.linked_credits?.length || transaction.linked_debits?.length)
    // Only the daily account can have covers.
    const isDaily = primaryAccountId == null || transaction.account_id === primaryAccountId

    const confidenceTone =
        confidence == null
            ? 'text-[var(--paper-muted)]'
            : confidence >= 0.8
              ? 'text-[var(--paper-olive)]'
              : confidence >= 0.5
                ? 'text-[var(--paper-accent)]'
                : 'text-[var(--paper-brick)]'

    const handleNotDuplicate = async () => {
        setHideError('')
        try {
            await axios.delete(`/api/investec/transactions/${transaction.id}/duplicate-warning`)
            await onTransactionUpdated?.()
        } catch (err) {
            setHideError(err.response?.data?.detail || 'Could not clear the duplicate warning')
        }
    }

    const handleToggleHidden = async () => {
        setHiding(true)
        setHideError('')
        try {
            await axios.patch(`/api/investec/transactions/${transaction.id}`, {
                hidden: !transaction.hidden,
            })
            await onTransactionUpdated?.()
        } catch (err) {
            setHideError(err.response?.data?.detail || 'Failed to update hidden state')
        } finally {
            setHiding(false)
        }
    }

    const displayAmount =
        isDebit && isCovered ? Number(transaction.uncovered_amount) : Math.abs(transaction.amount)

    const signedAmount = isCredit ? Math.abs(Number(displayAmount) || 0) : -Math.abs(Number(displayAmount) || 0)
    const categoryLabel = transaction.category
        ? CATEGORY_LABELS[transaction.category] || transaction.category
        : 'Uncategorized'

    return (
        <>
            <PaperDialog
                open={isOpen}
                onClose={onClose}
                title={transaction.description}
                description={account?.reference_name || account?.account_name || undefined}
                maxWidth="max-w-lg"
                closeOnEscape={!showLinkPicker}
                disableClose={showLinkPicker}
                footer={
                    <>
                        {onDelete ? (
                            <button
                                type="button"
                                onClick={() => onDelete(transaction)}
                                disabled={deletingId === transaction.id}
                                className={paperBtnDanger}
                            >
                                <Trash2 className="h-4 w-4" aria-hidden="true" />
                                {deletingId === transaction.id ? 'Deleting…' : 'Delete'}
                            </button>
                        ) : null}
                        <button
                            type="button"
                            onClick={handleToggleHidden}
                            disabled={hiding}
                            className={paperBtnGhost}
                        >
                            {transaction.hidden ? (
                                <Eye className="h-4 w-4" aria-hidden="true" />
                            ) : (
                                <EyeOff className="h-4 w-4" aria-hidden="true" />
                            )}
                            {hiding ? 'Saving…' : transaction.hidden ? 'Unhide' : 'Hide'}
                        </button>
                        <button type="button" onClick={onClose} className={`${paperBtnGhost} sm:ml-auto`}>
                            Close
                        </button>
                    </>
                }
            >
                <div className="space-y-6">
                    {transaction.possible_duplicate_of_id ? (
                        <div className="rounded-md border border-[var(--paper-brick)]/40 p-4">
                            <p className="text-sm font-medium text-[var(--paper-brick)]">Possible duplicate</p>
                            <p className="mt-1 text-sm text-[var(--paper-muted)]">
                                Another stored transaction has the same amount and nearly the same date. If this is a copy, hide it.
                            </p>
                            <div className="mt-3 flex flex-wrap gap-2">
                                <button
                                    type="button"
                                    className={paperBtnGhost}
                                    onClick={() => onOpenTransaction?.(transaction.possible_duplicate_of_id)}
                                >
                                    View the other one
                                </button>
                                <button type="button" className={paperBtnGhost} onClick={handleNotDuplicate}>
                                    Not a duplicate
                                </button>
                            </div>
                        </div>
                    ) : null}
                    <div className="rounded-md border border-[var(--paper-line)] bg-[var(--paper-canvas)] p-4">
                        <p className={paperEyebrow}>
                            {isDebit && isCovered ? 'Left after covers' : 'Amount'}
                        </p>
                        <BlurredValue>
                            <p className={`mt-1 text-2xl ${paperMoney} ${paperMoneyTone(signedAmount)}`}>
                                {isCredit ? '+' : '-'}
                                {formatCurrency(displayAmount)}
                            </p>
                        </BlurredValue>
                        {isDebit && isCovered && (
                            <p className="mt-1 text-xs text-[var(--paper-muted)]">
                                Posted:{' '}
                                <BlurredValue>{formatCurrency(Math.abs(transaction.amount))}</BlurredValue>
                            </p>
                        )}
                    </div>

                    {isDaily || isCovered ? (
                        <CoverEditor
                            key={transaction.id}
                            transaction={transaction}
                            primaryAccountId={primaryAccountId}
                            onChanged={onTransactionUpdated}
                            onPickerToggle={setShowLinkPicker}
                        />
                    ) : null}

                    {isDebit && isDaily && (transaction.waiting_for_cover || Number(transaction.uncovered_amount) > 0) ? (
                        <WaitingForCover
                            waiting={transaction.waiting_for_cover}
                            note={transaction.waiting_for_cover_note}
                            onSave={async (values) => {
                                await axios.patch(`/api/investec/transactions/${transaction.id}`, values)
                                await onTransactionUpdated?.()
                            }}
                        />
                    ) : null}

                    {isDebit && transaction.status !== 'PENDING' ? (
                        <ReceivingAccount key={`receiving-${transaction.id}`} transaction={transaction} onChanged={onTransactionUpdated} />
                    ) : null}

                    {hideError && (
                        <p role="alert" className="text-sm text-[var(--paper-brick)]">{hideError}</p>
                    )}

                    {transaction.hidden && (
                        <p className="text-sm text-[var(--paper-muted)]">
                            This transaction is hidden from listings and budget totals.
                        </p>
                    )}

                    {isDebit && (
                        <form
                            className="space-y-2"
                            onSubmit={async (event) => {
                                event.preventDefault()
                                setSplitError('')
                                const total = Math.abs(Number(transaction.amount) || 0)
                                const cleaned = splitRows
                                    .map((row) => ({
                                        amount: Number(row.amount) || 0,
                                        category: row.category,
                                    }))
                                    .filter((row) => row.amount > 0)
                                const allocated = cleaned.reduce((sum, row) => sum + row.amount, 0)
                                if (cleaned.length === 0) {
                                    try {
                                        await axios.put(`/api/investec/transactions/${transaction.id}/splits`, { splits: [] })
                                        await onTransactionUpdated?.()
                                    } catch (err) {
                                        setSplitError(err.response?.data?.detail || 'Failed to clear splits')
                                    }
                                    return
                                }
                                if (Math.abs(allocated - total) > 0.01) {
                                    setSplitError(`Split amounts must add up to ${formatCurrency(total)}. Remaining ${formatCurrency(total - allocated)}.`)
                                    return
                                }
                                try {
                                    await axios.put(`/api/investec/transactions/${transaction.id}/splits`, { splits: cleaned })
                                    await onTransactionUpdated?.()
                                } catch (err) {
                                    setSplitError(err.response?.data?.detail || 'Failed to save splits')
                                }
                            }}
                        >
                            <p className={paperEyebrow}>Split</p>
                            {splitRows.map((row, index) => (
                                <div key={`split-${index}`} className="grid grid-cols-1 gap-2 sm:grid-cols-[7rem_1fr]">
                                    <div>
                                        <label className="sr-only" htmlFor={`split-amount-${index}`}>Split amount {index + 1}</label>
                                        <input
                                            id={`split-amount-${index}`}
                                            type="number"
                                            min="0"
                                            step="0.01"
                                            value={row.amount}
                                            onChange={(e) => setSplitRows((prev) => prev.map((item, i) => i === index ? { ...item, amount: e.target.value } : item))}
                                            onBlur={() => {
                                                const total = Math.abs(Number(transaction.amount) || 0)
                                                const allocated = splitRows.reduce((sum, item) => sum + (Number(item.amount) || 0), 0)
                                                if (allocated > 0 && Math.abs(allocated - total) > 0.01) {
                                                    setSplitError(`Remaining ${formatCurrency(total - allocated)}`)
                                                } else {
                                                    setSplitError('')
                                                }
                                            }}
                                            placeholder="Amount"
                                            className="w-full rounded-md border border-[var(--paper-line)] bg-[var(--paper-card)] px-3 py-2 text-sm"
                                        />
                                    </div>
                                    <div>
                                        <label className="sr-only" htmlFor={`split-category-${index}`}>Split category {index + 1}</label>
                                        <select
                                            id={`split-category-${index}`}
                                            value={row.category}
                                            onChange={(e) => setSplitRows((prev) => prev.map((item, i) => i === index ? { ...item, category: e.target.value } : item))}
                                            className="w-full rounded-md border border-[var(--paper-line)] bg-[var(--paper-card)] px-3 py-2 text-sm"
                                        >
                                            {CATEGORIES.map((cat) => (
                                                <option key={cat} value={cat}>{CATEGORY_LABELS[cat] || cat}</option>
                                            ))}
                                        </select>
                                    </div>
                                </div>
                            ))}
                            <p className="text-xs text-[var(--paper-muted)]">
                                Remaining{' '}
                                {formatCurrency(
                                    Math.abs(Number(transaction.amount) || 0)
                                    - splitRows.reduce((sum, row) => sum + (Number(row.amount) || 0), 0)
                                )}
                            </p>
                            {splitError && <p className="text-sm text-[var(--paper-brick)]" role="alert">{splitError}</p>}
                            <div className="flex gap-2">
                                <button
                                    type="button"
                                    className={`${paperBtnGhost} flex-1`}
                                    onClick={() => setSplitRows((prev) => [...prev, { amount: '', category: 'groceries' }])}
                                >
                                    Add split
                                </button>
                                <button type="submit" className={`${paperBtnGhost} flex-1`}>
                                    Save split
                                </button>
                            </div>
                        </form>
                    )}

                    <form
                        className="space-y-2"
                        onSubmit={async (event) => {
                            event.preventDefault()
                            setPeriodError('')
                            try {
                                await axios.patch(`/api/investec/transactions/${transaction.id}`, {
                                    budget_period_override: periodOverride || null,
                                    note: note || null,
                                })
                                if (createRule) {
                                    await axios.post(`/api/investec/transactions/${transaction.id}/create-rule`)
                                }
                                await onTransactionUpdated?.()
                            } catch (err) {
                                setPeriodError(err.response?.data?.detail || 'Failed to save period override')
                            }
                        }}
                    >
                        <p className={paperEyebrow}>Budget period</p>
                        <label className="sr-only" htmlFor="txn-period-override">Budget period override</label>
                        <input
                            id="txn-period-override"
                            type="month"
                            value={periodOverride}
                            onChange={(e) => setPeriodOverride(e.target.value)}
                            className="w-full rounded-md border border-[var(--paper-line)] bg-[var(--paper-card)] px-3 py-2 text-sm"
                        />
                        <label className="block text-xs text-[var(--paper-muted)]" htmlFor="txn-note">Note</label>
                        <input
                            id="txn-note"
                            type="text"
                            value={note}
                            onChange={(e) => setNote(e.target.value)}
                            className="w-full rounded-md border border-[var(--paper-line)] bg-[var(--paper-card)] px-3 py-2 text-sm"
                        />
                        {transaction.user_corrected && transaction.category ? (
                            <label className="flex items-center gap-2 text-sm text-[var(--paper-ink)]">
                                <input
                                    type="checkbox"
                                    checked={createRule}
                                    onChange={(e) => setCreateRule(e.target.checked)}
                                />
                                Create rule from this
                            </label>
                        ) : null}
                        {periodError && <p className="text-sm text-[var(--paper-brick)]" role="alert">{periodError}</p>}
                        <button type="submit" className={`${paperBtnGhost} w-full`}>
                            Save period override
                        </button>
                    </form>

                    <div className={paperDivider}>
                        <DetailRow label="Category">{categoryLabel}</DetailRow>
                        <DetailRow label="Category source">
                            {{
                                rule: 'Rule',
                                ai: 'AI',
                                user: 'Manual',
                                pending: 'Pending',
                                account: 'Own account',
                            }[transaction.category_source] || '—'}
                        </DetailRow>
                        <DetailRow label="Date">
                            {formatDateSafe(transaction.transaction_date, {
                                day: 'numeric',
                                month: 'long',
                                year: 'numeric',
                            })}
                        </DetailRow>
                        <DetailRow label="Type">{isCredit ? 'Credit' : 'Debit'}</DetailRow>
                        <DetailRow label="Status">
                            <span
                                className={
                                    transaction.status === 'PENDING'
                                        ? 'text-[var(--paper-accent)]'
                                        : 'text-[var(--paper-ink)]'
                                }
                            >
                                {transaction.status === 'PENDING' ? 'Pending' : 'Posted'}
                            </span>
                        </DetailRow>
                        <DetailRow label="AI confidence">
                            <span className={confidenceTone}>
                                {confidence != null ? `${Math.round(confidence * 100)}%` : '—'}
                            </span>
                        </DetailRow>
                        <DetailRow label="Manually set">{transaction.user_corrected ? 'Yes' : 'No'}</DetailRow>
                    </div>
                </div>
            </PaperDialog>

        </>
    )
}
