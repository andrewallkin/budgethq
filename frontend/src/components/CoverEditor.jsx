import { useState } from 'react'
import axios from 'axios'
import { Link2 } from 'lucide-react'
import BlurredValue from './BlurredValue'
import TransactionLinkPicker from './TransactionLinkPicker'
import { formatCurrency } from '../utils/numberFormatting'
import { PaperDialog, paperBtnDanger, paperBtnGhost, paperBtnPrimary, paperEyebrow, paperField } from './appUi'

/** Lists what pays for a purchase, or what some money in pays for, and edits each cover. */
export default function CoverEditor({ transaction, primaryAccountId = null, onChanged, onPickerToggle }) {
    const isDebit = transaction.transaction_type === 'DEBIT'
    const covers = (isDebit ? transaction.linked_credits : transaction.linked_debits) || []
    const left = Number(transaction.uncovered_amount ?? Math.abs(transaction.amount))
    const isSalary = !isDebit && transaction.category === 'salary'
    const isPending = transaction.status === 'PENDING'

    const [editing, setEditing] = useState(null)
    const [amount, setAmount] = useState('')
    const [removing, setRemoving] = useState(null)
    // null when closed; otherwise the cover being moved, or {} for a new one.
    const [picking, setPicking] = useState(null)
    const [saving, setSaving] = useState(false)
    const [error, setError] = useState('')
    const [message, setMessage] = useState('')

    const openPicker = (cover) => {
        setError('')
        setPicking(cover)
        onPickerToggle?.(true)
    }
    const closePicker = () => {
        setPicking(null)
        onPickerToggle?.(false)
    }

    const save = async (request, done) => {
        setSaving(true)
        setError('')
        setMessage('')
        try {
            await request()
            setEditing(null)
            setRemoving(null)
            setMessage(done)
            await onChanged?.()
        } catch (err) {
            setRemoving(null)
            setError(err.response?.data?.detail || 'Could not save the cover. Try again.')
        } finally {
            setSaving(false)
        }
    }

    return (
        <section aria-label="Covers">
            <div className="mb-2 flex items-baseline justify-between gap-3">
                <h3 className={paperEyebrow}>{isDebit ? 'Paid for by' : 'Pays for'}</h3>
                {covers.length > 0 ? (
                    <p className="text-xs text-[var(--paper-muted)]">
                        <BlurredValue>{formatCurrency(left)}</BlurredValue> {isDebit ? 'not covered' : 'not used'}
                    </p>
                ) : null}
            </div>

            <ul className="space-y-2">
                {covers.map((cover) => {
                    const inputId = `cover-amount-${cover.link_id}`
                    return (
                        <li key={cover.link_id} className="rounded-md border border-[var(--paper-line)] px-3 py-2.5">
                            <div className="flex items-start justify-between gap-3">
                                <p className="min-w-0 break-words text-sm text-[var(--paper-ink)]">{cover.description}</p>
                                <p className="shrink-0 text-sm tabular-nums text-[var(--paper-ink)]">
                                    <BlurredValue>{formatCurrency(cover.link_amount)}</BlurredValue>
                                </p>
                            </div>
                            {editing === cover.link_id ? (
                                <form
                                    className="mt-3 space-y-2"
                                    onSubmit={(event) => {
                                        event.preventDefault()
                                        save(
                                            () => axios.patch(`/api/investec/transaction-links/${cover.link_id}`, { amount: Number(amount) }),
                                            'Cover updated.',
                                        )
                                    }}
                                >
                                    <label className={`${paperEyebrow} block`} htmlFor={inputId}>Amount covered</label>
                                    <input
                                        id={inputId}
                                        type="number"
                                        inputMode="decimal"
                                        min="0.01"
                                        step="0.01"
                                        required
                                        value={amount}
                                        onChange={(event) => setAmount(event.target.value)}
                                        aria-describedby={error ? 'cover-error' : undefined}
                                        className={paperField}
                                    />
                                    <div className="flex flex-wrap gap-2">
                                        <button type="submit" disabled={saving} className={paperBtnPrimary}>
                                            {saving ? 'Saving…' : 'Save amount'}
                                        </button>
                                        <button type="button" disabled={saving} onClick={() => setEditing(null)} className={paperBtnGhost}>
                                            Cancel
                                        </button>
                                    </div>
                                </form>
                            ) : (
                                <div className="mt-2 flex flex-wrap gap-2">
                                    <button
                                        type="button"
                                        className={paperBtnGhost}
                                        aria-label={`Edit amount for ${cover.description}`}
                                        onClick={() => {
                                            setError('')
                                            setAmount(String(cover.link_amount))
                                            setEditing(cover.link_id)
                                        }}
                                    >
                                        Edit amount
                                    </button>
                                    <button
                                        type="button"
                                        className={paperBtnGhost}
                                        aria-label={`Change transaction for ${cover.description}`}
                                        onClick={() => openPicker(cover)}
                                    >
                                        Change transaction
                                    </button>
                                    <button
                                        type="button"
                                        className={paperBtnGhost}
                                        aria-label={`Remove cover for ${cover.description}`}
                                        onClick={() => setRemoving(cover)}
                                    >
                                        Remove
                                    </button>
                                </div>
                            )}
                        </li>
                    )
                })}
            </ul>

            {error ? <p id="cover-error" role="alert" className="mt-2 text-sm text-[var(--paper-brick)]">{error}</p> : null}
            <p role="status" aria-atomic="true" className="text-sm text-[var(--paper-muted)]">{message}</p>

            {isSalary ? (
                <p className="text-sm text-[var(--paper-muted)]">Salary can&apos;t cover a purchase.</p>
            ) : isPending ? (
                <p className="text-sm text-[var(--paper-muted)]">You can add a cover once this has posted.</p>
            ) : left > 0 ? (
                <button type="button" onClick={() => openPicker({})} className={`${paperBtnGhost} mt-2 w-full`}>
                    <Link2 className="h-4 w-4" aria-hidden="true" />
                    {isDebit ? 'Add money in that pays for this' : 'Choose what this pays for'}
                </button>
            ) : null}

            <TransactionLinkPicker
                isOpen={Boolean(picking)}
                cover={picking?.link_id ? picking : null}
                onClose={closePicker}
                sourceTransaction={transaction}
                primaryAccountId={primaryAccountId}
                onSaved={async () => {
                    closePicker()
                    setMessage('Cover saved.')
                    await onChanged?.()
                }}
            />

            <PaperDialog
                open={Boolean(removing)}
                onClose={() => setRemoving(null)}
                zClass="z-[60]"
                title="Remove this cover?"
                description="Both transactions stay. The purchase counts as spending again for the amount that was covered."
                disableClose={saving}
                footer={
                    <>
                        <button type="button" disabled={saving} onClick={() => setRemoving(null)} className={paperBtnGhost}>
                            Keep it
                        </button>
                        <button
                            type="button"
                            disabled={saving}
                            onClick={() => save(() => axios.delete(`/api/investec/transaction-links/${removing.link_id}`), 'Cover removed.')}
                            className={paperBtnDanger}
                        >
                            {saving ? 'Removing…' : 'Remove cover'}
                        </button>
                    </>
                }
            />
        </section>
    )
}
