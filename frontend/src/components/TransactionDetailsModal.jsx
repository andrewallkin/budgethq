import { useEffect, useState } from 'react'
import axios from 'axios'
import { Trash2, Eye, EyeOff, ChevronDown, ChevronUp } from 'lucide-react'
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
    paperField,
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

function Disclosure({ title, open, onToggle, children, visibleWhenCollapsed = null }) {
    return (
        <div className="rounded-md border border-[var(--paper-line)]">
            <button
                type="button"
                onClick={onToggle}
                aria-expanded={open}
                className="flex min-h-11 w-full cursor-pointer items-center justify-between gap-2 px-3 py-2 text-left text-sm font-medium text-[var(--paper-ink)]"
            >
                <span>{title}</span>
                {open ? <ChevronUp className="h-4 w-4 shrink-0" aria-hidden /> : <ChevronDown className="h-4 w-4 shrink-0" aria-hidden />}
            </button>
            {!open && visibleWhenCollapsed ? (
                <div className="border-t border-[var(--paper-line)] px-3 py-2 text-sm text-[var(--paper-muted)]">
                    {visibleWhenCollapsed}
                </div>
            ) : null}
            {open ? <div className="border-t border-[var(--paper-line)] p-3">{children}</div> : null}
        </div>
    )
}

const EMPTY_SPLIT = { amount: '', category: '' }

export default function TransactionDetailsModal({
    isOpen,
    onClose,
    transaction,
    account,
    accounts = [],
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
    const [splitEditing, setSplitEditing] = useState(false)
    const [splitError, setSplitError] = useState('')
    const [note, setNote] = useState('')
    const [savedNote, setSavedNote] = useState('')
    const [noteSaving, setNoteSaving] = useState(false)
    const [noteMessage, setNoteMessage] = useState('')
    const [noteError, setNoteError] = useState('')
    const [createRule, setCreateRule] = useState(false)
    const [periodError, setPeriodError] = useState('')
    const [periodSaving, setPeriodSaving] = useState(false)
    const [moreOpen, setMoreOpen] = useState(false)
    const [waitingOpen, setWaitingOpen] = useState(false)
    const [periodOpen, setPeriodOpen] = useState(false)

    useEffect(() => {
        setPeriodOverride(transaction?.budget_period_override || '')
        const n = transaction?.note || ''
        setNote(n)
        setSavedNote(n)
        const existing = transaction?.splits || []
        setSplitRows(
            existing.length > 0
                ? existing.map((split) => ({
                    amount: String(split.amount ?? ''),
                    category: split.category || '',
                }))
                : [{ ...EMPTY_SPLIT }, { ...EMPTY_SPLIT }],
        )
        setSplitEditing(false)
        setSplitError('')
        setCreateRule(false)
        setNoteMessage('')
        setNoteError('')
        setWaitingOpen(Boolean(transaction?.waiting_for_cover))
        setPeriodOpen(Boolean(transaction?.budget_period_override))
        setMoreOpen(
            Boolean(
                transaction?.receiving_account_id
                || (transaction?.receiving_account_source === 'user' && !transaction?.receiving_account_id),
            ),
        )
    }, [transaction?.id, transaction?.budget_period_override, transaction?.note, transaction?.splits, transaction?.category, transaction?.waiting_for_cover, transaction?.receiving_account_id, transaction?.receiving_account_source])

    if (!transaction) return null

    const noteDirty = note !== savedNote
    const requestClose = () => {
        if (noteDirty) {
            const ok = window.confirm('You have an unsaved note. Close without saving?')
            if (!ok) return
        }
        onClose()
    }

    const isCredit = transaction.transaction_type === 'CREDIT'
    const isDebit = transaction.transaction_type === 'DEBIT'
    const confidence = transaction.ai_category_confidence
    const isCovered = Boolean(transaction.linked_credits?.length || transaction.linked_debits?.length)
    const isDaily = primaryAccountId == null || transaction.account_id === primaryAccountId

    const confidenceTone =
        confidence == null
            ? 'text-[var(--paper-muted)]'
            : confidence >= 0.8
              ? 'text-[var(--paper-olive)]'
              : confidence >= 0.5
                ? 'text-[var(--paper-accent)]'
                : 'text-[var(--paper-brick)]'

    const receivingAccount = accounts.find((a) => a.id === transaction.receiving_account_id)
    const receivingLabel = (() => {
        if (transaction.receiving_account_source === 'auto' && receivingAccount) {
            const name = receivingAccount.reference_name || receivingAccount.account_name
            return `Moved to: ${name}, automatic`
        }
        if (transaction.receiving_account_source === 'user' && receivingAccount) {
            const name = receivingAccount.reference_name || receivingAccount.account_name
            return `Moved to: ${name}`
        }
        if (transaction.receiving_account_source === 'user' && !transaction.receiving_account_id) {
            return 'Not your own account'
        }
        return null
    })()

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

    const saveNote = async () => {
        setNoteSaving(true)
        setNoteError('')
        setNoteMessage('')
        try {
            await axios.patch(`/api/investec/transactions/${transaction.id}/note`, { note: note || null })
            setSavedNote(note)
            setNoteMessage(note ? 'Note saved.' : 'Note cleared.')
            await onTransactionUpdated?.()
        } catch (err) {
            setNoteError(err.response?.data?.detail || 'Could not save the note.')
        } finally {
            setNoteSaving(false)
        }
    }

    const savePeriod = async (event) => {
        event.preventDefault()
        setPeriodSaving(true)
        setPeriodError('')
        try {
            await axios.patch(`/api/investec/transactions/${transaction.id}`, {
                budget_period_override: periodOverride || null,
            })
            if (createRule) {
                await axios.post(`/api/investec/transactions/${transaction.id}/create-rule`)
            }
            await onTransactionUpdated?.()
        } catch (err) {
            setPeriodError(err.response?.data?.detail || 'Failed to save budget period')
        } finally {
            setPeriodSaving(false)
        }
    }

    const saveSplits = async () => {
        setSplitError('')
        const total = Math.abs(Number(transaction.amount) || 0)
        const cleaned = splitRows
            .map((row) => ({
                amount: Number(row.amount) || 0,
                category: row.category,
            }))
            .filter((row) => row.amount > 0)
        if (cleaned.length === 0) {
            await axios.put(`/api/investec/transactions/${transaction.id}/splits`, { splits: [] })
            setSplitEditing(false)
            await onTransactionUpdated?.()
            return
        }
        if (cleaned.some((row) => !row.category)) {
            setSplitError('Choose a category for each split amount.')
            return
        }
        const allocated = cleaned.reduce((sum, row) => sum + row.amount, 0)
        if (Math.abs(allocated - total) > 0.01) {
            setSplitError(`Split amounts must add up to ${formatCurrency(total)}.`)
            return
        }
        await axios.put(`/api/investec/transactions/${transaction.id}/splits`, { splits: cleaned })
        setSplitEditing(false)
        await onTransactionUpdated?.()
    }

    const displayAmount =
        isDebit && isCovered ? Number(transaction.uncovered_amount) : Math.abs(transaction.amount)
    const signedAmount = isCredit ? Math.abs(Number(displayAmount) || 0) : -Math.abs(Number(displayAmount) || 0)
    const categoryLabel = transaction.category
        ? CATEGORY_LABELS[transaction.category] || transaction.category
        : 'Uncategorized'
    const hasSplits = (transaction.splits || []).length > 0

    return (
        <PaperDialog
            open={isOpen}
            onClose={requestClose}
            title={transaction.description}
            description={account?.reference_name || account?.account_name || undefined}
            maxWidth="max-w-lg"
            closeOnEscape={!showLinkPicker && !noteDirty}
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
                    <button type="button" onClick={requestClose} className={`${paperBtnGhost} sm:ml-auto`}>
                        Close
                    </button>
                </>
            }
        >
            <div className="space-y-5">
                <div className="rounded-md border border-[var(--paper-line)] bg-[var(--paper-canvas)] p-4">
                    <p className={paperEyebrow}>{isDebit && isCovered ? 'Left after covers' : 'Amount'}</p>
                    <BlurredValue>
                        <p className={`mt-1 text-2xl ${paperMoney} ${paperMoneyTone(signedAmount)}`}>
                            {isCredit ? '+' : '-'}
                            {formatCurrency(displayAmount)}
                        </p>
                    </BlurredValue>
                </div>

                <div className={`rounded-md border border-[var(--paper-line)] ${paperDivider}`}>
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
                        <span className={transaction.status === 'PENDING' ? 'text-[var(--paper-accent)]' : ''}>
                            {transaction.status === 'PENDING' ? 'Pending' : 'Posted'}
                        </span>
                    </DetailRow>
                    <DetailRow label="AI confidence">
                        <span className={confidenceTone}>
                            {confidence != null ? `${Math.round(confidence * 100)}%` : '—'}
                        </span>
                    </DetailRow>
                    <DetailRow label="Manually set">{transaction.user_corrected ? 'Yes' : 'No'}</DetailRow>
                    {receivingLabel ? (
                        <DetailRow label="Moved to">
                            <span>{receivingLabel}</span>
                        </DetailRow>
                    ) : null}
                    {savedNote ? <DetailRow label="Note">{savedNote}</DetailRow> : null}
                </div>

                {transaction.possible_duplicate_of_id ? (
                    <div className="rounded-md border border-[var(--paper-brick)]/40 p-4">
                        <p className="text-sm font-medium text-[var(--paper-brick)]">Possible duplicate</p>
                        <div className="mt-3 flex flex-wrap gap-2">
                            <button type="button" className={paperBtnGhost} onClick={() => onOpenTransaction?.(transaction.possible_duplicate_of_id)}>
                                View the other one
                            </button>
                            <button type="button" className={paperBtnGhost} onClick={handleNotDuplicate}>
                                Not a duplicate
                            </button>
                        </div>
                    </div>
                ) : null}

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
                    <Disclosure
                        title="Waiting to be covered"
                        open={waitingOpen}
                        onToggle={() => setWaitingOpen((v) => !v)}
                        visibleWhenCollapsed={
                            transaction.waiting_for_cover ? 'On — left out of Spent for now' : null
                        }
                    >
                        <WaitingForCover
                            waiting={transaction.waiting_for_cover}
                            note={transaction.waiting_for_cover_note}
                            onSave={async (values) => {
                                await axios.patch(`/api/investec/transactions/${transaction.id}`, values)
                                await onTransactionUpdated?.()
                            }}
                        />
                    </Disclosure>
                ) : null}

                <section className="space-y-2">
                    <p className={paperEyebrow}>Note</p>
                    <input
                        id="txn-note"
                        type="text"
                        maxLength={255}
                        value={note}
                        onChange={(e) => setNote(e.target.value)}
                        className={paperField}
                        aria-describedby="txn-note-hint"
                    />
                    <p id="txn-note-hint" className="text-xs text-[var(--paper-muted)]">
                        {note.length}/255 characters. Separate from the budget period.
                    </p>
                    {noteError ? <p role="alert" className="text-sm text-[var(--paper-brick)]">{noteError}</p> : null}
                    {noteMessage ? <p className="text-sm text-[var(--paper-olive)]">{noteMessage}</p> : null}
                    <button type="button" disabled={noteSaving || !noteDirty} className={paperBtnGhost} onClick={saveNote}>
                        {noteSaving ? 'Saving…' : 'Save note'}
                    </button>
                </section>

                <Disclosure
                    title="Budget period"
                    open={periodOpen}
                    onToggle={() => setPeriodOpen((v) => !v)}
                    visibleWhenCollapsed={transaction.budget_period_override || null}
                >
                    <form className="space-y-2" onSubmit={savePeriod}>
                        <input
                            type="month"
                            value={periodOverride}
                            onChange={(e) => setPeriodOverride(e.target.value)}
                            className={paperField}
                            aria-label="Budget period override"
                        />
                        {transaction.user_corrected && transaction.category ? (
                            <label className="flex items-center gap-2 text-sm">
                                <input type="checkbox" checked={createRule} onChange={(e) => setCreateRule(e.target.checked)} />
                                Create rule from this
                            </label>
                        ) : null}
                        {periodError ? <p role="alert" className="text-sm text-[var(--paper-brick)]">{periodError}</p> : null}
                        <button type="submit" disabled={periodSaving} className={paperBtnGhost}>
                            {periodSaving ? 'Saving…' : 'Save period override'}
                        </button>
                    </form>
                </Disclosure>

                {isDebit ? (
                    <div className="space-y-2">
                        {hasSplits && !splitEditing ? (
                            <div className="rounded-md border border-[var(--paper-line)] p-3 text-sm">
                                <p className={paperEyebrow}>Split</p>
                                <ul className="mt-1 space-y-1">
                                    {transaction.splits.map((split) => (
                                        <li key={`${split.category}-${split.amount}`}>
                                            {CATEGORY_LABELS[split.category] || split.category}: {formatCurrency(split.amount)}
                                        </li>
                                    ))}
                                </ul>
                                <div className="mt-2 flex gap-2">
                                    <button type="button" className={paperBtnGhost} onClick={() => setSplitEditing(true)}>
                                        Edit split
                                    </button>
                                    <button
                                        type="button"
                                        className={paperBtnGhost}
                                        onClick={async () => {
                                            await axios.put(`/api/investec/transactions/${transaction.id}/splits`, { splits: [] })
                                            await onTransactionUpdated?.()
                                        }}
                                    >
                                        Remove split
                                    </button>
                                </div>
                            </div>
                        ) : splitEditing ? (
                            <div className="space-y-2 rounded-md border border-[var(--paper-line)] p-3">
                                <p className={paperEyebrow}>Split</p>
                                {splitRows.map((row, index) => (
                                    <div key={`split-${index}`} className="grid grid-cols-1 gap-2 sm:grid-cols-[7rem_1fr]">
                                        <input
                                            type="number"
                                            min="0"
                                            step="0.01"
                                            value={row.amount}
                                            onChange={(e) =>
                                                setSplitRows((prev) =>
                                                    prev.map((item, i) => (i === index ? { ...item, amount: e.target.value } : item)),
                                                )
                                            }
                                            placeholder="Amount"
                                            className={paperField}
                                            aria-label={`Split amount ${index + 1}`}
                                        />
                                        <select
                                            value={row.category}
                                            onChange={(e) =>
                                                setSplitRows((prev) =>
                                                    prev.map((item, i) => (i === index ? { ...item, category: e.target.value } : item)),
                                                )
                                            }
                                            className={paperField}
                                            aria-label={`Split category ${index + 1}`}
                                        >
                                            <option value="">Choose category</option>
                                            {CATEGORIES.map((cat) => (
                                                <option key={cat} value={cat}>
                                                    {CATEGORY_LABELS[cat] || cat}
                                                </option>
                                            ))}
                                        </select>
                                    </div>
                                ))}
                                {splitError ? <p role="alert" className="text-sm text-[var(--paper-brick)]">{splitError}</p> : null}
                                <div className="flex flex-wrap gap-2">
                                    <button type="button" className={paperBtnGhost} onClick={() => setSplitRows((prev) => [...prev, { ...EMPTY_SPLIT }])}>
                                        Add line
                                    </button>
                                    <button type="button" className={paperBtnGhost} onClick={saveSplits}>
                                        Save split
                                    </button>
                                    <button type="button" className={paperBtnGhost} onClick={() => setSplitEditing(false)}>
                                        Cancel
                                    </button>
                                </div>
                            </div>
                        ) : (
                            <button type="button" className={paperBtnGhost} onClick={() => setSplitEditing(true)}>
                                Split
                            </button>
                        )}
                    </div>
                ) : null}

                <Disclosure title="More options" open={moreOpen} onToggle={() => setMoreOpen((v) => !v)}>
                    {isDebit && transaction.status !== 'PENDING' ? (
                        <ReceivingAccount transaction={transaction} onChanged={onTransactionUpdated} />
                    ) : (
                        <p className="text-sm text-[var(--paper-muted)]">Receiving account applies to posted debits.</p>
                    )}
                </Disclosure>

                {hideError ? <p role="alert" className="text-sm text-[var(--paper-brick)]">{hideError}</p> : null}
                {transaction.hidden ? (
                    <p className="text-sm text-[var(--paper-muted)]">
                        This transaction is hidden from listings and budget totals.
                    </p>
                ) : null}
            </div>
        </PaperDialog>
    )
}