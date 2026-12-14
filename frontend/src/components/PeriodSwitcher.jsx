import { ChevronLeft, ChevronRight } from 'lucide-react'
import { paperIconBtn } from './appUi'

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

export function PeriodSwitcher({ value, isCurrent, onChange, onCurrent }) {
    return (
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
    )
}
