import { useState } from 'react'
import { ChevronLeft, ChevronRight, Pencil } from 'lucide-react'
import { formatDateSafe } from '../utils/numberFormatting'
import { paperBtnGhost, paperField, paperIconBtn } from './appUi'

export function monthKeyFromParts(year, month) {
    return `${year}-${String(month).padStart(2, '0')}`
}

export function shiftMonthKey(key, delta) {
    const [year, month] = key.split('-').map(Number)
    const next = new Date(year, month - 1 + delta, 1)
    return monthKeyFromParts(next.getFullYear(), next.getMonth() + 1)
}

export function formatMonthLabel(key) {
    const [year, month] = key.split('-').map(Number)
    return new Date(year, month - 1, 1).toLocaleDateString('en-ZA', { month: 'short', year: 'numeric' })
}

export function formatPeriodCaption(fromDate, toDate) {
    if (!fromDate || !toDate) return ''
    const fromYear = fromDate.slice(0, 4)
    const toYear = toDate.slice(0, 4)
    const crossYear = fromYear !== toYear
    const fromOpts = { day: 'numeric', month: 'short' }
    const toOpts = crossYear
        ? { day: 'numeric', month: 'short' }
        : { day: 'numeric', month: 'short', year: 'numeric' }
    return `${formatDateSafe(fromDate, fromOpts)} – ${formatDateSafe(toDate, toOpts)}`
}

export function PeriodSwitcher({
    value,
    isCurrent,
    onChange,
    onCurrent,
    periodRange = null,
    customDates = false,
    onSaveDates = null,
    showDateCaption = false,
    allowEdit = true,
}) {
    const [editing, setEditing] = useState(false)
    const [startDate, setStartDate] = useState(periodRange?.from_date || '')
    const [endDate, setEndDate] = useState(periodRange?.to_date || '')
    const [dateError, setDateError] = useState('')

    const canEdit = allowEdit && Boolean(onSaveDates)
    const caption = periodRange ? formatPeriodCaption(periodRange.from_date, periodRange.to_date) : ''
    const captionLabel = caption
        ? `${caption}${customDates ? ' (custom dates)' : ''}`
        : ''

    const openEditor = () => {
        setStartDate(periodRange?.from_date || '')
        setEndDate(periodRange?.to_date || '')
        setDateError('')
        setEditing(true)
    }

    const saveDates = async (event) => {
        event.preventDefault()
        if (!startDate || !endDate) {
            setDateError('Enter both a start and end date.')
            return
        }
        if (startDate > endDate) {
            setDateError('Start date must be on or before the end date.')
            return
        }
        try {
            await onSaveDates?.({ period_start_date: startDate, period_end_date: endDate })
            setEditing(false)
        } catch (err) {
            setDateError(err.response?.data?.detail || 'Could not save period dates')
        }
    }

    return (
        <div className="flex flex-col items-center gap-1 sm:items-start">
            <div className="inline-flex items-center rounded-lg border border-[var(--paper-line)] bg-[var(--paper-card)] p-1">
                <button
                    type="button"
                    className={paperIconBtn}
                    aria-label="Previous period"
                    onClick={() => onChange(shiftMonthKey(value, -1))}
                >
                    <ChevronLeft className="h-4 w-4" aria-hidden="true" />
                </button>
                <label className="relative mx-0.5 block h-10 w-[7.75rem] cursor-pointer">
                    <span className="pointer-events-none absolute inset-0 flex items-center justify-center text-sm font-medium tabular-nums text-[var(--paper-ink)]">
                        {formatMonthLabel(value)}
                    </span>
                    <span className="sr-only">Budget period</span>
                    <input
                        type="month"
                        value={value}
                        onChange={(e) => {
                            if (e.target.value) onChange(e.target.value)
                        }}
                        className="absolute inset-0 h-full w-full cursor-pointer opacity-0"
                    />
                </label>
                <button
                    type="button"
                    className={paperIconBtn}
                    aria-label="Next period"
                    onClick={() => onChange(shiftMonthKey(value, 1))}
                >
                    <ChevronRight className="h-4 w-4" aria-hidden="true" />
                </button>
                {canEdit ? (
                    <button
                        type="button"
                        className={paperIconBtn}
                        aria-label="Edit period dates"
                        title="Edit period dates"
                        onClick={openEditor}
                    >
                        <Pencil className="h-4 w-4" aria-hidden="true" />
                    </button>
                ) : null}
                {isCurrent ? null : (
                    <button
                        type="button"
                        onClick={onCurrent}
                        className={`${paperIconBtn} px-3 text-sm font-medium`}
                    >
                        Now
                    </button>
                )}
            </div>
            {(showDateCaption || !canEdit) && caption ? (
                <p className="text-center text-xs text-[var(--paper-muted)] sm:text-left" title={captionLabel}>
                    {caption}
                    {customDates ? <span className="text-[var(--paper-muted)]"> · custom</span> : null}
                </p>
            ) : null}
            {editing ? (
                <form onSubmit={saveDates} className="w-full max-w-sm space-y-2 rounded-md border border-[var(--paper-line)] bg-[var(--paper-card)] p-3">
                    <label className="block text-xs text-[var(--paper-muted)]" htmlFor="period-start-date">Start date</label>
                    <input id="period-start-date" type="date" value={startDate} onChange={(e) => setStartDate(e.target.value)} className={paperField} />
                    <label className="block text-xs text-[var(--paper-muted)]" htmlFor="period-end-date">End date</label>
                    <input id="period-end-date" type="date" value={endDate} onChange={(e) => setEndDate(e.target.value)} className={paperField} />
                    {dateError ? <p className="text-sm text-[var(--paper-brick)]" role="alert">{dateError}</p> : null}
                    <div className="flex gap-2">
                        <button type="submit" className={paperBtnGhost}>Save dates</button>
                        <button type="button" className={paperBtnGhost} onClick={() => setEditing(false)}>Cancel</button>
                    </div>
                </form>
            ) : null}
        </div>
    )
}