import { useEffect, useId, useState } from 'react'
import { paperBtnGhost, paperField } from './appUi'

/** Marks money out as waiting for a payout, with a note of who or what will pay. */
export default function WaitingForCover({ waiting, note, label = 'Waiting to be covered', onSave }) {
    const id = useId()
    const [draft, setDraft] = useState(note || '')
    const [saving, setSaving] = useState(false)
    const [error, setError] = useState('')

    useEffect(() => setDraft(note || ''), [note])

    const save = async (nextWaiting) => {
        setSaving(true)
        setError('')
        try {
            await onSave({ waiting_for_cover: nextWaiting, waiting_for_cover_note: draft.trim() || null })
        } catch (err) {
            setError(err.response?.data?.detail || 'Could not save. Try again.')
        } finally {
            setSaving(false)
        }
    }

    return (
        <div className="space-y-2">
            <label className="flex min-h-10 cursor-pointer items-center gap-2 text-sm text-[var(--paper-ink)]">
                <input
                    type="checkbox"
                    checked={Boolean(waiting)}
                    disabled={saving}
                    onChange={(event) => save(event.target.checked)}
                    aria-describedby={`${id}-hint`}
                    className="h-4 w-4"
                />
                {label}
            </label>
            <p id={`${id}-hint`} className="text-xs text-[var(--paper-muted)]">
                {waiting
                    ? 'Left out of Spent for now. Clear this if no more money is coming, and what is left counts as Spent.'
                    : 'Keeps this out of Spent until the money that pays for it arrives.'}
            </p>
            {waiting ? (
                <form
                    className="flex flex-wrap items-end gap-2"
                    onSubmit={(event) => {
                        event.preventDefault()
                        save(true)
                    }}
                >
                    <div className="min-w-0 flex-1">
                        <label htmlFor={`${id}-note`} className="mb-1 block text-xs text-[var(--paper-muted)]">Who or what will pay</label>
                        <input
                            id={`${id}-note`}
                            type="text"
                            maxLength={255}
                            value={draft}
                            onChange={(event) => setDraft(event.target.value)}
                            placeholder="Irregular Costs GoalSave"
                            className={paperField}
                        />
                    </div>
                    <button type="submit" disabled={saving || draft === (note || '')} className={paperBtnGhost}>
                        {saving ? 'Saving…' : 'Save'}
                    </button>
                </form>
            ) : null}
            {error ? <p role="alert" className="text-sm text-[var(--paper-brick)]">{error}</p> : null}
        </div>
    )
}
