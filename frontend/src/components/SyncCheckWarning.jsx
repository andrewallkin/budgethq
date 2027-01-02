import { AlertTriangle, X } from 'lucide-react'
import { PaperCard } from './appUi'
import { syncProblemFingerprint } from '../utils/syncCheck'

export default function SyncCheckWarning({ summary, dismissedFingerprint, onDismiss, onViewCheck }) {
    if (!summary?.problems?.length) return null
    const fingerprint = syncProblemFingerprint(summary)
    if (dismissedFingerprint === fingerprint) return null

    const first = summary.problems[0]
    const extra = summary.problems.length - 1
    const message =
        extra > 0
            ? `${first.name} doesn't match Investec (+${extra} more).`
            : `${first.name} doesn't match Investec.`

    return (
        <PaperCard className="flex items-start gap-3 p-4">
            <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-[var(--paper-brick)]" aria-hidden="true" />
            <div className="min-w-0 flex-1">
                <p className="text-sm text-[var(--paper-ink)]">{message}</p>
                <button
                    type="button"
                    onClick={() => onViewCheck?.(first.id)}
                    className="mt-1 cursor-pointer text-sm font-medium text-[var(--paper-ink)] underline underline-offset-4 hover:opacity-80"
                >
                    View sync check
                </button>
            </div>
            <button
                type="button"
                onClick={() => onDismiss?.(fingerprint)}
                className="inline-flex min-h-10 min-w-10 shrink-0 cursor-pointer items-center justify-center rounded-md text-[var(--paper-muted)] transition-colors hover:bg-[var(--paper-canvas)] hover:text-[var(--paper-ink)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--paper-accent)]/40"
                aria-label="Dismiss sync warning"
            >
                <X className="h-4 w-4" aria-hidden="true" />
            </button>
        </PaperCard>
    )
}