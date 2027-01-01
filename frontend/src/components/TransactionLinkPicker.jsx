import { useState, useEffect } from 'react'
import axios from 'axios'
import { Search } from 'lucide-react'
import BlurredValue from './BlurredValue'
import { formatCurrency, formatDateSafe } from '../utils/numberFormatting'
import { CATEGORY_LABELS } from '../utils/transactionCategories'
import { transactionListFromResponse } from '../utils/transactionListResponse'
import { PaperDialog, paperBtnGhost, paperBtnPrimary, paperEyebrow, paperField, paperMoney, paperMoneyTone } from './appUi'

const WINDOW_DAYS = 90
const openAmount = (txn) => Number(txn?.uncovered_amount ?? Math.abs(txn?.amount || 0))
const cents = (value) => Math.round(value * 100) / 100

function isoDaysFrom(dateValue, days) {
    const date = new Date(dateValue)
    date.setDate(date.getDate() + days)
    return date.toISOString().slice(0, 10)
}

/** Pick the other side of a cover by hand, then set the amount. Nothing is suggested or ranked. */
export default function TransactionLinkPicker({
    isOpen,
    onClose,
    sourceTransaction,
    cover = null,
    onSaved,
    primaryAccountId = null,
}) {
    const [rows, setRows] = useState([])
    const [loading, setLoading] = useState(false)
    const [saving, setSaving] = useState(false)
    const [error, setError] = useState('')
    const [search, setSearch] = useState('')
    const [chosen, setChosen] = useState(null)
    const [amount, setAmount] = useState('')

    const isDebit = sourceTransaction?.transaction_type === 'DEBIT'
    // Moving a cover frees its own amount first.
    const sourceLeft = cents(openAmount(sourceTransaction) + (cover ? cover.link_amount : 0))
    const most = chosen ? Math.min(sourceLeft, openAmount(chosen)) : 0

    useEffect(() => {
        if (!isOpen) return
        setSearch('')
        setError('')
        setChosen(null)
    }, [isOpen, sourceTransaction?.id])

    useEffect(() => {
        if (!isOpen || !sourceTransaction) return undefined
        let current = true
        setLoading(true)
        const timer = setTimeout(async () => {
            const params = { limit: 200, transaction_type: isDebit ? 'CREDIT' : 'DEBIT' }
            if (primaryAccountId) params.account_id = primaryAccountId
            if (search.trim()) {
                params.search = search.trim()
            } else {
                params.from_date = isoDaysFrom(sourceTransaction.transaction_date, -WINDOW_DAYS)
                params.to_date = isoDaysFrom(sourceTransaction.transaction_date, WINDOW_DAYS)
            }
            try {
                const response = await axios.get('/api/investec/transactions', { params })
                if (!current) return
                const alreadyCovered = new Set(
                    [...(sourceTransaction.linked_credits || []), ...(sourceTransaction.linked_debits || [])].map((link) => link.transaction_id),
                )
                setRows(
                    transactionListFromResponse(response.data).filter(
                        (txn) => openAmount(txn) > 0 && txn.category !== 'salary' && !alreadyCovered.has(txn.id),
                    ),
                )
                setError('')
            } catch (err) {
                if (current) setError(err.response?.data?.detail || 'Could not load transactions. Try again.')
            } finally {
                if (current) setLoading(false)
            }
        }, search ? 300 : 0)
        return () => {
            current = false
            clearTimeout(timer)
        }
    }, [isOpen, sourceTransaction?.id, search, primaryAccountId])

    const choose = (txn) => {
        const fits = Math.min(sourceLeft, openAmount(txn))
        setError('')
        setChosen(txn)
        setAmount(String(cents(cover ? Math.min(cover.link_amount, fits) : fits)))
    }

    const handleSave = async (event) => {
        event.preventDefault()
        setSaving(true)
        setError('')
        const body = { amount: Number(amount), [isDebit ? 'credit_transaction_id' : 'debit_transaction_id']: chosen.id }
        try {
            if (cover) {
                await axios.patch(`/api/investec/transaction-links/${cover.link_id}`, body)
            } else {
                await axios.post(`/api/investec/transactions/${sourceTransaction.id}/links`, body)
            }
            await onSaved?.()
        } catch (err) {
            const detail = err.response?.data?.detail
            setError((typeof detail === 'object' ? detail?.detail : detail) || 'Could not save the cover. Try again.')
        } finally {
            setSaving(false)
        }
    }

    return (
        <PaperDialog
            open={isOpen && Boolean(sourceTransaction)}
            onClose={onClose}
            title={isDebit ? 'What pays for this?' : 'What does this pay for?'}
            description={
                isDebit
                    ? 'Choose any money that came into your daily account, except salary.'
                    : 'Choose any payment from your daily account. You can cover several with the same money.'
            }
            maxWidth="max-w-lg"
            zClass="z-[60]"
            disableClose={saving}
        >
            {chosen ? (
                <form onSubmit={handleSave} className="space-y-4">
                    <div>
                        <p className="break-words text-sm text-[var(--paper-ink)]">{chosen.description}</p>
                        <p className={`${paperEyebrow} mt-1`}>{formatDateSafe(chosen.transaction_date, { day: 'numeric', month: 'short', year: 'numeric' })}</p>
                    </div>
                    <div>
                        <label className={`${paperEyebrow} mb-1.5 block`} htmlFor="new-cover-amount">Amount covered</label>
                        <input
                            id="new-cover-amount"
                            type="number"
                            inputMode="decimal"
                            min="0.01"
                            step="0.01"
                            required
                            value={amount}
                            onChange={(event) => setAmount(event.target.value)}
                            aria-describedby={error ? 'new-cover-hint new-cover-error' : 'new-cover-hint'}
                            className={paperField}
                        />
                        <p id="new-cover-hint" className="mt-1 text-xs text-[var(--paper-muted)]">
                            Up to <BlurredValue>{formatCurrency(most)}</BlurredValue>
                        </p>
                        {error ? <p id="new-cover-error" role="alert" className="mt-1 text-sm text-[var(--paper-brick)]">{error}</p> : null}
                    </div>
                    <div className="flex flex-wrap gap-2">
                        <button type="submit" disabled={saving} className={paperBtnPrimary}>{saving ? 'Saving…' : 'Save cover'}</button>
                        <button type="button" disabled={saving} onClick={() => setChosen(null)} className={paperBtnGhost}>Choose another</button>
                    </div>
                </form>
            ) : (
                <>
                    <div className="relative mb-4">
                        <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[var(--paper-muted)]" aria-hidden="true" />
                        <input
                            type="search"
                            aria-label="Search transactions"
                            value={search}
                            onChange={(event) => setSearch(event.target.value)}
                            placeholder="Search all dates…"
                            className={`${paperField} pl-9`}
                        />
                    </div>
                    {error ? <p role="alert" className="mb-4 text-sm text-[var(--paper-brick)]">{error}</p> : null}
                    <div className="max-h-[48vh] space-y-2 overflow-y-auto">
                        {loading ? (
                            <p role="status" className="py-10 text-center text-sm text-[var(--paper-muted)]">Loading…</p>
                        ) : rows.length === 0 ? (
                            <p className="py-10 text-center text-sm text-[var(--paper-muted)]">
                                {search.trim() ? 'Nothing matches that search.' : `Nothing within ${WINDOW_DAYS} days of this transaction. Search to look further back or ahead.`}
                            </p>
                        ) : (
                            rows.map((txn) => {
                                const signed = txn.transaction_type === 'CREDIT' ? Math.abs(txn.amount) : -Math.abs(txn.amount)
                                return (
                                    <button
                                        key={txn.id}
                                        type="button"
                                        onClick={() => choose(txn)}
                                        className="w-full cursor-pointer rounded-md border border-[var(--paper-line)] p-3 text-left transition-colors hover:bg-[var(--paper-canvas)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--paper-accent)]/20"
                                    >
                                        <span className="flex items-start justify-between gap-3">
                                            <span className="min-w-0">
                                                <span className="block break-words text-sm text-[var(--paper-ink)]">{txn.description}</span>
                                                <span className={`${paperEyebrow} mt-1 block`}>
                                                    {formatDateSafe(txn.transaction_date, { day: 'numeric', month: 'short', year: 'numeric' })}
                                                    {txn.category ? ` · ${CATEGORY_LABELS[txn.category] || txn.category}` : ''}
                                                </span>
                                                {openAmount(txn) < Math.abs(txn.amount) ? (
                                                    <span className="mt-1 block text-xs text-[var(--paper-muted)]">
                                                        <BlurredValue>{formatCurrency(openAmount(txn))}</BlurredValue> left
                                                    </span>
                                                ) : null}
                                            </span>
                                            <span className={`shrink-0 text-sm ${paperMoney} ${paperMoneyTone(signed)}`}>
                                                {signed > 0 ? '+' : '-'}
                                                <BlurredValue>{formatCurrency(Math.abs(txn.amount))}</BlurredValue>
                                            </span>
                                        </span>
                                    </button>
                                )
                            })
                        )}
                    </div>
                </>
            )}
        </PaperDialog>
    )
}
