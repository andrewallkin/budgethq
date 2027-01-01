import { Fragment, useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import axios from 'axios'
import { AlertTriangle, ChevronDown, ChevronRight, Download, Info, Lock } from 'lucide-react'
import AccountTypePrompt from '../components/AccountTypePrompt'
import BlurredValue from '../components/BlurredValue'
import { useAuth } from '../context/AuthContext'
import { formatCurrency, formatPercent } from '../utils/numberFormatting'
import { Bar, BarChart, CartesianGrid, Cell, LabelList, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { CATEGORY_LABELS } from '../utils/transactionCategories'
import { BankingLoading, BankingPageHeader } from '../components/BankingNav'
import { PeriodSwitcher, monthKeyFromParts } from '../components/PeriodSwitcher'
import { budgetPlanStatus } from '../utils/budgetPlanStatus'
import TransactionDetailsModal from '../components/TransactionDetailsModal'
import TransactionExportModal from '../components/TransactionExportModal'
import {
    PAPER_BUDGET_COLORS,
    PAPER_CHART,
    PaperCard,
    paperBtnGhost,
    paperDivider,
    paperEyebrow,
    paperMoney,
    paperMoneyTone,
} from '../components/appUi'

const PAPER_CATEGORY_COLORS = {
    needs: PAPER_BUDGET_COLORS.Needs,
    wants: PAPER_BUDGET_COLORS.Wants,
    savings: PAPER_BUDGET_COLORS.Savings,
    default: PAPER_CHART.olive,
    accent: PAPER_CHART.khaki,
    umber: PAPER_CHART.umber,
}

const SPEND_BREAKDOWN_COLORS = [
    PAPER_CATEGORY_COLORS.umber,
    PAPER_CATEGORY_COLORS.accent,
    PAPER_CATEGORY_COLORS.default,
    PAPER_CATEGORY_COLORS.needs,
    PAPER_CATEGORY_COLORS.wants,
    PAPER_BUDGET_COLORS.Unallocated,
]

function formatPeriodRange(fromDate, toDate) {
    const from = new Date(fromDate)
    const to = new Date(toDate)
    const opts = { day: 'numeric', month: 'short', year: 'numeric' }
    return `${from.toLocaleDateString('en-ZA', opts)} – ${to.toLocaleDateString('en-ZA', opts)}`
}

function formatTxnDate(value) {
    if (!value) return '—'
    return new Date(value).toLocaleDateString('en-ZA', { day: 'numeric', month: 'short', year: 'numeric' })
}

function formatAxisRand(value) {
    const n = Number(value) || 0
    if (Math.abs(n) >= 1000) return `${Math.round(n / 1000)}k`
    return String(Math.round(n))
}

function splitCategoryLabel(value) {
    const raw = String(value ?? '')
    if (raw.includes('&')) {
        const [left, ...rest] = raw.split(/\s*&\s*/)
        return [`${left} &`, rest.join(' & ')]
    }
    if (raw.length <= 18) return [raw]
    const cut = raw.lastIndexOf(' ', 16)
    return [raw.slice(0, cut > 8 ? cut : 16), raw.slice(cut > 8 ? cut + 1 : 16)]
}

function CategoryTick({ x, y, payload }) {
    const lines = splitCategoryLabel(payload?.value)
    return (
        <g transform={`translate(${x},${y})`}>
            <text textAnchor="end" fill="var(--paper-ink)" fontSize={12}>
                {lines.map((line, i) => (
                    <tspan key={`${line}-${i}`} x={0} dy={i === 0 ? (lines.length > 1 ? -7 : 4) : 14}>
                        {line}
                    </tspan>
                ))}
            </text>
        </g>
    )
}

function PaperChartTooltip({ active, payload, label }) {
    if (!active || !payload?.length) return null
    return (
        <div className="min-w-[200px] rounded-md border border-[var(--paper-line)] bg-[var(--paper-card)] px-3 py-2.5 shadow-sm">
            <p className="text-xs text-[var(--paper-muted)]">{label}</p>
            <ul className="mt-2 space-y-1.5">
                {payload.map((row) => (
                    <li key={row.dataKey || row.name} className="flex items-center justify-between gap-6 text-sm">
                        <span className="inline-flex items-center gap-2 text-[var(--paper-muted)]">
                            <span className="h-2 w-2 rounded-full" style={{ background: row.color || row.payload?.color }} aria-hidden="true" />
                            {row.name}
                        </span>
                        <span className={`tabular-nums text-[var(--paper-ink)] ${paperMoney}`}>
                            {formatCurrency(row.value)}
                        </span>
                    </li>
                ))}
            </ul>
        </div>
    )
}

function PaceBar({ budgeted, actual }) {
    const scale = Math.max(budgeted, actual, 1)
    const budgetPct = Math.min(100, (budgeted / scale) * 100)
    const actualPct = Math.min(100, (actual / scale) * 100)
    const over = actual > budgeted && budgeted > 0

    return (
        <div className="mt-2 space-y-1" aria-hidden="true">
            <div className="h-1.5 overflow-hidden rounded-full bg-[var(--paper-line)]">
                <div className="h-full rounded-full bg-[var(--paper-accent)]" style={{ width: `${budgetPct}%` }} />
            </div>
            <div className="h-1.5 overflow-hidden rounded-full bg-[var(--paper-line)]">
                <div
                    className="h-full rounded-full"
                    style={{
                        width: `${actualPct}%`,
                        background: over ? 'var(--paper-brick)' : 'var(--paper-olive)',
                    }}
                />
            </div>
        </div>
    )
}

function InfoTip({ label, align = 'start', children }) {
    const [open, setOpen] = useState(false)
    const ref = useRef(null)

    useEffect(() => {
        if (!open) return undefined
        const onKey = (event) => {
            if (event.key === 'Escape') setOpen(false)
        }
        const onPointer = (event) => {
            if (!ref.current?.contains(event.target)) setOpen(false)
        }
        document.addEventListener('keydown', onKey)
        document.addEventListener('click', onPointer)
        return () => {
            document.removeEventListener('keydown', onKey)
            document.removeEventListener('click', onPointer)
        }
    }, [open])

    return (
        <span ref={ref} className={`group relative inline-flex ${open ? 'z-20' : ''}`}>
            <button
                type="button"
                className="inline-flex h-7 w-7 cursor-pointer items-center justify-center rounded-full text-[var(--paper-muted)] transition-colors hover:bg-[var(--paper-canvas)] hover:text-[var(--paper-ink)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--paper-accent)]/40"
                aria-label={label}
                aria-expanded={open}
                onClick={(event) => {
                    event.stopPropagation()
                    setOpen((current) => !current)
                }}
            >
                <Info className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
            </button>
            <span
                role="tooltip"
                className={[
                    'absolute top-full z-30 mt-1.5 w-64 rounded-md border border-[var(--paper-line)] bg-[var(--paper-card)] px-2.5 py-2 text-left text-[13px] font-normal normal-case leading-snug tracking-normal text-[var(--paper-ink)] shadow-sm',
                    align === 'end' ? 'right-0' : 'left-0',
                    open ? 'block' : 'hidden group-hover:block group-focus-within:block',
                ].join(' ')}
            >
                {children}
            </span>
        </span>
    )
}

function Figure({ label, value, tip, align, href, toneClass = 'text-[var(--paper-ink)]', children }) {
    const amount = (
        <BlurredValue>
            <p className={`mt-3 text-2xl xl:text-3xl ${paperMoney} ${toneClass}`}>{value}</p>
        </BlurredValue>
    )
    return (
        <div className="p-5 sm:p-6">
            <div className="flex items-center gap-0.5">
                <p className={paperEyebrow}>{label}</p>
                <InfoTip label={`About ${label}`} align={align}>{tip}</InfoTip>
            </div>
            {href ? (
                <Link
                    to={href}
                    className="block rounded-sm text-inherit focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--paper-accent)]/40"
                >
                    {amount}
                </Link>
            ) : amount}
            {children}
        </div>
    )
}

const sectionTitle = 'mb-2 text-xs font-medium uppercase tracking-[0.12em] text-[var(--paper-muted)]'
const columnTitle = 'px-4 py-3 text-xs font-medium uppercase tracking-[0.12em] text-[var(--paper-muted)]'
const rowButton = 'flex min-h-11 w-full cursor-pointer items-center justify-between gap-4 text-left transition-colors hover:bg-[var(--paper-canvas)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[var(--paper-accent)]/40'

const HEADLINES = [
    ['budget', 'Budget', 'budgeted', 'Your budget lines for this period. Lines marked excluded on the Budget page are left out.'],
    ['extra_money_in', 'Extra money in', 'extra_money_in', 'Money that came into your daily account and hasn\'t been used to cover a purchase. Salary and moves between your own accounts are left out.'],
    ['spent', 'Spent', 'spent', 'Daily account spending after covers, plus loan payments from any account. Purchases waiting to be covered are left out.'],
    ['left_to_spend', 'Left to spend', 'remaining', 'Budget plus extra money in, minus spent.'],
]

function TierLine({ figures, field }) {
    return (
        <dl className="mt-3 space-y-1 text-sm">
            {[['Fixed', 'fixed'], ['Disposable', 'disposable']].map(([label, tier]) => (
                <div key={tier} className="flex items-baseline justify-between gap-3">
                    <dt className="text-[var(--paper-muted)]">{label}</dt>
                    <dd className="tabular-nums text-[var(--paper-ink)]">
                        <BlurredValue>{formatCurrency(figures.tiers[tier][field] ?? 0)}</BlurredValue>
                    </dd>
                </div>
            ))}
        </dl>
    )
}

async function loadPeriodTransactions(period, periodKey) {
    const collected = []
    while (true) {
        const { data } = await axios.get('/api/investec/transactions', {
            params: { from_date: period.from_date, to_date: period.to_date, period_key: periodKey, limit: 500, offset: collected.length },
        })
        const page = Array.isArray(data) ? data : data?.transactions || []
        collected.push(...page)
        if (page.length < 500 || collected.length >= (data?.count ?? 0)) return collected
    }
}

export default function BudgetAnalysis() {
    const { blurSensitiveValues } = useAuth()
    const [loading, setLoading] = useState(true)
    const [figures, setFigures] = useState(null)
    const [plan, setPlan] = useState(null)
    const [transactions, setTransactions] = useState([])
    const [accounts, setAccounts] = useState([])
    const [safeToSpend, setSafeToSpend] = useState(null)
    const [error, setError] = useState('')
    const [selectedMonth, setSelectedMonth] = useState(null)
    const [currentPeriodKey, setCurrentPeriodKey] = useState(null)
    const [expandedRow, setExpandedRow] = useState(null)
    const [openTransaction, setOpenTransaction] = useState(null)
    const [exporting, setExporting] = useState(false)
    const latestRequest = useRef(0)

    const goToCurrentPeriod = useCallback(async () => {
        let key
        try {
            const { data } = await axios.get('/api/budget/period/current')
            key = monthKeyFromParts(data.end_year, data.end_month)
        } catch {
            const now = new Date()
            key = monthKeyFromParts(now.getFullYear(), now.getMonth() + 1)
        }
        setCurrentPeriodKey(key)
        setSelectedMonth(key)
    }, [])

    const loadFigures = useCallback(async (periodKey) => {
        const request = ++latestRequest.current
        const [year, month] = periodKey.split('-').map(Number)
        try {
            const [comparison, planResponse] = await Promise.all([
                axios.get('/api/budget/comparison', { params: { year, month } }),
                axios.get('/api/budget/default_user', { params: { year, month } }),
            ])
            const next = comparison.data
            // A saved period has no live rows or safe to spend to show.
            const [rows, safe, accountList] = await Promise.all([
                next.frozen ? [] : loadPeriodTransactions(next.period, periodKey),
                next.is_current ? axios.get('/api/budget/safe-to-spend').then((res) => res.data) : null,
                next.frozen ? [] : axios.get('/api/investec/accounts').then((res) => res.data).catch(() => []),
            ])
            // Ignore a slow answer for a period the user has already left.
            if (request !== latestRequest.current) return
            setFigures(next)
            setPlan(planResponse.data)
            setTransactions(rows)
            setSafeToSpend(safe)
            setAccounts(Array.isArray(accountList) ? accountList : [])
            setError('')
        } catch (err) {
            if (request !== latestRequest.current) return
            setFigures(null)
            setError(err.response?.data?.detail || 'Could not load budget analysis. Try again.')
        } finally {
            if (request === latestRequest.current) setLoading(false)
        }
    }, [])

    useEffect(() => {
        goToCurrentPeriod()
    }, [goToCurrentPeriod])

    useEffect(() => {
        if (!selectedMonth) return
        setLoading(true)
        setExpandedRow(null)
        setOpenTransaction(null)
        loadFigures(selectedMonth)
    }, [selectedMonth, loadFigures])

    const showTransaction = async (id) => {
        try {
            const { data } = await axios.get(`/api/investec/transactions/${id}`)
            setOpenTransaction(data)
        } catch (err) {
            setError(err.response?.data?.detail || 'Could not open that transaction. Try again.')
        }
    }

    const handleTransactionUpdated = async () => {
        await Promise.all([showTransaction(openTransaction.id), loadFigures(selectedMonth)])
    }

    const periodActions = selectedMonth ? (
        <PeriodSwitcher
            value={selectedMonth}
            isCurrent={selectedMonth === currentPeriodKey}
            onChange={setSelectedMonth}
            onCurrent={goToCurrentPeriod}
            periodRange={figures?.period}
            customDates={Boolean(figures?.period.custom)}
            onSaveDates={figures && !figures.frozen && !loading ? async (dates) => {
                const [year, month] = selectedMonth.split('-').map(Number)
                await axios.patch(`/api/budget/period/${year}/${month}/dates`, dates)
                await loadFigures(selectedMonth)
            } : null}
        />
    ) : null

    if (!selectedMonth || loading) {
        return <BankingLoading title="Budget analysis" message="Loading budget analysis…" actions={periodActions} />
    }

    const errorCard = error ? (
        <PaperCard className="flex items-center gap-2 p-4 text-[var(--paper-brick)]">
            <AlertTriangle className="h-5 w-5 shrink-0" aria-hidden="true" />
            <span role="alert">{error}</span>
        </PaperCard>
    ) : null

    if (!figures) {
        return (
            <div className="mx-auto max-w-[1080px] space-y-8">
                <BankingPageHeader title="Budget analysis" actions={periodActions} />
                {errorCard}
            </div>
        )
    }

    const transactionsById = new Map(transactions.map((txn) => [txn.id, txn]))
    const rowsByCategory = Object.fromEntries(figures.rows.map((row) => [row.category_key, row]))

    const breakdown = Object.entries(figures.spent_by_category)
        .filter(([, value]) => value > 0)
        .map(([key, value]) => ({ key, name: CATEGORY_LABELS[key] || key, value }))
        .sort((a, b) => b.value - a.value)
    const breakdownTotal = breakdown.reduce((sum, item) => sum + item.value, 0)
    const breakdownChart = breakdown.map((item, index) => ({
        ...item,
        percentage: breakdownTotal === 0 ? 0 : (item.value / breakdownTotal) * 100,
        color: item.key === 'uncategorized' ? 'var(--paper-brick)' : SPEND_BREAKDOWN_COLORS[index % SPEND_BREAKDOWN_COLORS.length],
    }))
    const uncategorizedShare = breakdownTotal > 0
        ? ((figures.spent_by_category.uncategorized || 0) / breakdownTotal) * 100
        : 0

    // Waiting card holds are only known for the current period.
    const waiting = safeToSpend?.waiting_for_cover ?? figures.waiting_for_cover
    const waitingTotal = safeToSpend?.waiting_for_cover_total ?? figures.waiting_for_cover_total

    const renderRow = (tier) => (row) => {
        const category = rowsByCategory[row.category_key]
        const spending = (category?.transaction_ids || []).map((id) => transactionsById.get(id)).filter(Boolean)
        const rowKey = `${tier}-${row.category_key}`
        const isExpanded = expandedRow === rowKey
        const shared = category?.tier === 'mixed'
        return (
            <Fragment key={rowKey}>
                <tr className="align-top">
                    <td className="w-10 px-2 py-3.5">
                        {spending.length > 0 ? (
                            <button
                                type="button"
                                className="inline-flex min-h-[40px] min-w-[40px] cursor-pointer items-center justify-center rounded-md text-[var(--paper-muted)] transition-colors hover:bg-[var(--paper-canvas)] hover:text-[var(--paper-ink)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--paper-accent)]/40"
                                aria-expanded={isExpanded}
                                aria-label={`${isExpanded ? 'Collapse' : 'Expand'} ${row.label}`}
                                onClick={() => setExpandedRow(isExpanded ? null : rowKey)}
                            >
                                {isExpanded
                                    ? <ChevronDown className="h-4 w-4" aria-hidden="true" />
                                    : <ChevronRight className="h-4 w-4" aria-hidden="true" />}
                            </button>
                        ) : null}
                    </td>
                    <td className="min-w-[11rem] px-4 py-3.5">
                        <p className="text-sm font-medium text-[var(--paper-ink)]">{row.label}</p>
                        {shared ? (
                            <p className="text-xs text-[var(--paper-muted)]">
                                {figures.frozen ? 'Fixed and disposable' : 'Shared between fixed and disposable'}
                            </p>
                        ) : null}
                        <PaceBar budgeted={row.budgeted} actual={row.actual} />
                    </td>
                    <td className="px-4 py-3.5 text-right text-sm tabular-nums text-[var(--paper-muted)]">
                        <BlurredValue>{formatCurrency(row.budgeted)}</BlurredValue>
                    </td>
                    <td className="px-4 py-3.5 text-right text-sm font-semibold tabular-nums text-[var(--paper-ink)]">
                        <BlurredValue>{formatCurrency(row.actual)}</BlurredValue>
                    </td>
                    <td className={`px-4 py-3.5 text-right text-sm font-semibold tabular-nums ${paperMoneyTone(row.remaining)}`}>
                        <BlurredValue>{formatCurrency(row.remaining)}</BlurredValue>
                    </td>
                </tr>
                {isExpanded ? (
                    <tr className="bg-[var(--paper-canvas)]/40">
                        <td colSpan={5} className="px-4 py-3 sm:px-6">
                            <ul className={`max-h-64 overflow-y-auto border-l-2 border-[var(--paper-line)] ${paperDivider}`}>
                                {spending.map((txn) => {
                                    const gross = Math.abs(Number(txn.amount) || 0)
                                    const covered = gross - Number(txn.uncovered_amount ?? gross)
                                    return (
                                        <li key={txn.id}>
                                            <button type="button" className={`${rowButton} px-4 py-2`} onClick={() => showTransaction(txn.id)}>
                                                <span className="min-w-0">
                                                    <span className="block truncate text-sm text-[var(--paper-ink)]">{txn.description || '—'}</span>
                                                    <span className="block text-xs text-[var(--paper-muted)]">
                                                        {formatTxnDate(txn.transaction_date)}
                                                        {txn.splits?.length ? ' · Split' : ''}
                                                        {covered > 0.005 ? <>{' · '}<BlurredValue>{formatCurrency(covered)}</BlurredValue> covered</> : null}
                                                    </span>
                                                </span>
                                                <BlurredValue className={`shrink-0 text-sm text-[var(--paper-ink)] ${paperMoney}`}>
                                                    {formatCurrency(gross)}
                                                </BlurredValue>
                                            </button>
                                        </li>
                                    )
                                })}
                            </ul>
                        </td>
                    </tr>
                ) : null}
            </Fragment>
        )
    }

    return (
        <div className="mx-auto max-w-[1080px] space-y-8">
            <BankingPageHeader
                title="Budget analysis"
                description={[
                    `${formatPeriodRange(figures.period.from_date, figures.period.to_date)}.`,
                    figures.frozen ? '' : budgetPlanStatus(plan, { includeSaved: false }),
                ].filter(Boolean).join(' ')}
                actions={
                    <>
                        {periodActions}
                        <button type="button" onClick={() => setExporting(true)} className={paperBtnGhost}>
                            <Download className="h-4 w-4" aria-hidden="true" />
                            Export PDF
                        </button>
                    </>
                }
            />

            {errorCard}

            {figures.frozen ? (
                <PaperCard className="flex items-start gap-3 p-5 sm:p-6">
                    <Lock className="mt-0.5 h-4 w-4 shrink-0 text-[var(--paper-muted)]" aria-hidden="true" />
                    <div>
                        <p className="text-sm font-medium text-[var(--paper-ink)]">Saved period</p>
                        <p className="mt-1 text-sm leading-relaxed text-[var(--paper-muted)]">
                            These figures were saved before the budget rules changed on 20 December 2026, so later edits don't affect them.
                            Spent is before refunds and covers. Fixed, disposable and category figures are after them, so they don't add up to it.
                        </p>
                    </div>
                </PaperCard>
            ) : null}

            <AccountTypePrompt names={figures.accounts_without_type?.map((account) => account.account_name)} />

            {uncategorizedShare >= 25 && !figures.frozen ? (
                <PaperCard className="flex flex-col gap-3 p-5 sm:flex-row sm:items-center sm:justify-between sm:p-6">
                    <div>
                        <p className="text-sm font-medium text-[var(--paper-ink)]">
                            {formatPercent(uncategorizedShare, { minimumFractionDigits: 0, maximumFractionDigits: 0 })} of spending is uncategorized
                        </p>
                        <p className="mt-1 text-sm leading-relaxed text-[var(--paper-muted)]">
                            Set categories on Transactions, or add Rules, to compare this spending with your budget.
                        </p>
                    </div>
                    <div className="flex flex-wrap gap-2">
                        <Link to="/investec/transactions" className={paperBtnGhost}>Transactions</Link>
                        <Link to="/investec/rules" className={paperBtnGhost}>Rules</Link>
                    </div>
                </PaperCard>
            ) : null}

            {safeToSpend ? (
                <section aria-label="Safe to spend">
                    <PaperCard>
                        <div className="grid grid-cols-1 divide-y divide-[var(--paper-line)] sm:grid-cols-2 lg:grid-cols-4 lg:divide-x lg:divide-y-0">
                            <Figure
                                label="Safe to spend"
                                value={safeToSpend.budget_available ? formatCurrency(safeToSpend.safe_to_spend) : 'No budget yet'}
                                toneClass={safeToSpend.safe_to_spend < 0 ? paperMoneyTone(-1) : undefined}
                                tip="Disposable budget plus extra money in, minus disposable spending and pending card holds. Your bank balance and overdraft are never used."
                            />
                            <Figure
                                label="Pending holds"
                                value={formatCurrency(safeToSpend.pending_disposable_spend)}
                                tip="Disposable card purchases that haven't posted yet. Holds waiting to be covered are left out."
                            />
                            <Figure
                                label="Fixed still to pay"
                                value={formatCurrency(safeToSpend.upcoming_committed_unpaid)}
                                tip="Fixed budget not spent yet. For information only."
                            />
                            <Figure label="Days left" align="end" value={safeToSpend.days_left_in_period} tip="Days left in this budget period." />
                        </div>
                    </PaperCard>
                </section>
            ) : null}

            <section aria-label="Budget figures">
                <p className={sectionTitle}>This period</p>
                <PaperCard>
                    <div className="grid grid-cols-1 divide-y divide-[var(--paper-line)] sm:grid-cols-2 lg:grid-cols-4 lg:divide-x lg:divide-y-0">
                        {HEADLINES.map(([key, label, field, tip], index) => (
                            <Figure
                                key={key}
                                label={label}
                                value={formatCurrency(figures[key])}
                                href={key === 'budget' ? '/budget' : undefined}
                                align={index % 2 ? 'end' : 'start'}
                                toneClass={key === 'left_to_spend' && figures[key] < 0 ? paperMoneyTone(-1) : undefined}
                                tip={tip}
                            >
                                {figures.frozen && key === 'extra_money_in' ? null : <TierLine figures={figures} field={field} />}
                            </Figure>
                        ))}
                    </div>
                </PaperCard>
            </section>

            {waiting.length > 0 ? (
                <PaperCard>
                    <div className="flex items-center justify-between gap-3 border-b border-[var(--paper-line)] px-5 py-4 sm:px-6">
                        <div className="flex items-center gap-0.5">
                            <h2 className="text-lg font-semibold text-[var(--paper-ink)]">Waiting to be covered</h2>
                            <InfoTip label="About waiting to be covered">
                                Purchases you expect to be paid back. They stay out of Spent until they are covered or you clear the marker.
                            </InfoTip>
                        </div>
                        <BlurredValue className={`text-sm text-[var(--paper-ink)] ${paperMoney}`}>{formatCurrency(waitingTotal)}</BlurredValue>
                    </div>
                    <ul className={paperDivider}>
                        {waiting.map((item) => (
                            <li key={item.id}>
                                <button type="button" className={`${rowButton} px-5 py-3 sm:px-6`} onClick={() => showTransaction(item.id)}>
                                    <span className="min-w-0">
                                        <span className="block truncate text-sm font-medium text-[var(--paper-ink)]">{item.description || '—'}</span>
                                        <span className="block text-xs text-[var(--paper-muted)]">
                                            {[formatTxnDate(item.date), item.status === 'PENDING' ? 'Pending' : '', item.note].filter(Boolean).join(' · ')}
                                        </span>
                                    </span>
                                    <span className="shrink-0 text-right">
                                        <BlurredValue className={`block text-sm text-[var(--paper-ink)] ${paperMoney}`}>
                                            {formatCurrency(item.uncovered_amount)} left
                                        </BlurredValue>
                                        <BlurredValue className="block text-xs text-[var(--paper-muted)]">
                                            {formatCurrency(item.covered_amount)} of {formatCurrency(item.amount)} covered
                                        </BlurredValue>
                                    </span>
                                </button>
                            </li>
                        ))}
                    </ul>
                </PaperCard>
            ) : null}

            <PaperCard className="overflow-hidden">
                <div className="flex items-center gap-0.5 border-b border-[var(--paper-line)] px-5 py-4 sm:px-6">
                    <h2 className="text-lg font-semibold text-[var(--paper-ink)]">Categories</h2>
                    <InfoTip label="About categories">
                        Every category with a budget or spending. The top bar is the budget and the lower bar is spent, after covers.
                    </InfoTip>
                </div>
                {figures.rows.length === 0 ? (
                    <p className="px-5 py-10 text-sm text-[var(--paper-muted)] sm:px-6">
                        Nothing budgeted or spent in this period. <Link to="/budget" className="underline">Set up your budget</Link>.
                    </p>
                ) : (
                    <div className="overflow-x-auto">
                        <table className="w-full min-w-[36rem]">
                            <thead>
                                <tr className="border-b border-[var(--paper-line)]">
                                    <th className="w-10 px-2 py-3"><span className="sr-only">Show transactions</span></th>
                                    <th className={`${columnTitle} text-left`}>Category</th>
                                    <th className={`${columnTitle} text-right`}>Budgeted</th>
                                    <th className={`${columnTitle} text-right`}>Spent</th>
                                    <th className={`${columnTitle} text-right`}>Left</th>
                                </tr>
                            </thead>
                            {[['disposable', 'Disposable'], ['fixed', 'Fixed']].map(([tier, label]) => (
                                figures.tiers[tier].rows.length > 0 ? (
                                    <tbody key={tier} className={paperDivider}>
                                        <tr>
                                            <th scope="rowgroup" colSpan={5} className={`${columnTitle} bg-[var(--paper-canvas)] text-left`}>{label}</th>
                                        </tr>
                                        {figures.tiers[tier].rows.map(renderRow(tier))}
                                    </tbody>
                                ) : null
                            ))}
                        </table>
                    </div>
                )}
            </PaperCard>

            <PaperCard className={`overflow-hidden p-5 sm:p-6 ${blurSensitiveValues ? 'blur-[5px] select-none' : ''}`}>
                <div className="flex items-center justify-between gap-3">
                    <div className="flex items-center gap-0.5">
                        <h2 className="text-lg font-semibold text-[var(--paper-ink)]">Spending breakdown</h2>
                        <InfoTip label="About spending breakdown">
                            {figures.frozen
                                ? 'How this period was saved: spending before refunds and covers.'
                                : 'Each category\'s share of Spent, after covers.'}
                        </InfoTip>
                    </div>
                    {breakdownTotal > 0 ? (
                        <BlurredValue className={`text-sm ${paperMoney} text-[var(--paper-ink)]`}>
                            {formatCurrency(breakdownTotal)}
                        </BlurredValue>
                    ) : null}
                </div>
                {breakdownChart.length > 0 ? (
                    <div className="mt-4" style={{ height: Math.max(240, breakdownChart.length * 52 + 40) }}>
                        <ResponsiveContainer width="100%" height="100%">
                            <BarChart
                                data={breakdownChart}
                                layout="vertical"
                                margin={{ top: 8, right: 72, left: 8, bottom: 8 }}
                                barCategoryGap="28%"
                            >
                                <CartesianGrid horizontal={false} stroke="var(--paper-line)" strokeDasharray="3 6" />
                                <XAxis
                                    type="number"
                                    axisLine={false}
                                    tickLine={false}
                                    tick={{ fill: 'var(--paper-muted)', fontSize: 12 }}
                                    tickFormatter={formatAxisRand}
                                />
                                <YAxis
                                    type="category"
                                    dataKey="name"
                                    width={128}
                                    interval={0}
                                    axisLine={false}
                                    tickLine={false}
                                    tick={<CategoryTick />}
                                />
                                <Tooltip
                                    content={<PaperChartTooltip />}
                                    cursor={{ fill: 'rgba(139,94,52,0.06)' }}
                                    wrapperStyle={{ outline: 'none' }}
                                />
                                <Bar dataKey="value" name="Spend" radius={[0, 6, 6, 0]} maxBarSize={22}>
                                    {breakdownChart.map((item) => (
                                        <Cell key={item.key} fill={item.color} />
                                    ))}
                                    <LabelList
                                        dataKey="percentage"
                                        position="right"
                                        formatter={(value) => {
                                            const n = Number(value) || 0
                                            if (n > 0 && n < 1) return '<1%'
                                            return `${Math.round(n)}%`
                                        }}
                                        style={{ fill: 'var(--paper-muted)', fontSize: 12 }}
                                    />
                                </Bar>
                            </BarChart>
                        </ResponsiveContainer>
                    </div>
                ) : (
                    <p className="mt-8 text-sm text-[var(--paper-muted)]">No spending data for this period.</p>
                )}
            </PaperCard>

            <PaperCard>
                <div className="border-b border-[var(--paper-line)] px-5 py-4 sm:px-6">
                    <div className="flex items-center gap-0.5">
                        <h2 className="text-lg font-semibold text-[var(--paper-ink)]">Money in and covers</h2>
                        <InfoTip label="About money in and covers">
                            What each credit covered, and how much was left as extra money in. Moves between your accounts only appear once you use them as a cover.
                        </InfoTip>
                    </div>
                    <p className="mt-2 text-sm text-[var(--paper-muted)]">
                        {figures.frozen ? 'Used from these credits: ' : 'Purchases covered this period: '}
                        <BlurredValue className={`text-[var(--paper-ink)] ${paperMoney}`}>{formatCurrency(figures.covers_total)}</BlurredValue>
                    </p>
                </div>
                {figures.credits.length === 0 ? (
                    <p className="px-5 py-8 text-sm text-[var(--paper-muted)] sm:px-6">
                        No refunds, repayments or other money in for this period.
                    </p>
                ) : (
                    <ul className={paperDivider}>
                        {figures.credits.map((credit) => {
                            const line = (
                                <>
                                    <span className="min-w-0">
                                        <span className="block truncate text-sm font-medium text-[var(--paper-ink)]">{credit.description || '—'}</span>
                                        <span className="block text-xs text-[var(--paper-muted)]">
                                            {formatTxnDate(credit.date)} · {CATEGORY_LABELS[credit.category || 'uncategorized'] || credit.category}
                                        </span>
                                    </span>
                                    <span className="shrink-0 text-right">
                                        <BlurredValue className={`block text-sm text-[var(--paper-ink)] ${paperMoney}`}>{formatCurrency(credit.amount)}</BlurredValue>
                                        <BlurredValue className="block text-xs text-[var(--paper-muted)]">
                                            {formatCurrency(credit.extra_money_in)} extra money in
                                        </BlurredValue>
                                    </span>
                                </>
                            )
                            return (
                                <li key={credit.id} className="py-1">
                                    {figures.frozen
                                        ? <div className="flex min-h-11 items-center justify-between gap-4 px-5 py-2 sm:px-6">{line}</div>
                                        : <button type="button" className={`${rowButton} px-5 py-2 sm:px-6`} onClick={() => showTransaction(credit.id)}>{line}</button>}
                                    {credit.expenses.length > 0 ? (
                                        <ul className="space-y-1 px-5 pb-3 sm:px-6" aria-label={`Covered by ${credit.description || 'this credit'}`}>
                                            {credit.expenses.map((expense) => (
                                                <li key={expense.link_id ?? expense.transaction_id} className="flex items-baseline justify-between gap-4 border-l-2 border-[var(--paper-line)] pl-3 text-sm">
                                                    <span className="min-w-0 truncate text-[var(--paper-muted)]">
                                                        {expense.description}
                                                        {expense.frozen && !figures.frozen ? ' · saved period' : ''}
                                                    </span>
                                                    <BlurredValue className="shrink-0 tabular-nums text-[var(--paper-ink)]">
                                                        {formatCurrency(expense.link_amount)} of {formatCurrency(expense.debit_total)}
                                                    </BlurredValue>
                                                </li>
                                            ))}
                                        </ul>
                                    ) : null}
                                </li>
                            )
                        })}
                    </ul>
                )}
            </PaperCard>

            <TransactionExportModal isOpen={exporting} onClose={() => setExporting(false)} initialPeriod={selectedMonth} />

            <TransactionDetailsModal
                isOpen={Boolean(openTransaction)}
                onClose={() => setOpenTransaction(null)}
                transaction={openTransaction}
                account={accounts.find((account) => account.id === openTransaction?.account_id)}
                primaryAccountId={accounts.find((account) => account.is_primary)?.id ?? null}
                onTransactionUpdated={handleTransactionUpdated}
                onOpenTransaction={showTransaction}
            />
        </div>
    )
}
