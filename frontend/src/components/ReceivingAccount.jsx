import { useEffect, useState } from 'react'
import axios from 'axios'
import { paperEyebrow, paperField } from './appUi'

const AUTOMATIC = 'automatic'
const NONE = 'none'

/** Which of the user's own accounts a debit went to. Usually paired automatically. */
export default function ReceivingAccount({ transaction, onChanged }) {
    const [accounts, setAccounts] = useState([])
    const [saving, setSaving] = useState(false)
    const [saved, setSaved] = useState(false)
    const [error, setError] = useState('')

    useEffect(() => {
        let current = true
        axios
            .get('/api/investec/accounts')
            .then((response) => {
                if (current) setAccounts(Array.isArray(response.data) ? response.data : [])
            })
            .catch(() => {
                if (current) setError('Could not load your accounts.')
            })
        return () => {
            current = false
        }
    }, [])

    const { receiving_account_id: accountId, receiving_account_source: source } = transaction
    const receiving = accounts.find((account) => account.id === accountId)
    const name = (account) => account.reference_name || account.account_name
    const value = source === 'user' ? (accountId == null ? NONE : String(accountId)) : AUTOMATIC

    const handleChange = async (event) => {
        const choice = event.target.value
        setSaving(true)
        setSaved(false)
        setError('')
        try {
            await axios.patch(
                `/api/investec/transactions/${transaction.id}/receiving-account`,
                choice === AUTOMATIC ? { automatic: true } : { account_id: choice === NONE ? null : Number(choice) },
            )
            setSaved(true)
            await onChanged?.()
        } catch (err) {
            const detail = err.response?.data?.detail
            setError(typeof detail === 'string' ? detail : 'Could not save the receiving account. Try again.')
        } finally {
            setSaving(false)
        }
    }

    return (
        <div>
            <label htmlFor="receiving-account" className={`${paperEyebrow} mb-1.5 block`}>Receiving account</label>
            <select
                id="receiving-account"
                value={value}
                onChange={handleChange}
                disabled={saving}
                aria-describedby={error ? 'receiving-account-help receiving-account-error' : 'receiving-account-help'}
                className={paperField}
            >
                <option value={AUTOMATIC}>
                    {source === 'auto' && receiving ? `Automatic: ${name(receiving)}` : 'Automatic: none found'}
                </option>
                <option value={NONE}>Not my own account</option>
                {accounts
                    .filter((account) => account.id !== transaction.account_id)
                    .map((account) => (
                        <option key={account.id} value={account.id}>{name(account)}</option>
                    ))}
            </select>
            <p id="receiving-account-help" className="mt-1 text-xs text-[var(--paper-muted)]">
                {receiving?.account_type === 'loan'
                    ? 'Paid into a loan account, so it counts once as Loan Repayment.'
                    : 'Money paid into your loan account counts as spending. Moves to your other accounts don\'t.'}
            </p>
            <p role="status" className="text-xs text-[var(--paper-olive)]">{saved ? 'Receiving account saved' : ''}</p>
            {error ? (
                <p id="receiving-account-error" role="alert" className="mt-1 text-sm text-[var(--paper-brick)]">{error}</p>
            ) : null}
        </div>
    )
}
