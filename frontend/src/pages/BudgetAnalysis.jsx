import { Fragment, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import axios from 'axios'
import { AlertTriangle, ChevronDown, ChevronRight, Info } from 'lucide-react'
import BlurredValue from '../components/BlurredValue'
import { useAuth } from '../context/AuthContext'
import { formatCurrency, formatPercent } from '../utils/numberFormatting'
import { Bar, BarChart, CartesianGrid, Cell, LabelList, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { CATEGORY_LABELS, EXPENSE_CATEGORIES } from '../utils/transactionCategories'
import { BankingLoading, BankingPageHeader } from '../components/BankingNav'
import { PeriodSwitcher, monthKeyFromParts } from '../components/PeriodSwitcher'
import { budgetPlanStatus } from '../utils/budgetPlanStatus'
import { buildBudgetAnalysis, debitsForCategory } from '../utils/budgetAnalysisSummary'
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

const CREDIT_KIND_LABELS = {
    refund: 'Refund',
    reimbursements: 'Reimbursement',
    transfers: 'Savings funding',
}

const CREDIT_STATUS_LABELS = {
    full: 'Full',
    partial: 'Partial',
    unlinked: 'Unlinked',
}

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
            <p className={`mt-3 text-3xl ${paperMoney} ${toneClass}`}>{value}</p>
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

function creditStatusClass(status) {
    if (status === 'full') return 'text-[var(--paper-olive)]'
    return 'text-[var(--paper-brick)]'
}

export default function BudgetAnalysis() {
    const { blurSensitiveValues } = useAuth()
    const [loading, setLoading] = useState(true)
    const [budget, setBudget] = useState(null)
    const [transactions, setTransactions] = useState([])
    const [error, setError] = useState('')
    const [periodRange, setPeriodRange] = useState(null)
    const [selectedMonth, setSelectedMonth] = useState(null)
    const [currentPeriodKey, setCurrentPeriodKey] = useState(null)
    const [expandedCategory, setExpandedCategory] = useState(null)
    const [expandedCreditId, setExpandedCreditId] = useState(null)
    const [showIdleCategories, setShowIdleCategories] = useState(false)
    const [safeToSpend, setSafeToSpend] = useState(null)
    const [customDates, setCustomDates] = useState(false)

    const rememberCurrentPeriod = (year, month) => {
        const key = monthKeyFromParts(year, month)
        setCurrentPeriodKey(key)
        return key
    }

    useEffect(() => {
        if (selectedMonth === null) {
            axios.get('/api/budget/period/current')
                .then((res) => {
                    setSelectedMonth(rememberCurrentPeriod(res.data.end_year, res.data.end_month))
                })
                .catch(() => {
                    const now = new Date()
                    setSelectedMonth(rememberCurrentPeriod(now.getFullYear(), now.getMonth() + 1))
                })
            return
        }
        setExpandedCategory(null)
        setExpandedCreditId(null)
        fetchData()
    }, [selectedMonth])

    const fetchData = async () => {
        setLoading(true)
        setError('')
        try {
            const [year, month] = selectedMonth.split('-').map(Number)
            const [budgetResponse, periodResponse] = await Promise.all([
                axios.get('/api/budget/default_user', { params: { year, month } }),
                axios.get(`/api/budget/period?year=${year}&month=${month}`),
            ])
            const { from_date: fromDate, to_date: toDate } = periodResponse.data
            const pageSize = 500
            let offset = 0
            let periodCount = null
            const collected = []
            while (true) {
                const txns = await axios.get('/api/investec/transactions', {
                    params: {
                        from_date: fromDate,
                        to_date: toDate,
                        limit: pageSize,
                        offset,
                        period_key: selectedMonth,
                    },
                })
                const page = Array.isArray(txns.data) ? txns.data : txns.data?.transactions || []
                collected.push(...page)
                periodCount = txns.data?.count ?? collected.length
                offset += page.length
                if (page.length < pageSize || offset >= periodCount) break
            }
            setBudget(budgetResponse.data)
            setPeriodRange({ from_date: fromDate, to_date: toDate })
            setCustomDates(Boolean(periodResponse.data?.custom))
            setTransactions(collected)
            try {
                const safeResponse = await axios.get('/api/budget/safe-to-spend')
                setSafeToSpend(safeResponse.data)
            } catch {
                setSafeToSpend(null)
            }
        } catch (err) {
            setError(err.response?.data?.detail || 'Failed to load data')
        } finally {
            setLoading(false)
        }
    }

    const handleCurrentMonth = async () => {
        try {
            const response = await axios.get('/api/budget/period/current')
            setSelectedMonth(rememberCurrentPeriod(response.data.end_year, response.data.end_month))
        } catch {
            const now = new Date()
            setSelectedMonth(rememberCurrentPeriod(now.getFullYear(), now.getMonth() + 1))
        }
    }

    const summary = buildBudgetAnalysis(budget, transactions)
    const usedPct = summary.available > 0 ? (summary.totalSpent / summary.available) * 100 : null
    const isOverspent = summary.remaining < 0
    const budgetUsedWidth = usedPct == null ? 0 : Math.min(100, usedPct)

    const comparisonData = EXPENSE_CATEGORIES.map((category) => ({
        category: CATEGORY_LABELS[category] || category,
        key: category,
        budgeted: summary.monthly[category] || 0,
        spent: summary.netByCategory[category] || 0,
        left: (summary.monthly[category] || 0) - (summary.netByCategory[category] || 0),
    }))

    const sortComparison = (a, b) => {
        const aOver = a.left < 0 ? 0 : 1
        const bOver = b.left < 0 ? 0 : 1
        if (aOver !== bOver) return aOver - bOver
        return b.spent - a.spent || b.budgeted - a.budgeted
    }

    const activeRows = comparisonData.filter((row) => row.budgeted > 0).sort(sortComparison)
    const idleRows = comparisonData.filter((row) => row.budgeted <= 0 && row.spent <= 0 && !(summary.grossByCategory[row.key] > 0))
    const visibleRows = showIdleCategories ? [...activeRows, ...idleRows] : activeRows

    const breakdown = Object.entries(summary.grossByCategory)
        .filter(([, value]) => value > 0)
        .map(([key, value]) => ({
            key,
            name: CATEGORY_LABELS[key] || key,
            value,
        }))
        .sort((a, b) => b.value - a.value)
    const breakdownTotal = breakdown.reduce((sum, item) => sum + item.value, 0)
    const breakdownChart = breakdown.map((item, index) => ({
        ...item,
        percentage: breakdownTotal === 0 ? 0 : (item.value / breakdownTotal) * 100,
        color: item.key === 'uncategorized'
            ? 'var(--paper-brick)'
            : SPEND_BREAKDOWN_COLORS[index % SPEND_BREAKDOWN_COLORS.length],
    }))

    const uncategorizedSpend = summary.grossByCategory.uncategorized || 0
    const uncategorizedShare = summary.totalSpent > 0 ? (uncategorizedSpend / summary.totalSpent) * 100 : 0

    const availableTip = [
        `Budgeted ${formatCurrency(summary.budgeted)}`,
        summary.refunds > 0 ? `refunds ${formatCurrency(summary.refunds)}` : null,
        summary.reimbursements > 0 ? `reimbursements ${formatCurrency(summary.reimbursements)}` : null,
        summary.savingsFunding > 0 ? `savings funding ${formatCurrency(summary.savingsFunding)}` : null,
    ].filter(Boolean).join(' + ')

    const periodActions = selectedMonth ? (
        <PeriodSwitcher
            value={selectedMonth}
            isCurrent={currentPeriodKey != null && selectedMonth === currentPeriodKey}
            onChange={setSelectedMonth}
            onCurrent={handleCurrentMonth}
            periodRange={periodRange}
            customDates={customDates}
            onSaveDates={async (dates) => {
                const [year, month] = selectedMonth.split('-').map(Number)
                await axios.patch(`/api/budget/period/${year}/${month}/dates`, dates)
                await fetchData()
            }}
        />
    ) : null

    if (selectedMonth === null || loading) {
        return (
            <BankingLoading
                title="Budget analysis"
                message="Loading budget analysis…"
                actions={periodActions}
            />
        )
    }

    const renderComparisonRow = (row) => {
        const categoryTxns = debitsForCategory(transactions, row.key)
        const hasTransactions = categoryTxns.length > 0
        const isExpanded = expandedCategory === row.key

        return (
            <Fragment key={row.key}>
                <tr className="align-top">
                    <td className="w-10 px-2 py-3.5">
                        {hasTransactions ? (
                            <button
                                type="button"
                                className="inline-flex min-h-[40px] min-w-[40px] cursor-pointer items-center justify-center rounded-md text-[var(--paper-muted)] transition-colors hover:bg-[var(--paper-canvas)] hover:text-[var(--paper-ink)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--paper-accent)]/40"
                                aria-expanded={isExpanded}
                                aria-label={`${isExpanded ? 'Collapse' : 'Expand'} ${row.category}`}
                                onClick={() => setExpandedCategory(isExpanded ? null : row.key)}
                            >
                                {isExpanded ? (
                                    <ChevronDown className="h-4 w-4" aria-hidden="true" />
                                ) : (
                                    <ChevronRight className="h-4 w-4" aria-hidden="true" />
                                )}
                            </button>
                        ) : (
                            <span className="inline-block w-10" />
                        )}
                    </td>
                    <td className="min-w-[11rem] px-4 py-3.5">
                        <p className="text-sm font-medium text-[var(--paper-ink)]">{row.category}</p>
                        <PaceBar budgeted={row.budgeted} actual={row.spent} />
                    </td>
                    <td className="px-4 py-3.5 text-right text-sm tabular-nums text-[var(--paper-muted)]">
                        <BlurredValue>{formatCurrency(row.budgeted)}</BlurredValue>
                    </td>
                    <td className="px-4 py-3.5 text-right text-sm font-semibold tabular-nums text-[var(--paper-ink)]">
                        <BlurredValue>{formatCurrency(row.spent)}</BlurredValue>
                    </td>
                    <td className={`px-4 py-3.5 text-right text-sm font-semibold tabular-nums ${paperMoneyTone(row.left)}`}>
                        {row.left > 0 ? '+' : ''}
                        <BlurredValue>{formatCurrency(row.left)}</BlurredValue>
                    </td>
                </tr>
                {isExpanded && (
                    <tr className="bg-[var(--paper-canvas)]/40">
                        <td colSpan={5} className="px-4 py-3 sm:px-6">
                            <div className="border-l-2 border-[var(--paper-line)] pl-4 sm:pl-6">
                                <p className="mb-2 text-xs text-[var(--paper-muted)]">
                                    {categoryTxns.length} transaction{categoryTxns.length !== 1 ? 's' : ''}
                                </p>
                                <div className={`max-h-48 overflow-y-auto ${paperDivider}`}>
                                    {categoryTxns.map((txn) => {
                                        const links = txn.linked_credits || []
                                        const gross = Math.abs(Number(txn.amount) || 0)
                                        const linked = links.reduce((sum, link) => sum + (Number(link.link_amount) || 0), 0)
                                        const fullyCovered = links.length > 0 && linked + 0.009 >= gross
                                        return (
                                            <div
                                                key={txn.id}
                                                className="grid grid-cols-[5.5rem_1fr_auto] items-baseline gap-4 py-2.5"
                                            >
                                                <span className="shrink-0 text-xs tabular-nums text-[var(--paper-muted)]">
                                                    {formatTxnDate(txn.transaction_date)}
                                                </span>
                                                <span className="min-w-0 text-sm text-[var(--paper-ink)]">
                                                    <span className="block truncate" title={txn.description}>{txn.description || '—'}</span>
                                                    {links.length > 0 && (
                                                        <span className="mt-0.5 block text-xs text-[var(--paper-muted)]">
                                                            {links.map((link) => link.description || 'Credit').join(', ')}
                                                            {' · '}
                                                            <BlurredValue>{formatCurrency(linked)}</BlurredValue>
                                                            {' linked'}
                                                            {fullyCovered ? ' · Fully covered' : ''}
                                                        </span>
                                                    )}
                                                </span>
                                                <BlurredValue className={`shrink-0 text-sm tabular-nums text-[var(--paper-ink)] ${paperMoney}`}>
                                                    {formatCurrency(gross)}
                                                </BlurredValue>
                                            </div>
                                        )
                                    })}
                                </div>
                            </div>
                        </td>
                    </tr>
                )}
            </Fragment>
        )
    }

    return (
        <div className="mx-auto max-w-[1080px] space-y-8">
            <BankingPageHeader
                title="Budget analysis"
                description={
                    [
                        periodRange && budget?.budget_period_start_day !== 1
                            ? formatPeriodRange(periodRange.from_date, periodRange.to_date)
                            : '',
                        budgetPlanStatus(budget, { includeSaved: false }),
                    ].filter(Boolean).join(' ') || undefined
                }
                actions={periodActions}
            />

            {error && (
                <PaperCard className="flex items-center gap-2 p-4 text-[var(--paper-brick)]">
                    <AlertTriangle className="h-5 w-5 shrink-0" aria-hidden="true" />
                    <span>{error}</span>
                </PaperCard>
            )}

            {uncategorizedShare >= 25 && (
                <PaperCard className="flex flex-col gap-3 p-5 sm:flex-row sm:items-center sm:justify-between sm:p-6">
                    <div>
                        <p className="text-sm font-medium text-[var(--paper-ink)]">
                            {formatPercent(uncategorizedShare, { minimumFractionDigits: 0, maximumFractionDigits: 0 })} of spend is uncategorized
                        </p>
                        <p className="mt-1 text-sm leading-relaxed text-[var(--paper-muted)]">
                            Assign categories on Transactions or add Rules so analysis can compare spend to your budget pots.
                        </p>
                    </div>
                    <div className="flex flex-wrap gap-2">
                        <Link to="/investec/transactions" className={paperBtnGhost}>Transactions</Link>
                        <Link to="/investec/rules" className={paperBtnGhost}>Rules</Link>
                    </div>
                </PaperCard>
            )}

            <section>
                <p className="mb-2 text-xs font-medium uppercase tracking-[0.12em] text-[var(--paper-muted)]">Safe to spend</p>
                <PaperCard>
                    <div className="grid grid-cols-1 divide-y divide-[var(--paper-line)] md:grid-cols-3 md:divide-x md:divide-y-0">
                        <Figure
                            label="Safe to spend"
                            value={formatCurrency(safeToSpend?.safe_to_spend ?? summary.disposableRemaining)}
                            toneClass={(safeToSpend?.safe_to_spend ?? summary.disposableRemaining) < 0 ? paperMoneyTone(-1) : 'text-[var(--paper-ink)]'}
                            tip="Disposable budget minus posted and pending disposable spend. This figure never uses the Daily available balance or overdraft."
                        />
                        <Figure
                            label="Posted disposable"
                            value={formatCurrency(safeToSpend?.posted_disposable_spend ?? summary.disposableSpent)}
                            tip="Posted disposable spend after links, pass-throughs, GoalSave funding, and splits."
                        />
                        <Figure
                            label="Pending disposable"
                            align="end"
                            value={formatCurrency(safeToSpend?.pending_disposable_spend ?? 0)}
                            tip="Pending card charges still open this period. Dismissed or expired holds are left out."
                        />
                    </div>
                    <div className="grid grid-cols-1 divide-y divide-[var(--paper-line)] border-t border-[var(--paper-line)] md:grid-cols-3 md:divide-x md:divide-y-0">
                        <Figure
                            label="Disposable budget"
                            value={formatCurrency(safeToSpend?.disposable_budget ?? summary.disposableBudgeted)}
                            tip="Budget lines marked Disposable."
                        />
                        <Figure
                            label="Upcoming committed"
                            value={formatCurrency(safeToSpend?.upcoming_committed_unpaid ?? Math.max(0, summary.fixedBudgeted - summary.fixedSpent))}
                            tip="Fixed bills still unpaid this period. Shown separately from safe to spend."
                        />
                        <Figure
                            label="Days left"
                            align="end"
                            value={safeToSpend?.days_left_in_period ?? '—'}
                            tip="Days remaining in the current budget period."
                        />
                    </div>
                </PaperCard>
            </section>

            <section>
                <p className="mb-2 text-xs font-medium uppercase tracking-[0.12em] text-[var(--paper-muted)]">Disposable</p>
                <PaperCard>
                    <div className="grid grid-cols-1 divide-y divide-[var(--paper-line)] md:grid-cols-3 md:divide-x md:divide-y-0">
                        <Figure
                            label="Disposable remaining"
                            value={formatCurrency(summary.disposableRemaining)}
                            toneClass={summary.disposableRemaining < 0 ? paperMoneyTone(-1) : 'text-[var(--paper-ink)]'}
                            tip="Disposable budget minus net disposable spend after linked offsets."
                        />
                        <Figure
                            label="Disposable budget"
                            value={formatCurrency(summary.disposableBudgeted)}
                            tip="Budget lines marked Disposable."
                        />
                        <Figure
                            label="Disposable spent"
                            align="end"
                            value={formatCurrency(summary.disposableSpent)}
                            tip="Net spend in disposable categories, including uncategorised."
                        />
                    </div>
                </PaperCard>
            </section>

            <section>
                <p className="mb-2 text-xs font-medium uppercase tracking-[0.12em] text-[var(--paper-muted)]">Plan</p>
                <PaperCard>
                    <div className="grid grid-cols-1 divide-y divide-[var(--paper-line)] md:grid-cols-2 md:divide-x md:divide-y-0">
                        <Figure
                            label="Budgeted"
                            href="/budget"
                            value={formatCurrency(summary.budgeted)}
                            tip="Monthly pots for this period. Lines marked excluded on the Budget page are left out. Opens the Budget page."
                        />
                        <Figure
                            label="Spent in the budget"
                            align="end"
                            value={formatCurrency(summary.spentInBudget)}
                            tip="Net spend in those categories, after linked refunds, reimbursements, and savings transfers."
                        />
                    </div>
                </PaperCard>
            </section>

            <section>
                <p className="mb-2 text-xs font-medium uppercase tracking-[0.12em] text-[var(--paper-muted)]">Cash</p>
                <PaperCard>
                    <div className="grid grid-cols-1 divide-y divide-[var(--paper-line)] md:grid-cols-3 md:divide-x md:divide-y-0">
                        <Figure
                            label="Available"
                            value={formatCurrency(summary.available)}
                            tip={availableTip}
                        />
                        <Figure
                            label="Total spent"
                            value={formatCurrency(summary.totalSpent)}
                            tip="Gross expense debits, including uncategorised and unbudgeted spend, before linked credits are removed. Internal transfers and non-budgeted savings or loan moves are left out."
                        />
                        <Figure
                            label="Remaining"
                            align="end"
                            value={formatCurrency(summary.remaining)}
                            toneClass={isOverspent ? paperMoneyTone(-1) : 'text-[var(--paper-ink)]'}
                            tip={usedPct == null
                                ? 'Available minus total spent.'
                                : `Available minus total spent. ${formatPercent(usedPct, { minimumFractionDigits: 0, maximumFractionDigits: 0 })} of available money used.`}
                        >
                            {summary.available > 0 ? (
                                <div
                                    className="mt-4 h-1.5 overflow-hidden rounded-full bg-[var(--paper-line)]"
                                    role="img"
                                    aria-label={usedPct == null ? 'No budget available' : `${Math.round(usedPct)} percent of available money used`}
                                >
                                    <div
                                        className="h-full rounded-full"
                                        style={{
                                            width: `${budgetUsedWidth}%`,
                                            background: isOverspent ? 'var(--paper-brick)' : 'var(--paper-olive)',
                                        }}
                                    />
                                </div>
                            ) : null}
                        </Figure>
                    </div>
                    {summary.goalSaveFunded > 0 ? (
                        <p className="border-t border-[var(--paper-line)] px-5 py-3 text-sm text-[var(--paper-muted)] sm:px-6">
                            GoalSave funded{' '}
                            <BlurredValue className={`text-[var(--paper-ink)] ${paperMoney}`}>
                                {formatCurrency(summary.goalSaveFunded)}
                            </BlurredValue>
                            {' '}is kept out of refund and reimbursement totals.
                        </p>
                    ) : null}
                </PaperCard>
            </section>

            <PaperCard className="overflow-hidden">
                <div className="flex flex-col gap-3 border-b border-[var(--paper-line)] px-5 py-4 sm:flex-row sm:items-center sm:justify-between sm:px-6">
                    <div className="flex items-center gap-0.5">
                        <h2 className="text-lg font-semibold text-[var(--paper-ink)]">Monthly comparison</h2>
                        <InfoTip label="About monthly comparison">
                            Budgeted against net spend. The top bar is the pot and the lower bar is spent. Uncategorised and unbudgeted expenses are in Total spent and the breakdown, not in this table.
                        </InfoTip>
                    </div>
                    {idleRows.length > 0 ? (
                        <button
                            type="button"
                            className="inline-flex min-h-[40px] cursor-pointer items-center text-sm text-[var(--paper-muted)] transition-colors hover:text-[var(--paper-ink)]"
                            onClick={() => setShowIdleCategories((open) => !open)}
                        >
                            {showIdleCategories ? 'Hide unused categories' : `Show ${idleRows.length} unused`}
                        </button>
                    ) : null}
                </div>
                {visibleRows.length === 0 ? (
                    <p className="px-5 py-10 text-sm text-[var(--paper-muted)] sm:px-6">
                        No budgeted amounts in this period.
                    </p>
                ) : (
                    <div className="overflow-x-auto">
                        <table className="w-full min-w-[36rem]">
                            <thead>
                                <tr className="border-b border-[var(--paper-line)]">
                                    <th className="w-10 px-2 py-3" aria-label="Expand" />
                                    <th className="px-4 py-3 text-left text-xs font-medium uppercase tracking-[0.12em] text-[var(--paper-muted)]">
                                        Category
                                    </th>
                                    <th className="px-4 py-3 text-right text-xs font-medium uppercase tracking-[0.12em] text-[var(--paper-muted)]">
                                        Budgeted
                                    </th>
                                    <th className="px-4 py-3 text-right text-xs font-medium uppercase tracking-[0.12em] text-[var(--paper-muted)]">
                                        Spent
                                    </th>
                                    <th className="px-4 py-3 text-right text-xs font-medium uppercase tracking-[0.12em] text-[var(--paper-muted)]">
                                        Left
                                    </th>
                                </tr>
                            </thead>
                            <tbody className={paperDivider}>
                                {visibleRows.filter((row) => (summary.categoryTier?.[row.key] || 'disposable') !== 'fixed').map(renderComparisonRow)}
                                {visibleRows.some((row) => ['fixed', 'mixed'].includes(summary.categoryTier?.[row.key])) ? (
                                    <tr>
                                        <td colSpan={5} className="bg-[var(--paper-canvas)] px-4 py-2 text-xs font-medium uppercase tracking-[0.12em] text-[var(--paper-muted)]">
                                            Fixed / committed
                                        </td>
                                    </tr>
                                ) : null}
                                {visibleRows.filter((row) => ['fixed', 'mixed'].includes(summary.categoryTier?.[row.key])).map(renderComparisonRow)}
                            </tbody>
                        </table>
                    </div>
                )}
            </PaperCard>

            <PaperCard className={`overflow-hidden p-5 sm:p-6 ${blurSensitiveValues ? 'blur-[5px] select-none' : ''}`}>
                <div className="flex items-center justify-between gap-3">
                    <div className="flex items-center gap-0.5">
                        <h2 className="text-lg font-semibold text-[var(--paper-ink)]">Spending breakdown</h2>
                        <InfoTip label="About spending breakdown">
                            Share of total spent this period. Same expenses as the Total spent figure.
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
                        <h2 className="text-lg font-semibold text-[var(--paper-ink)]">Credits</h2>
                        <InfoTip label="About credits">
                            Refunds, reimbursements, and transfer credits you have linked to an expense. Unlinked transfers between accounts are left out. Open a credit to see the expenses it covers. Only the linked amount of a transfer is added to Available.
                        </InfoTip>
                    </div>
                    {summary.credits.length > 0 && (
                        <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-sm text-[var(--paper-muted)]">
                            <span>Received <BlurredValue className={`text-[var(--paper-ink)] ${paperMoney}`}>{formatCurrency(summary.creditsReceived)}</BlurredValue></span>
                            <span>Linked <BlurredValue className={`text-[var(--paper-ink)] ${paperMoney}`}>{formatCurrency(summary.linkedTotal)}</BlurredValue></span>
                            <span>Still open <BlurredValue className={`text-[var(--paper-ink)] ${paperMoney}`}>{formatCurrency(summary.creditsOpen)}</BlurredValue></span>
                        </div>
                    )}
                </div>
                {summary.credits.length === 0 ? (
                    <p className="px-5 py-8 text-sm text-[var(--paper-muted)] sm:px-6">
                        No refunds, reimbursements, or linked savings funding in this period.
                    </p>
                ) : summary.credits.map((credit) => {
                    const canExpand = credit.expenses.length > 0
                    const isOpen = expandedCreditId === credit.id
                    const panelId = `credit-links-${credit.id}`
                    const summaryLine = (
                        <>
                            <span className="min-w-0">
                                <span className="block truncate text-sm font-medium text-[var(--paper-ink)]">
                                    {credit.description}
                                </span>
                                <span className="block text-xs text-[var(--paper-muted)]">
                                    {formatTxnDate(credit.date)}
                                    {' · '}
                                    {CREDIT_KIND_LABELS[credit.kind]}
                                    {credit.status === 'partial' ? (
                                        <>
                                            {' · '}
                                            <BlurredValue>{formatCurrency(credit.stillOpen)}</BlurredValue>
                                            {' still open'}
                                        </>
                                    ) : null}
                                </span>
                            </span>
                            <span className="flex shrink-0 items-center gap-2.5">
                                <span className={`inline-flex min-h-[22px] items-center whitespace-nowrap rounded-full border border-[var(--paper-line)] bg-[var(--paper-canvas)] px-2 text-xs font-medium ${creditStatusClass(credit.status)}`}>
                                    {CREDIT_STATUS_LABELS[credit.status]}
                                </span>
                                <BlurredValue className={`text-sm ${paperMoney} text-[var(--paper-ink)]`}>
                                    {formatCurrency(credit.amount)}
                                </BlurredValue>
                            </span>
                        </>
                    )
                    return (
                        <article key={credit.id} className="border-b border-[var(--paper-line)] last:border-b-0">
                            {canExpand ? (
                                <button
                                    type="button"
                                    className="flex min-h-11 w-full cursor-pointer items-center gap-2 px-3 py-3 text-left transition-colors hover:bg-[var(--paper-canvas)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[var(--paper-accent)]/40 sm:px-4"
                                    aria-expanded={isOpen}
                                    aria-controls={panelId}
                                    onClick={() => setExpandedCreditId(isOpen ? null : credit.id)}
                                >
                                    {isOpen ? (
                                        <ChevronDown className="h-4 w-4 shrink-0 text-[var(--paper-muted)]" aria-hidden="true" />
                                    ) : (
                                        <ChevronRight className="h-4 w-4 shrink-0 text-[var(--paper-muted)]" aria-hidden="true" />
                                    )}
                                    <span className="flex min-w-0 flex-1 items-center justify-between gap-4">
                                        {summaryLine}
                                    </span>
                                </button>
                            ) : (
                                <div className="flex min-h-11 items-center gap-2 px-3 py-3 sm:px-4">
                                    <span className="inline-block w-4 shrink-0" aria-hidden="true" />
                                    <span className="flex min-w-0 flex-1 items-center justify-between gap-4">
                                        {summaryLine}
                                    </span>
                                </div>
                            )}
                            {canExpand && isOpen && (
                                <ul id={panelId} className="space-y-2 px-5 pb-4 sm:px-6 sm:pl-12">
                                    {credit.expenses.map((expense) => (
                                        <li key={expense.id} className="grid grid-cols-[minmax(0,1fr)_auto] gap-3 border-l-2 border-[var(--paper-line)] py-1 pl-3 text-sm">
                                            <div className="min-w-0">
                                                <p className="truncate text-[var(--paper-ink)]">
                                                    {expense.description}
                                                    {expense.category ? (
                                                        <span className="text-xs text-[var(--paper-muted)]">
                                                            {' · '}
                                                            {CATEGORY_LABELS[expense.category] || expense.category}
                                                        </span>
                                                    ) : null}
                                                </p>
                                                <p className="text-xs text-[var(--paper-muted)]">
                                                    {expense.fullyCovered
                                                        ? 'Fully covered'
                                                        : expense.stillOpen != null
                                                            ? <>
                                                                <BlurredValue>{formatCurrency(expense.stillOpen)}</BlurredValue>
                                                                {' still open'}
                                                              </>
                                                            : 'Linked from another period'}
                                                </p>
                                            </div>
                                            <BlurredValue className={`whitespace-nowrap text-sm ${paperMoney} text-[var(--paper-ink)]`}>
                                                {formatCurrency(expense.linkAmount)} of {formatCurrency(expense.debitTotal)}
                                            </BlurredValue>
                                        </li>
                                    ))}
                                </ul>
                            )}
                        </article>
                    )
                })}
            </PaperCard>
        </div>
    )
}
