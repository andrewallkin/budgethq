import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import axios from 'axios'
import { Trash2, Eye, EyeOff } from 'lucide-react'
import BlurredValue from './BlurredValue'
import { formatCurrency, formatDateSafe } from '../utils/numberFormatting'
import CoverEditor from './CoverEditor'
import ReceivingAccount from './ReceivingAccount'
import WaitingForCover from './WaitingForCover'
import { CATEGORIES, CATEGORY_LABELS } from '../utils/transactionCategories'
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
        <div className="flex items-start justify-between gap-4 py-2.5">
            <span className="text-sm text-[var(--paper-muted)]">{label}</span>
            <span className="max-w-[60%] text-right text-sm text-[var(--paper-ink)]">{children}</span>
        </div>
    )
}

function QuietAction({ children, onClick, active, buttonRef }) {
    return (
        <button
            ref={buttonRef}
            type="button"
            onClick={onClick}
            aria-pressed={active}
            className={`min-h-11 cursor-pointer rounded-md px-2 text-sm text-[var(--paper-muted)] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--paper-accent)]/30 ${
                active
                    ? 'bg-[var(--paper-canvas)] font-medium text-[var(--paper-ink)]'
                    : 'hover:bg-[var(--paper-canvas)]/60 hover:text-[var(--paper-ink)]'
            }`}
        >
            {children}
        </button>
    )
}

function StatusLine({ label, value, onEdit }) {
    return (
        <div className="flex items-start justify-between gap-3 py-1.5 text-sm">
            <div className="min-w-0">
                <span className="text-[var(--paper-muted)]">{label}: </span>
                <span className="text-[var(--paper-ink)]">{value}</span>
            </div>
            {onEdit ? (
                <button
                    type="button"
                    onClick={onEdit}
                    className="shrink-0 text-sm text-[var(--paper-muted)] underline underline-offset-2 hover:text-[var(--paper-ink)]"
                >
                    Edit
                </button>
            ) : null}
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
    const [activeEditor, setActiveEditor] = useState(null)
    const [showLinkPicker, setShowLinkPicker] = useState(false)
    const [hiding, setHiding] = useState(false)
    const [hideError, setHideError] = useState('')
    const [periodOverride, setPeriodOverride] = useState('')
    const [splitRows, setSplitRows] = useState([])
    const [splitError, setSplitError] = useState('')
    const [note, setNote] = useState('')
    const [savedNote, setSavedNote] = useState('')
    const [noteSaving, setNoteSaving] = useState(false)
    const [noteMessage, setNoteMessage] = useState('')
    const [noteError, setNoteError] = useState('')
    const [createRule, setCreateRule] = useState(false)
    const [periodError, setPeriodError] = useState('')
    const [periodSaving, setPeriodSaving] = useState(false)
    const editorPanelRef = useRef(null)
    const actionRefs = useRef({})

    const closeEditor = (key) => {
        setActiveEditor(null)
        requestAnimationFrame(() => actionRefs.current[key]?.focus({ preventScroll: true }))
    }

    useLayoutEffect(() => {
        if (!activeEditor || !editorPanelRef.current) return
        const panel = editorPanelRef.current
        if (typeof panel.scrollIntoView === 'function') {
            const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
            panel.scrollIntoView({ block: 'nearest', behavior: reduceMotion ? 'auto' : 'smooth' })
        }
        const focusable =
            panel.querySelector('input, select, textarea') ||
            panel.querySelector('button, [href], [tabindex]:not([tabindex="-1"])')
        if (focusable && typeof focusable.focus === 'function') {
            focusable.focus({ preventScroll: true })
        }
    }, [activeEditor])

    useEffect(() => {
        setActiveEditor(null)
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
                : [{ ...EMPTY_SPLIT }],
        )
        setSplitError('')
        setCreateRule(false)
        setNoteMessage('')
        setNoteError('')
        setShowLinkPicker(false)
    }, [
        transaction?.id,
        transaction?.budget_period_override,
        transaction?.note,
        transaction?.splits,
        transaction?.waiting_for_cover,
        transaction?.receiving_account_id,
        transaction?.receiving_account_source,
    ])

    if (!transaction) return null

    const noteDirty = note !== savedNote
    const requestClose = () => {
        if (noteDirty) {
            const ok = window.confirm('You have an unsaved note. Close without saving?')
            if (!ok) return
        }
        onClose()
    }

    const openEditor = (key) => {
        setActiveEditor((current) => {
            if (current === key) {
                actionRefs.current[key]?.focus({ preventScroll: true })
                return null
            }
            return key
        })
        if (key === 'split') {
            const existing = transaction.splits || []
            if (existing.length === 0) {
                setSplitRows([{ ...EMPTY_SPLIT }])
            }
        }
    }

    const isCredit = transaction.transaction_type === 'CREDIT'
    const isDebit = transaction.transaction_type === 'DEBIT'
    const confidence = transaction.ai_category_confidence
    const isCovered = Boolean(transaction.linked_credits?.length || transaction.linked_debits?.length)
    const isDaily = primaryAccountId == null || transaction.account_id === primaryAccountId
    const showCover = isDaily || isCovered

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
            return `${name} (automatic)`
        }
        if (transaction.receiving_account_source === 'user' && receivingAccount) {
            return receivingAccount.reference_name || receivingAccount.account_name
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
            closeEditor('period')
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
            closeEditor('split')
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
        closeEditor('split')
        await onTransactionUpdated?.()
    }

    const displayAmount =
        isDebit && isCovered ? Number(transaction.uncovered_amount) : Math.abs(transaction.amount)
    const signedAmount = isCredit ? Math.abs(Number(displayAmount) || 0) : -Math.abs(Number(displayAmount) || 0)
    const categoryLabel = transaction.category
        ? CATEGORY_LABELS[transaction.category] || transaction.category
        : 'Uncategorized'
    const hasSplits = (transaction.splits || []).length > 0
    const splitSummary =
        hasSplits &&
        transaction.splits
            .map((split) => `${CATEGORY_LABELS[split.category] || split.category} ${formatCurrency(split.amount)}`)
            .join(', ')
    const coverSummary = isCovered
        ? (isDebit ? transaction.linked_credits : transaction.linked_debits)
            ?.map((c) => `${c.description} ${formatCurrency(c.link_amount)}`)
            .join(', ')
        : null
    const showNoteCounter = note.length >= 220
    const editorOpen = Boolean(activeEditor)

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
            <div className="space-y-4">
                <div>
                    <p className={paperEyebrow}>{isDebit && isCovered ? 'Left after covers' : 'Amount'}</p>
                    <BlurredValue>
                        <p className={`mt-0.5 text-2xl ${paperMoney} ${paperMoneyTone(signedAmount)}`}>
                            {isCredit ? '+' : '-'}
                            {formatCurrency(displayAmount)}
                        </p>
                    </BlurredValue>
                </div>

                {!editorOpen ? (
                    <>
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
                        </div>

                        {transaction.possible_duplicate_of_id ? (
                            <div className="flex flex-wrap items-center gap-2 text-sm">
                                <span className="text-[var(--paper-brick)]">Possible duplicate</span>
                                <button
                                    type="button"
                                    className={paperBtnGhost}
                                    onClick={() => onOpenTransaction?.(transaction.possible_duplicate_of_id)}
                                >
                                    View other
                                </button>
                                <button type="button" className={paperBtnGhost} onClick={handleNotDuplicate}>
                                    Not a duplicate
                                </button>
                            </div>
                        ) : null}

                        {transaction.hidden ? (
                            <p className="text-sm text-[var(--paper-muted)]">Hidden from listings and budget totals.</p>
                        ) : null}

                        <section className="space-y-2">
                            <label className="sr-only" htmlFor="txn-note">
                                Note
                            </label>
                            <input
                                id="txn-note"
                                type="text"
                                maxLength={255}
                                value={note}
                                onChange={(e) => setNote(e.target.value)}
                                placeholder="Note"
                                className={paperField}
                                aria-describedby={showNoteCounter ? 'txn-note-hint' : undefined}
                            />
                            {showNoteCounter ? (
                                <p id="txn-note-hint" className="text-xs text-[var(--paper-muted)]">
                                    {note.length}/255
                                </p>
                            ) : null}
                            {noteError ? <p role="alert" className="text-sm text-[var(--paper-brick)]">{noteError}</p> : null}
                            {noteMessage ? <p className="text-sm text-[var(--paper-olive)]">{noteMessage}</p> : null}
                            {noteDirty ? (
                                <button type="button" disabled={noteSaving} className={paperBtnGhost} onClick={saveNote}>
                                    {noteSaving ? 'Saving…' : 'Save note'}
                                </button>
                            ) : null}
                        </section>

                        {hasSplits ? (
                            <StatusLine label="Split" value={splitSummary} onEdit={() => openEditor('split')} />
                        ) : null}
                        {coverSummary ? (
                            <StatusLine
                                label={isDebit ? 'Paid for by' : 'Pays for'}
                                value={coverSummary}
                                onEdit={() => openEditor('cover')}
                            />
                        ) : null}
                        {transaction.waiting_for_cover ? (
                            <StatusLine
                                label="Waiting"
                                value={transaction.waiting_for_cover_note || 'On'}
                                onEdit={() => openEditor('waiting')}
                            />
                        ) : null}
                        {transaction.budget_period_override ? (
                            <StatusLine
                                label="Budget period"
                                value={transaction.budget_period_override}
                                onEdit={() => openEditor('period')}
                            />
                        ) : null}
                        {receivingLabel ? (
                            <StatusLine label="Moved to" value={receivingLabel} onEdit={() => openEditor('more')} />
                        ) : null}

                        <div className="flex flex-wrap gap-x-1 gap-y-0 border-t border-[var(--paper-line)] pt-2">
                            {isDebit ? (
                                <QuietAction
                                    buttonRef={(node) => {
                                        actionRefs.current.split = node
                                    }}
                                    active={activeEditor === 'split'}
                                    onClick={() => openEditor('split')}
                                >
                                    Split
                                </QuietAction>
                            ) : null}
                            {showCover ? (
                                <QuietAction
                                    buttonRef={(node) => {
                                        actionRefs.current.cover = node
                                    }}
                                    active={activeEditor === 'cover'}
                                    onClick={() => openEditor('cover')}
                                >
                                    {coverSummary ? 'Edit cover' : 'Add cover'}
                                </QuietAction>
                            ) : null}
                            {isDebit && isDaily && (transaction.waiting_for_cover || Number(transaction.uncovered_amount) > 0) ? (
                                <QuietAction
                                    buttonRef={(node) => {
                                        actionRefs.current.waiting = node
                                    }}
                                    active={activeEditor === 'waiting'}
                                    onClick={() => openEditor('waiting')}
                                >
                                    Waiting to be covered
                                </QuietAction>
                            ) : null}
                            <QuietAction
                                buttonRef={(node) => {
                                    actionRefs.current.period = node
                                }}
                                active={activeEditor === 'period'}
                                onClick={() => openEditor('period')}
                            >
                                Budget period
                            </QuietAction>
                            <QuietAction
                                buttonRef={(node) => {
                                    actionRefs.current.more = node
                                }}
                                active={activeEditor === 'more'}
                                onClick={() => openEditor('more')}
                            >
                                More
                            </QuietAction>
                        </div>
                    </>
                ) : null}

                {activeEditor ? (
                    <div ref={editorPanelRef} className="mt-1">
                        {activeEditor === 'cover' ? (
                    <div className="space-y-2 rounded-md border border-[var(--paper-line)] p-3">
                        <div className="flex items-center justify-between gap-2">
                            <p className={paperEyebrow}>{isDebit ? 'Cover' : 'What this pays for'}</p>
                            <button type="button" className={paperBtnGhost} onClick={() => closeEditor('cover')}>
                                Cancel
                            </button>
                        </div>
                        <CoverEditor
                            key={transaction.id}
                            transaction={transaction}
                            primaryAccountId={primaryAccountId}
                            onChanged={onTransactionUpdated}
                            onPickerToggle={setShowLinkPicker}
                        />
                    </div>
                        ) : null}

                        {activeEditor === 'waiting' ? (
                    <div className="space-y-2 rounded-md border border-[var(--paper-line)] p-3">
                        <div className="flex items-center justify-between gap-2">
                            <p className={paperEyebrow}>Waiting to be covered</p>
                            <button type="button" className={paperBtnGhost} onClick={() => closeEditor('waiting')}>
                                Cancel
                            </button>
                        </div>
                        <WaitingForCover
                            waiting={transaction.waiting_for_cover}
                            note={transaction.waiting_for_cover_note}
                            onSave={async (values) => {
                                await axios.patch(`/api/investec/transactions/${transaction.id}`, values)
                                await onTransactionUpdated?.()
                                if (values.waiting_for_cover === false) closeEditor('waiting')
                            }}
                        />
                    </div>
                        ) : null}

                        {activeEditor === 'period' ? (
                    <div className="space-y-2 rounded-md border border-[var(--paper-line)] p-3">
                        <div className="flex items-center justify-between gap-2">
                            <p className={paperEyebrow}>Budget period</p>
                            <button type="button" className={paperBtnGhost} onClick={() => closeEditor('period')}>
                                Cancel
                            </button>
                        </div>
                        <form className="space-y-2" onSubmit={savePeriod}>
                            <input
                                type="month"
                                value={periodOverride}
                                onChange={(e) => setPeriodOverride(e.target.value)}
                                className={paperField}
                                aria-label="Budget period override"
                            />
                            {transaction.user_corrected && transaction.category ? (
                                <label className="flex min-h-10 cursor-pointer items-center gap-2 text-sm">
                                    <input type="checkbox" checked={createRule} onChange={(e) => setCreateRule(e.target.checked)} />
                                    Create rule from this
                                </label>
                            ) : null}
                            {periodError ? <p role="alert" className="text-sm text-[var(--paper-brick)]">{periodError}</p> : null}
                            <button type="submit" disabled={periodSaving} className={paperBtnGhost}>
                                {periodSaving ? 'Saving…' : 'Save period'}
                            </button>
                        </form>
                    </div>
                        ) : null}

                        {activeEditor === 'split' ? (
                    <div className="space-y-2 rounded-md border border-[var(--paper-line)] p-3">
                        <div className="flex items-center justify-between gap-2">
                            <p className={paperEyebrow}>Split</p>
                            <button type="button" className={paperBtnGhost} onClick={() => closeEditor('split')}>
                                Cancel
                            </button>
                        </div>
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
                        </div>
                    </div>
                        ) : null}

                        {activeEditor === 'more' ? (
                    <div className="space-y-2 rounded-md border border-[var(--paper-line)] p-3">
                        <div className="flex items-center justify-between gap-2">
                            <p className={paperEyebrow}>More options</p>
                            <button type="button" className={paperBtnGhost} onClick={() => closeEditor('more')}>
                                Cancel
                            </button>
                        </div>
                        {isDebit && transaction.status !== 'PENDING' ? (
                            <ReceivingAccount transaction={transaction} onChanged={onTransactionUpdated} />
                        ) : (
                            <p className="text-sm text-[var(--paper-muted)]">Receiving account applies to posted debits.</p>
                        )}
                    </div>
                        ) : null}
                    </div>
                ) : null}

                {hideError ? <p role="alert" className="text-sm text-[var(--paper-brick)]">{hideError}</p> : null}
            </div>
        </PaperDialog>
    )
}