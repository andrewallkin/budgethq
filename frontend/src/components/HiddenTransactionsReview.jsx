import { useCallback, useEffect, useState } from 'react'
import axios from 'axios'
import { formatCurrency, formatDateSafe } from '../utils/numberFormatting'
import { PaperDialog, paperBtnGhost, paperBtnPrimary, paperEyebrow } from './appUi'

export default function HiddenTransactionsReview({ open, onClose, onChanged, onOpenTransaction }) {
    const [rows, setRows] = useState([])
    const [duplicates, setDuplicates] = useState([])
    const [loading, setLoading] = useState(false)
    const [busy, setBusy] = useState(false)
    const [error, setError] = useState('')
    const [txnById, setTxnById] = useState(() => new Map())

    const load = useCallback(async () => {
        setLoading(true)
        setError('')
        try {
            const [hiddenRes, unreviewedRes, visibleRes] = await Promise.all([
                axios.get('/api/investec/transactions', {
                    params: { hidden_only: true, limit: 200 },
                }),
                axios.get('/api/investec/transactions', {
                    params: { hidden_only: true, hidden_unreviewed_only: true, limit: 200 },
                }),
                axios.get('/api/investec/transactions', { params: { limit: 200 } }),
            ])
            const hiddenRows = hiddenRes.data?.transactions || []
            const unreviewedIds = new Set((unreviewedRes.data?.transactions || []).map((txn) => txn.id))
            const visible = visibleRes.data?.transactions || []
            setRows(
                hiddenRows.map((txn) => ({
                    ...txn,
                    needsReview: unreviewedIds.has(txn.id),
                })),
            )
            const hiddenIds = new Set(hiddenRows.map((txn) => txn.id))
            const byId = new Map()
            ;[...visible, ...hiddenRows].forEach((txn) => byId.set(txn.id, txn))
            setTxnById(byId)
            setDuplicates(
                visible.filter((txn) => {
                    const linked = txn.duplicate_of_id ?? txn.possible_duplicate_of_id
                    return linked != null && hiddenIds.has(linked)
                }),
            )
        } catch {
            setError('Could not load hidden transactions.')
            setRows([])
            setDuplicates([])
        } finally {
            setLoading(false)
        }
    }, [])

    useEffect(() => {
        if (open) load()
    }, [open, load])

    const duplicateLabel = (id) => {
        const original = txnById.get(id)
        if (!original) return `transaction #${id}`
        return `${original.description} · ${formatDateSafe(original.transaction_date, {
            day: 'numeric',
            month: 'short',
            year: 'numeric',
        })}`
    }

    const review = async (payload) => {
        setBusy(true)
        setError('')
        try {
            await axios.post('/api/investec/transactions/hidden/review', payload)
            await onChanged?.()
            await load()
        } catch (err) {
            setError(err.response?.data?.detail || 'Could not update hidden transactions.')
        } finally {
            setBusy(false)
        }
    }

    const unreviewedCount = rows.filter((txn) => txn.needsReview).length
    const onlyDuplicates = unreviewedCount === 0 && duplicates.length > 0

    return (
        <PaperDialog
            open={open}
            onClose={onClose}
            title={onlyDuplicates && rows.length === 0 ? 'Possible duplicates' : 'Review hidden'}
            description={
                onlyDuplicates && rows.length === 0
                    ? 'These visible rows may match a hidden transaction. Resolving a warning does not change budget figures.'
                    : 'Triage hidden copies and duplicate warnings. This does not change budget figures.'
            }
            maxWidth="max-w-xl"
            footer={
                <>
                    <button type="button" className={paperBtnGhost} onClick={onClose}>
                        Close
                    </button>
                    {unreviewedCount > 0 ? (
                        <button
                            type="button"
                            disabled={busy}
                            className={paperBtnPrimary}
                            onClick={() => review({ action: 'keep_hidden', transaction_ids: null })}
                        >
                            Keep all hidden
                        </button>
                    ) : null}
                </>
            }
        >
            {loading ? <p className="text-sm text-[var(--paper-muted)]">Loading…</p> : null}
            {error ? (
                <p role="alert" className="text-sm text-[var(--paper-brick)]">
                    {error}
                </p>
            ) : null}

            {duplicates.length > 0 ? (
                <section className="mb-6">
                    <p className={paperEyebrow}>Possible duplicates on visible rows</p>
                    <ul className="mt-2 space-y-2">
                        {duplicates.map((txn) => {
                            const linkedId = txn.duplicate_of_id ?? txn.possible_duplicate_of_id
                            return (
                            <li
                                key={txn.id}
                                className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-[var(--paper-line)] p-3"
                            >
                                <div className="min-w-0">
                                    <p className="text-sm text-[var(--paper-ink)]">{txn.description}</p>
                                    <p className="text-xs text-[var(--paper-muted)]">
                                        {formatDateSafe(txn.transaction_date, {
                                            day: 'numeric',
                                            month: 'short',
                                            year: 'numeric',
                                        })}
                                        {' · '}
                                        {formatCurrency(Math.abs(txn.amount))}
                                    </p>
                                    <p className="mt-1 text-xs text-[var(--paper-muted)]">
                                        May match hidden: {duplicateLabel(linkedId)}
                                    </p>
                                </div>
                                <div className="flex flex-wrap gap-2">
                                    <button
                                        type="button"
                                        className={paperBtnGhost}
                                        onClick={() =>
                                            onOpenTransaction?.(txn.duplicate_of_id ?? txn.possible_duplicate_of_id)
                                        }
                                    >
                                        View other
                                    </button>
                                    <button
                                        type="button"
                                        className={paperBtnGhost}
                                        disabled={busy}
                                        onClick={() =>
                                            axios
                                                .patch(`/api/investec/transactions/${txn.id}`, { hidden: true })
                                                .then(() => onChanged?.())
                                                .then(load)
                                        }
                                    >
                                        Hide this copy
                                    </button>
                                    <button
                                        type="button"
                                        className={paperBtnGhost}
                                        disabled={busy}
                                        onClick={() =>
                                            axios
                                                .delete(`/api/investec/transactions/${txn.id}/duplicate-warning`)
                                                .then(() => onChanged?.())
                                                .then(load)
                                        }
                                    >
                                        Not a duplicate
                                    </button>
                                </div>
                            </li>
                            )
                        })}
                    </ul>
                </section>
            ) : null}

            <section>
                <p className={paperEyebrow}>Hidden rows</p>
                <p className="mt-1 text-xs text-[var(--paper-muted)]">
                    Keep hidden leaves the row hidden and out of budget totals; you can still find it here later.
                </p>
                {rows.length === 0 && !loading ? (
                    <p className="mt-2 text-sm text-[var(--paper-muted)]">No hidden transactions.</p>
                ) : (
                    <ul className="mt-2 space-y-2">
                        {rows.map((txn) => (
                            <li
                                key={txn.id}
                                className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-[var(--paper-line)] p-3"
                            >
                                <div className="min-w-0">
                                    <p className="text-sm text-[var(--paper-ink)]">{txn.description}</p>
                                    <p className="text-xs text-[var(--paper-muted)]">
                                        {formatDateSafe(txn.transaction_date, {
                                            day: 'numeric',
                                            month: 'short',
                                            year: 'numeric',
                                        })}
                                        {' · '}
                                        {formatCurrency(Math.abs(txn.amount))}
                                        {txn.possible_duplicate_of_id ? (
                                            <>
                                                {' · '}
                                                <button
                                                    type="button"
                                                    className="underline"
                                                    onClick={() => onOpenTransaction?.(txn.possible_duplicate_of_id)}
                                                >
                                                    Duplicate of {duplicateLabel(txn.possible_duplicate_of_id)}
                                                </button>
                                            </>
                                        ) : null}
                                    </p>
                                </div>
                                <div className="flex flex-wrap gap-2">
                                    {txn.needsReview ? (
                                        <button
                                            type="button"
                                            className={paperBtnGhost}
                                            disabled={busy}
                                            onClick={() =>
                                                review({ action: 'keep_hidden', transaction_ids: [txn.id] })
                                            }
                                        >
                                            Keep hidden
                                        </button>
                                    ) : null}
                                    <button
                                        type="button"
                                        className={paperBtnGhost}
                                        disabled={busy}
                                        onClick={() => review({ action: 'restore', transaction_ids: [txn.id] })}
                                    >
                                        Restore
                                    </button>
                                </div>
                            </li>
                        ))}
                    </ul>
                )}
            </section>
        </PaperDialog>
    )
}