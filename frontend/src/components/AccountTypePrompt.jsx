import { Link } from 'react-router-dom'
import { AlertTriangle } from 'lucide-react'
import { PaperCard, paperBtnPrimary } from './appUi'

/** Asks the user to set missing account types. BudgetHQ never works a type out itself. */
export default function AccountTypePrompt({ names, showLink = true }) {
    if (!names?.length) return null
    return (
        <PaperCard
            as="section"
            aria-label="Set account type"
            className="flex flex-col gap-3 p-5 sm:flex-row sm:items-center sm:justify-between sm:p-6"
        >
            <div className="flex min-w-0 items-start gap-3">
                <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-[var(--paper-brick)]" aria-hidden="true" />
                <div className="min-w-0">
                    <h2 className="text-sm font-semibold text-[var(--paper-ink)]">Set account type</h2>
                    <p className="mt-1 break-words text-sm text-[var(--paper-muted)]">
                        Not set: {names.join(', ')}. Until you choose, these don&apos;t count as loans, so loan payments
                        and balances may be wrong.
                    </p>
                </div>
            </div>
            {showLink ? (
                <Link to="/investec/accounts" className={`${paperBtnPrimary} shrink-0`}>
                    Set account types
                </Link>
            ) : null}
        </PaperCard>
    )
}
