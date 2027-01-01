import { useState } from 'react'
import { Link } from 'react-router-dom'
import axios from 'axios'
import { AlertTriangle, CheckCircle2, ShieldCheck } from 'lucide-react'
import BlurredValue from './BlurredValue'
import { formatCurrency, formatDateSafe } from '../utils/numberFormatting'
import { PaperCard, paperBtnPrimary, paperDivider, paperEyebrow, paperField, paperMoney } from './appUi'

const isoDay = (date) => {
    const pad = (n) => String(n).padStart(2, '0')
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
}

const daysAgo = (days) => {
    const date = new Date()
    date.setDate(date.getDate() - days)
    return isoDay(date)
}

const accountName = (account) => account.reference_name || account.account_name || `Account ${account.id}`

const linkClass =
    'inline-flex min-h-[40px] items-center rounded-md px-2 text-sm font-medium text-[var(--paper-ink)] underline underline-offset-4 hover:bg-[var(--paper-canvas)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--paper-accent)]/40'

function OpenTransaction({ id, children = 'Open' }) {
    return (
        <Link to={`/investec/transactions?transaction=${id}`} className={linkClass}>
            {children}
            <span className="sr-only"> transaction {id}</span>
        </Link>
    )
}

function Movement({ item, note, action }) {
    const sign = item.transaction_type === 'CREDIT' ? '+' : '-'
    return (
        <li className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 py-2">
            <div className="min-w-0 flex-1">
                <p className="break-words text-sm text-[var(--paper-ink)]">{item.description || 'No description'}</p>
                <p className="text-xs text-[var(--paper-muted)]">
                    {formatDateSafe(item.transaction_date, { day: 'numeric', month: 'short', year: 'numeric' })}
                    {note ? <> · {note}</> : null}
                </p>
            </div>
            <BlurredValue className={`text-sm ${paperMoney} text-[var(--paper-ink)]`}>
                {sign}
                {formatCurrency(Math.abs(Number(item.amount) || 0))}
            </BlurredValue>
            {action}
        </li>
    )
}

function Findings({ title, help, children }) {
    return (
        <div className="mt-4">
            <h4 className="text-sm font-medium text-[var(--paper-ink)]">{title}</h4>
            <p className="mt-0.5 text-xs text-[var(--paper-muted)]">{help}</p>
            <ul className={`mt-1 ${paperDivider}`}>{children}</ul>
        </div>
    )
}

const FINAL_ID = {
    visible: 'The visible copy has the current Investec id.',
    hidden: 'The hidden copy has the current Investec id.',
}

function AccountResult({ name, result, error }) {
    if (error) {
        return (
            <article className="py-4">
                <h3 className="text-sm font-medium text-[var(--paper-ink)]">{name}</h3>
                <p role="alert" className="mt-1 text-sm text-[var(--paper-brick)]">{error}</p>
            </article>
        )
    }
    const missing = result.missing_from_budgethq || []
    const extra = result.extra_in_budgethq || []
    const balances = result.running_balance_mismatches || []
    const ambiguous = result.ambiguous_matches || []
    const pairs = result.hidden_duplicate_pairs || []
    const payments = result.ambiguous_payments || []
    const latest = result.latest_balance_match

    return (
        <article className="py-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-medium text-[var(--paper-ink)]">{name}</h3>
                <p
                    className={`inline-flex items-center gap-1.5 text-sm font-medium ${
                        result.in_sync ? 'text-[var(--paper-olive)]' : 'text-[var(--paper-brick)]'
                    }`}
                >
                    {result.in_sync ? (
                        <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
                    ) : (
                        <AlertTriangle className="h-4 w-4" aria-hidden="true" />
                    )}
                    {result.in_sync ? 'In sync' : 'Does not match'}
                </p>
            </div>
            <p className="mt-1 text-sm text-[var(--paper-muted)]">
                Investec has {result.feed_count}, BudgetHQ has {result.db_count}.
                {latest?.matches === true ? ' Latest balance matches.' : null}
                {latest?.matches === false ? (
                    <span className="text-[var(--paper-brick)]">
                        {' '}Latest balance differs: BudgetHQ{' '}
                        <BlurredValue>{formatCurrency(latest.stored_running_balance)}</BlurredValue>, Investec{' '}
                        <BlurredValue>{formatCurrency(latest.investec_balance)}</BlurredValue>.
                    </span>
                ) : null}
            </p>

            {missing.length > 0 ? (
                <Findings title={`Missing from BudgetHQ (${missing.length})`} help="Investec has these. BudgetHQ doesn't.">
                    {missing.map((item, index) => <Movement key={index} item={item} />)}
                </Findings>
            ) : null}
            {extra.length > 0 ? (
                <Findings title={`Extra in BudgetHQ (${extra.length})`} help="Investec doesn't have these. They may be duplicates.">
                    {extra.map((item) => (
                        <Movement key={item.transaction_id} item={item} action={<OpenTransaction id={item.transaction_id} />} />
                    ))}
                </Findings>
            ) : null}
            {ambiguous.length > 0 ? (
                <Findings title={`Unclear matches (${ambiguous.length})`} help="More than one stored transaction could be the same one.">
                    {ambiguous.map((item, index) => (
                        <Movement
                            key={index}
                            item={item.investec}
                            action={
                                <span className="flex flex-wrap">
                                    {item.candidate_transaction_ids.map((id) => (
                                        <OpenTransaction key={id} id={id}>#{id}</OpenTransaction>
                                    ))}
                                </span>
                            }
                        />
                    ))}
                </Findings>
            ) : null}
            {payments.length > 0 ? (
                <Findings
                    title={`Unclear receiving account (${payments.length})`}
                    help="More than one pairing fits. Open the payment and choose its receiving account."
                >
                    {payments.map((item) => (
                        <Movement
                            key={item.transaction_id}
                            item={item}
                            note={`Could be ${[...new Set(item.candidates.map((credit) => credit.account_name))].join(' or ')}`}
                            action={<OpenTransaction id={item.transaction_id} />}
                        />
                    ))}
                </Findings>
            ) : null}
            {balances.length > 0 ? (
                <Findings title={`Running balance differs (${balances.length})`} help="The transaction matches, but its stored balance is out of date.">
                    {balances.map((item) => (
                        <Movement
                            key={item.transaction_id}
                            item={item}
                            note={
                                <BlurredValue>
                                    {formatCurrency(item.running_balance)} stored, {formatCurrency(item.investec_running_balance)} at Investec
                                </BlurredValue>
                            }
                            action={<OpenTransaction id={item.transaction_id} />}
                        />
                    ))}
                </Findings>
            ) : null}
            {pairs.length > 0 ? (
                <Findings title={`Hidden duplicates (${pairs.length})`} help="A hidden transaction looks like a copy of a visible one.">
                    {pairs.map((pair) => (
                        <Movement
                            key={pair.hidden.transaction_id}
                            item={pair.visible}
                            note={FINAL_ID[pair.final_id_held_by] || 'Neither copy has the current Investec id.'}
                            action={
                                <span className="flex flex-wrap">
                                    <OpenTransaction id={pair.visible.transaction_id}>Visible</OpenTransaction>
                                    <OpenTransaction id={pair.hidden.transaction_id}>Hidden</OpenTransaction>
                                </span>
                            }
                        />
                    ))}
                </Findings>
            ) : null}
        </article>
    )
}

/** Compares stored transactions with Investec. Checking never changes or syncs anything. */
export default function SyncIntegrityPanel({ accounts }) {
    const [accountId, setAccountId] = useState('')
    const [fromDate, setFromDate] = useState(() => daysAgo(30))
    const [toDate, setToDate] = useState(() => daysAgo(0))
    const [checking, setChecking] = useState(false)
    const [results, setResults] = useState([])
    const [error, setError] = useState('')

    const active = accounts.filter((account) => account.is_active)
    if (active.length === 0) return null

    const handleCheck = async (event) => {
        event.preventDefault()
        setError('')
        if (!fromDate || !toDate || fromDate > toDate) {
            setError('Choose a start date on or before the end date.')
            return
        }
        setChecking(true)
        setResults([])
        const chosen = accountId ? active.filter((account) => String(account.id) === accountId) : active
        const checked = []
        // One at a time: Investec rate-limits parallel requests.
        for (const account of chosen) {
            try {
                const response = await axios.get('/api/investec/reconcile', {
                    params: { account_id: account.id, from_date: fromDate, to_date: toDate },
                })
                checked.push({ id: account.id, name: accountName(account), result: response.data })
            } catch (err) {
                const detail = err.response?.data?.detail
                checked.push({
                    id: account.id,
                    name: accountName(account),
                    error: typeof detail === 'string' ? detail : 'Could not check this account. Try again.',
                })
            }
            setResults([...checked])
        }
        setChecking(false)
    }

    const problems = results.filter((item) => item.error || !item.result.in_sync).length
    // Every answer lists all accounts without a type, so show the latest list once.
    const withoutType = results.findLast((item) => item.result)?.result.accounts_without_type || []

    return (
        <PaperCard className="p-5 sm:p-6">
            <h2 className={paperEyebrow}>Sync integrity</h2>
            <p className="mt-1 max-w-2xl text-sm text-[var(--paper-muted)]">
                Compare BudgetHQ with Investec to find missing or duplicate transactions. Checking doesn&apos;t change anything.
            </p>
            <form onSubmit={handleCheck} className="mt-4 grid grid-cols-1 items-end gap-3 sm:grid-cols-2 lg:grid-cols-[minmax(0,1fr)_10rem_10rem_auto]">
                <div>
                    <label htmlFor="sync-account" className={`${paperEyebrow} mb-1.5 block`}>Account</label>
                    <select id="sync-account" value={accountId} onChange={(e) => setAccountId(e.target.value)} className={paperField}>
                        <option value="">All accounts</option>
                        {active.map((account) => (
                            <option key={account.id} value={account.id}>{accountName(account)}</option>
                        ))}
                    </select>
                </div>
                <div>
                    <label htmlFor="sync-from" className={`${paperEyebrow} mb-1.5 block`}>From</label>
                    <input id="sync-from" type="date" value={fromDate} max={toDate} onChange={(e) => setFromDate(e.target.value)} className={paperField} />
                </div>
                <div>
                    <label htmlFor="sync-to" className={`${paperEyebrow} mb-1.5 block`}>To</label>
                    <input id="sync-to" type="date" value={toDate} min={fromDate} onChange={(e) => setToDate(e.target.value)} className={paperField} />
                </div>
                <button type="submit" disabled={checking} className={paperBtnPrimary}>
                    <ShieldCheck className="h-4 w-4" aria-hidden="true" />
                    {checking ? 'Checking…' : 'Check'}
                </button>
            </form>
            {error ? <p role="alert" className="mt-3 text-sm text-[var(--paper-brick)]">{error}</p> : null}
            <p role="status" className="sr-only">
                {!checking && results.length > 0
                    ? problems === 0
                        ? 'All checked accounts are in sync.'
                        : `${problems} of ${results.length} accounts need attention.`
                    : ''}
                {!checking && withoutType.length > 0 ? ` Accounts without a type: ${withoutType.length}.` : ''}
            </p>
            {withoutType.length > 0 ? (
                <Findings
                    title={`No account type (${withoutType.length})`}
                    help="Set each account's type on this page, then check again. Until then, these don't count as loans."
                >
                    {withoutType.map((account) => (
                        <li key={`${account.source}-${account.account_id}`} className="break-words py-2 text-sm text-[var(--paper-ink)]">
                            {account.account_name}
                            <span className="text-xs text-[var(--paper-muted)]"> · {account.source === 'manual' ? 'Manual' : 'Investec'}</span>
                        </li>
                    ))}
                </Findings>
            ) : null}
            {results.length > 0 ? (
                <div className={`mt-4 border-t border-[var(--paper-line)] ${paperDivider}`}>
                    {results.map((item) => <AccountResult key={item.id} {...item} />)}
                </div>
            ) : null}
        </PaperCard>
    )
}
