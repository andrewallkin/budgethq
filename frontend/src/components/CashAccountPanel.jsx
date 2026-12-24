import { useState } from 'react'
import axios from 'axios'
import { AlertCircle } from 'lucide-react'
import BlurredValue from './BlurredValue'
import { formatCurrency } from '../utils/numberFormatting'
import {
    PaperCard,
    paperBtnGhost,
    paperBtnPrimary,
    paperEyebrow,
    paperField,
    paperMoney,
} from './appUi'

const ACTIONS = [
    { id: 'fund', label: 'Fund' },
    { id: 'withdraw', label: 'Withdraw' },
    { id: 'adjust', label: 'Adjust' },
]

export default function CashAccountPanel({
    portfolioId,
    cashBalance = 0,
    currencyCode = 'ZAR',
    isTfsa = false,
    onChanged,
}) {
    const [action, setAction] = useState(null)
    const [amount, setAmount] = useState('')
    const [submitting, setSubmitting] = useState(false)
    const [error, setError] = useState('')

    const money = (value) =>
        formatCurrency(value, {
            currency: currencyCode || 'ZAR',
            minimumFractionDigits: 2,
            maximumFractionDigits: 2,
        })

    const openAction = (nextAction) => {
        setAction(nextAction)
        setAmount(nextAction === 'adjust' ? String(cashBalance ?? 0) : '')
        setError('')
    }

    const closeAction = () => {
        setAction(null)
        setAmount('')
        setError('')
    }

    const handleSubmit = async (event) => {
        event.preventDefault()
        if (!portfolioId || !action) return
        const parsed = parseFloat(String(amount).replace(/,/g, ''))
        if (!Number.isFinite(parsed) || (action !== 'adjust' && parsed <= 0) || (action === 'adjust' && parsed < 0)) {
            setError(action === 'adjust' ? 'Enter a cash balance of zero or more' : 'Enter an amount greater than zero')
            return
        }

        setSubmitting(true)
        setError('')
        try {
            if (action === 'adjust') {
                await axios.post(`/api/investments/${portfolioId}/cash/adjust`, {
                    cash_balance: parsed,
                })
            } else {
                await axios.post(`/api/investments/${portfolioId}/cash/${action}`, {
                    amount: parsed,
                })
            }
            closeAction()
            onChanged?.()
        } catch (err) {
            setError(err.response?.data?.detail || 'Could not update cash')
        } finally {
            setSubmitting(false)
        }
    }

    return (
        <PaperCard className="p-5 sm:p-6">
            <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
                <div>
                    <p className={paperEyebrow}>Cash</p>
                    <p className={`mt-1 text-2xl ${paperMoney} text-[var(--paper-ink)]`}>
                        <BlurredValue>{money(cashBalance || 0)}</BlurredValue>
                    </p>
                    <p className="mt-1 text-xs text-[var(--paper-muted)]">
                        {isTfsa
                            ? 'Uninvested cash in this TFSA. Contributions and sale proceeds land here until you buy.'
                            : 'Uninvested cash in this account. Fund it before buying, or keep sale proceeds here.'}
                    </p>
                </div>
                <div className="flex flex-wrap gap-2">
                    {ACTIONS.map((item) => (
                        <button
                            key={item.id}
                            type="button"
                            onClick={() => openAction(item.id)}
                            className={paperBtnGhost}
                        >
                            {item.label}
                        </button>
                    ))}
                </div>
            </div>

            {action && (
                <form onSubmit={handleSubmit} className="mt-4 space-y-3 rounded-md border border-[var(--paper-line)] bg-[var(--paper-canvas)] p-4">
                    <label htmlFor="cash-action-amount" className="block text-sm font-medium text-[var(--paper-ink)]">
                        {action === 'adjust' ? 'Broker cash balance' : action === 'fund' ? 'Amount to fund' : 'Amount to withdraw'}
                    </label>
                    <input
                        id="cash-action-amount"
                        type="number"
                        step="0.01"
                        min={action === 'adjust' ? '0' : '0.01'}
                        value={amount}
                        onChange={(e) => setAmount(e.target.value)}
                        className={paperField}
                    />
                    {action === 'fund' && isTfsa && (
                        <p className="text-xs text-[var(--paper-muted)]">
                            Fund does not count as a TFSA contribution. Use the contribution form for new TFSA money.
                        </p>
                    )}
                    {error && (
                        <div
                            role="alert"
                            className="flex items-center gap-2 text-sm text-[var(--paper-brick)]"
                        >
                            <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                            {error}
                        </div>
                    )}
                    <div className="flex justify-end gap-2">
                        <button type="button" onClick={closeAction} className={paperBtnGhost}>
                            Cancel
                        </button>
                        <button type="submit" disabled={submitting} className={paperBtnPrimary}>
                            {submitting ? 'Saving…' : `Confirm ${action}`}
                        </button>
                    </div>
                </form>
            )}
        </PaperCard>
    )
}
