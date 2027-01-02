import { useEffect, useId, useState } from 'react'
import { paperBtnGhost, paperField } from './appUi'

const HINT_OFF = 'Keeps this out of Spent until the money that pays for it arrives.'
const HINT_ON =
    'Left out of Spent for now. Clear this if no more money is coming, and what is left counts as Spent.'

/** Marks money out as waiting for a payout, with a note of who or what will pay. */
export default function WaitingForCover({
    waiting,
    note,
    label = 'Waiting to be covered',
    onSave,
    variant = 'full',
}) {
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

    if (variant === 'compact') {
        const chipId = `${id}-chip`
        const hint = waiting ? HINT_ON : HINT_OFF
        return (
            <div className="flex flex-wrap items-center gap-2">
                <span className="relative inline-flex group">
                    <button
                        type="button"
                        id={chipId}
                        role="switch"
                        aria-checked={Boolean(waiting)}
                        aria-describedby={`${id}-hint`}
                        title={hint}
                        disabled={saving}
                        onClick={() => save(!waiting)}
                        className={`min-h-9 cursor-pointer rounded-full border px-2.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--paper-accent)]/40 ${
                            waiting
                                ? 'border-[var(--paper-accent)] bg-[var(--paper-accent)]/12 text-[var(--paper-accent)]'
                                : 'border-[var(--paper-line)] text-[var(--paper-muted)] hover:border-[var(--paper-ink)]/40 hover:text-[var(--paper-ink)]'
                        }`}
                    >
                        {waiting ? 'Waiting' : 'Wait for cover'}
                    </button>
                    <span
                        id={`${id}-hint`}
                        role="tooltip"
                        className="pointer-events-none absolute bottom-full left-1/2 z-30 mb-1.5 hidden w-56 -translate-x-1/2 rounded-md border border-[var(--paper-line)] bg-[var(--paper-card)] px-2.5 py-2 text-left text-[11px] font-normal leading-snug text-[var(--paper-ink)] shadow-sm group-hover:block group-focus-within:block"
                    >
                        {hint}
                    </span>
                </span>
                {waiting ? (
                    <input
                        type="text"
                        maxLength={255}
                        value={draft}
                        aria-label="Who or what will pay"
                        placeholder="Who will pay"
                        aria-label="Cover reason — who will pay"
                        onChange={(event) => setDraft(event.target.value)}
                        onBlur={() => {
                            if (draft !== (note || '')) save(true)
                        }}
                        className="min-w-0 w-full flex-1 rounded-md border border-[var(--paper-line)] bg-transparent px-2 py-2 text-sm sm:max-w-[12rem]"
                    />
                ) : null}
                {error ? (
                    <p role="alert" className="w-full text-xs text-[var(--paper-brick)]">
                        {error}
                    </p>
                ) : null}
            </div>
        )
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
                {waiting ? HINT_ON : HINT_OFF}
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
                        <label htmlFor={`${id}-note`} className="mb-1 block text-xs text-[var(--paper-muted)]">
                            Who or what will pay
                        </label>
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