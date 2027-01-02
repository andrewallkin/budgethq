import { useState } from 'react'
import axios from 'axios'
import { ACCOUNT_KINDS, patchFromManualKind } from '../utils/accountTypes'
import { PaperDialog, paperBtnGhost, paperBtnPrimary, paperEyebrow, paperField } from './appUi'

const EMPTY = { name: '', balance: '', kind: '' }

export default function AddManualAccountModal({ isOpen, onClose, onSuccess }) {
    const [form, setForm] = useState(EMPTY)
    const [errors, setErrors] = useState({})
    const [submitting, setSubmitting] = useState(false)

    const set = (field, value) => setForm((current) => ({ ...current, [field]: value }))

    const handleClose = () => {
        setForm(EMPTY)
        setErrors({})
        onClose()
    }

    const handleSubmit = async (event) => {
        event.preventDefault()
        const balance = parseFloat(form.balance)
        const found = {}
        if (!form.name.trim()) found.name = 'Enter an account name'
        if (!form.kind) found.kind = 'Choose an account type'
        if (Number.isNaN(balance) || balance < 0) found.balance = 'Enter a balance of 0 or more'
        setErrors(found)
        if (Object.keys(found).length > 0) return

        setSubmitting(true)
        try {
            await axios.post('/api/manual-accounts', {
                name: form.name.trim(),
                balance,
                ...patchFromManualKind(form.kind),
            })
            onSuccess?.()
            handleClose()
        } catch (err) {
            const detail = err.response?.data?.detail
            setErrors({ form: typeof detail === 'string' ? detail : 'Could not add the account. Try again.' })
        } finally {
            setSubmitting(false)
        }
    }

    const field = (name) => ({
        id: `manual-${name}`,
        value: form[name],
        onChange: (event) => set(name, event.target.value),
        className: paperField,
        'aria-invalid': Boolean(errors[name]),
        'aria-describedby': errors[name] ? `manual-${name}-error` : undefined,
    })
    const label = (name, text) => (
        <label htmlFor={`manual-${name}`} className={`${paperEyebrow} mb-1.5 block`}>{text}</label>
    )
    const error = (name) =>
        errors[name] ? (
            <p id={`manual-${name}-error`} role="alert" className="mt-1 text-sm text-[var(--paper-brick)]">{errors[name]}</p>
        ) : null

    return (
        <PaperDialog
            open={isOpen}
            onClose={handleClose}
            title="Add manual account"
            footer={
                <>
                    <button type="button" onClick={handleClose} className={paperBtnGhost}>Cancel</button>
                    <button type="submit" form="manual-account-form" disabled={submitting} className={paperBtnPrimary}>
                        {submitting ? 'Adding…' : 'Add account'}
                    </button>
                </>
            }
        >
            <form id="manual-account-form" onSubmit={handleSubmit} noValidate className="space-y-4">
                <div>
                    {label('name', 'Account name')}
                    <input type="text" {...field('name')} autoFocus />
                    {error('name')}
                </div>
                <fieldset>
                    <legend className={`${paperEyebrow} mb-2 block`}>Account type</legend>
                    <div className="space-y-1">
                        {ACCOUNT_KINDS.map((kind) => (
                            <label key={kind.value} className="flex cursor-pointer items-center gap-2 rounded-md border border-[var(--paper-line)] px-3 py-2.5 text-sm hover:bg-[var(--paper-canvas)]">
                                <input
                                    type="radio"
                                    name="manual-kind"
                                    value={kind.value}
                                    checked={form.kind === kind.value}
                                    onChange={() => set('kind', kind.value)}
                                />
                                {kind.label}
                            </label>
                        ))}
                    </div>
                    {error('kind')}
                </fieldset>
                <div>
                    {label('balance', 'Balance')}
                    <input type="number" step="0.01" min="0" {...field('balance')} />
                    {error('balance')}
                </div>
                {error('form')}
            </form>
        </PaperDialog>
    )
}