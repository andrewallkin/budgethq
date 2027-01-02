import { useState, useEffect, useLayoutEffect, useRef } from 'react'
import { createPortal } from 'react-dom'
import axios from 'axios'
import { Trash2, BarChart2, ChevronDown, GripVertical, ArrowUp, ArrowDown } from 'lucide-react'
import { Link } from 'react-router-dom'
import { useAuth } from '../context/AuthContext'
import { formatCurrency, formatDateSafe, formatNumber, formatPercent } from '../utils/numberFormatting'
import BlurredValue from '../components/BlurredValue'
import { BUDGET_TRANSACTION_CATEGORIES, CATEGORY_LABELS, CATEGORY_COLORS } from '../utils/transactionCategories'
import { additionalIncomeTotal, cashEarnings, hasAdditionalIncome, payslipMonthLabel } from '../utils/payslipBudget'
import {
    AllocationRow,
    PAPER_BUDGET_COLORS,
    PaperCard,
    paperDivider,
    paperEyebrow,
    paperMoney,
    paperMoneyTone,
    paperTitle,
} from '../components/appUi'
import { PeriodSwitcher, monthKeyFromParts } from '../components/PeriodSwitcher'
import { budgetPlanStatus } from '../utils/budgetPlanStatus'
import { moveTo } from '../utils/budgetReorder'

const btnBase = 'inline-flex min-h-[40px] cursor-pointer items-center justify-center gap-2 rounded-md px-4 py-2 text-sm font-medium transition-colors duration-200'
const btnPrimary = `${btnBase} bg-[var(--paper-ink)] text-[var(--paper-card)] hover:opacity-90`
const fieldInput = 'min-h-[40px] w-full rounded-md border border-[var(--paper-line)] bg-[var(--paper-card)] px-3 py-2 text-sm text-[var(--paper-ink)] outline-none transition-colors focus:ring-2 focus:ring-[var(--paper-accent)]/20'

const sanitizeAmount = (value) => value.replace(/,/g, '').replace(/[^\d.]/g, '')

// Counter for temporary client-side keys on lines that have no saved id yet
// (addCategory). Stable keys keep input focus in place while rows move.
let unsavedLineKey = 0

const FOREIGN_ID_DETAILS = [
    "Budget line id does not belong to this period's plan",
    'Budget line id does not belong to this section',
]

const amountKeyDown = (onEnter) => (e) => {
    if (e.key === 'ArrowUp' || e.key === 'ArrowDown') e.preventDefault()
    if (e.key === 'Enter') onEnter?.(e)
}

export default function BudgetDashboard() {
    const { blurSensitiveValues } = useAuth()
    const [loading, setLoading] = useState(true)
    const [salary, setSalary] = useState(0)
    const [needs, setNeeds] = useState([])
    const [wants, setWants] = useState([])
    const [savings, setSavings] = useState([])

    const [latestPayslip, setLatestPayslip] = useState(null)
    const [salaryPayslipLabel, setSalaryPayslipLabel] = useState(null)
    const [salarySkippedAdditional, setSalarySkippedAdditional] = useState(false)
    const [activeTab, setActiveTab] = useState('needs')

    const [isSaving, setIsSaving] = useState(false)
    const [saveError, setSaveError] = useState('')
    const hasLoadedData = useRef(false)
    const [hasUserEdited, setHasUserEdited] = useState(false)
    const [selectedMonth, setSelectedMonth] = useState(null)
    const [currentPeriodKey, setCurrentPeriodKey] = useState(null)
    const [planMeta, setPlanMeta] = useState(null)

    // TFSA Portfolio data
    const [portfolioTotal, setPortfolioTotal] = useState(0)
    const [portfolioEtfCount, setPortfolioEtfCount] = useState(0)

    // Budget period (for non-calendar periods)
    const [currentPeriodLabel, setCurrentPeriodLabel] = useState(null)

    useEffect(() => {
        let cancelled = false
        axios.get('/api/budget/period/current')
            .then((res) => {
                if (cancelled) return
                const key = monthKeyFromParts(res.data.end_year, res.data.end_month)
                setCurrentPeriodKey(key)
                setSelectedMonth(key)
            })
            .catch(() => {
                if (cancelled) return
                const now = new Date()
                const key = monthKeyFromParts(now.getFullYear(), now.getMonth() + 1)
                setCurrentPeriodKey(key)
                setSelectedMonth(key)
            })
        return () => {
            cancelled = true
        }
    }, [])

    useEffect(() => {
        if (!selectedMonth) return
        fetchData(selectedMonth)
    }, [selectedMonth])

    // Fetch latest payslip data
    useEffect(() => {
        const fetchPayslip = async () => {
            try {
                const response = await axios.get('/api/payslip/latest')
                setLatestPayslip(response.data)
            } catch (err) {
                // No payslip available
                console.log('No payslip data available')
            }
        }
        fetchPayslip()
    }, [])

    // Auto-save - only after user has explicitly edited data
    useEffect(() => {
        if (!hasLoadedData.current) return
        if (!hasUserEdited) return
        if (loading) return
        if (planMeta?.editable === false) return

        const timer = setTimeout(() => {
            saveData()
        }, 1000)

        return () => clearTimeout(timer)
    }, [needs, wants, savings, loading, hasUserEdited, planMeta])

    const showPeriod = (key) => {
        hasLoadedData.current = false
        setHasUserEdited(false)
        setSaveError('')
        setSelectedMonth(key)
    }

    const fetchData = async (monthKey) => {
        setLoading(true)
        hasLoadedData.current = false
        setHasUserEdited(false)
        try {
            const [year, month] = monthKey.split('-').map(Number)
            const [budgetRes, portfolioRes, periodRes] = await Promise.all([
                axios.get('/api/budget/default_user', { params: { year, month } }),
                axios.get('/api/portfolio'),
                axios.get(`/api/budget/period?year=${year}&month=${month}`).catch(() => null)
            ])

            if (budgetRes.data && Object.keys(budgetRes.data).length > 0) {
                // Only set salary if it exists and is not null
                setSalary(budgetRes.data.salary ?? 0)
                setSalarySkippedAdditional(Boolean(budgetRes.data.salary_skipped_additional))
                setSalaryPayslipLabel(
                    payslipMonthLabel(
                        budgetRes.data.salary_payslip_year,
                        budgetRes.data.salary_payslip_month,
                        formatDateSafe,
                    )
                )
                setNeeds((budgetRes.data.needs || []).map(item => ({ ...item, transaction_category: item.transaction_category || 'uncategorized', excluded: item.excluded ?? false, allocation_tier: item.allocation_tier || 'disposable' })))
                setWants((budgetRes.data.wants || []).map(item => ({ ...item, transaction_category: item.transaction_category || 'uncategorized', excluded: item.excluded ?? false, allocation_tier: item.allocation_tier || 'disposable' })))
                setSavings((budgetRes.data.savings || []).map(item => ({ ...item, transaction_category: item.transaction_category || 'uncategorized', excluded: item.excluded ?? false, allocation_tier: item.allocation_tier || 'fixed' })))
                setPlanMeta({
                    plan_source: budgetRes.data.plan_source,
                    source_period_end_year: budgetRes.data.source_period_end_year,
                    source_period_end_month: budgetRes.data.source_period_end_month,
                    editable: budgetRes.data.editable !== false,
                    period_end_year: budgetRes.data.period_end_year,
                    period_end_month: budgetRes.data.period_end_month,
                })

                hasLoadedData.current = true
            } else {
                setPlanMeta(null)
                hasLoadedData.current = true
            }

            if (portfolioRes.data && Array.isArray(portfolioRes.data)) {
                const total = portfolioRes.data.reduce((sum, etf) => sum + (etf.Current_Value || 0), 0)
                setPortfolioTotal(total)
                setPortfolioEtfCount(portfolioRes.data.length)
            }

            // Show period label when using non-calendar period
            const startDay = budgetRes.data?.budget_period_start_day ?? 1
            if (startDay !== 1 && periodRes?.data?.from_date && periodRes?.data?.to_date) {
                const from = new Date(periodRes.data.from_date)
                const to = new Date(periodRes.data.to_date)
                const opts = { day: 'numeric', month: 'short', year: 'numeric' }
                setCurrentPeriodLabel(`${from.toLocaleDateString('en-ZA', opts)} – ${to.toLocaleDateString('en-ZA', opts)}`)
            } else {
                setCurrentPeriodLabel(null)
            }
        } catch (err) {
            console.error("Failed to fetch data", err)
            // Mark as loaded even on error to prevent infinite blocking
            hasLoadedData.current = true
        } finally {
            setLoading(false)
        }
    }


    const saveData = async () => {
        if (!selectedMonth || planMeta?.editable === false) return
        const [year, month] = selectedMonth.split('-').map(Number)
        // _key is a client-only React key; the API has no field for it.
        const buildPayload = () => ({
            salary,
            needs: needs.map(({ _key, ...item }) => item),
            wants: wants.map(({ _key, ...item }) => item),
            savings: savings.map(({ _key, ...item }) => item),
            period_end_year: year,
            period_end_month: month,
        })
        const stripIds = (payload) => ({
            ...payload,
            needs: payload.needs.map(({ id, ...item }) => item),
            wants: payload.wants.map(({ id, ...item }) => item),
            savings: payload.savings.map(({ id, ...item }) => item),
        })
        setIsSaving(true)
        setSaveError('')
        try {
            let res
            try {
                res = await axios.post('/api/budget/default_user', buildPayload())
            } catch (err) {
                const detail = err.response?.data?.detail || ''
                if (err.response?.status !== 400 || !FOREIGN_ID_DETAILS.includes(detail)) {
                    throw err
                }
                // The plan may have been created since this period was loaded
                // (for example through the external budget API), so the
                // inherited line ids no longer belong to this period's plan.
                // Retry once without ids: the content stays, the period's
                // plan gets fresh ids, which the response merges below.
                res = await axios.post('/api/budget/default_user', stripIds(buildPayload()))
            }
            // The response lists the saved lines in the order they were sent,
            // so ids can be merged back by index. Only id/position are
            // merged, so edits made while the save was in flight survive.
            const saved = res.data
            const mergeSaved = (current, savedItems) =>
                savedItems && savedItems.length === current.length
                    ? current.map((item, i) => ({ ...item, id: savedItems[i].id, position: savedItems[i].position }))
                    : current
            setNeeds((current) => mergeSaved(current, saved.needs))
            setWants((current) => mergeSaved(current, saved.wants))
            setSavings((current) => mergeSaved(current, saved.savings))
            setHasUserEdited(false)
            setPlanMeta((current) => ({
                ...(current || {}),
                plan_source: 'saved',
                source_period_end_year: null,
                source_period_end_month: null,
                editable: true,
                period_end_year: year,
                period_end_month: month,
            }))
        } catch (err) {
            console.error("Failed to save data", err)
            setSaveError(err.response?.data?.detail || 'Could not save this period')
        } finally {
            setIsSaving(false)
        }
    }

    const addCategory = (type, name, amount = 0, transactionCategory = 'uncategorized') => {
        if (planMeta?.editable === false) return
        setHasUserEdited(true)
        // Temporary client key until the next successful save returns a real
        // id, so reordering or deleting an unsaved line keeps its identity
        // (and input focus) instead of remounting by index.
        const newItem = { _key: `new-${++unsavedLineKey}`, name, amount, transaction_category: transactionCategory, excluded: false, allocation_tier: type === 'savings' ? 'fixed' : 'disposable' }
        if (type === 'needs') setNeeds([...needs, newItem])
        else if (type === 'wants') setWants([...wants, newItem])
        else setSavings([...savings, newItem])
    }

    const updateCategory = (type, index, field, value) => {
        if (planMeta?.editable === false) return
        setHasUserEdited(true)
        const list = type === 'needs' ? needs : type === 'wants' ? wants : savings
        const newList = [...list]
        newList[index][field] = field === 'amount' ? parseFloat(value) || 0 : field === 'excluded' ? Boolean(value) : value

        if (type === 'needs') setNeeds(newList)
        if (type === 'wants') setWants(newList)
        if (type === 'savings') setSavings(newList)
    }

    const removeCategory = (type, index) => {
        if (planMeta?.editable === false) return
        setHasUserEdited(true)
        const list = type === 'needs' ? needs : type === 'wants' ? wants : savings
        const newList = list.filter((_, i) => i !== index)

        if (type === 'needs') setNeeds(newList)
        if (type === 'wants') setWants(newList)
        if (type === 'savings') setSavings(newList)
    }

    const moveCategory = (type, fromIndex, toIndex) => {
        if (planMeta?.editable === false) return
        const list = type === 'needs' ? needs : type === 'wants' ? wants : savings
        const newList = moveTo(list, fromIndex, toIndex)
        if (newList === list) return
        setHasUserEdited(true)
        if (type === 'needs') setNeeds(newList)
        else if (type === 'wants') setWants(newList)
        else setSavings(newList)
    }

    // Calculations (excluded entries still count on dashboard; they are only excluded from Budget Analysis)
    const totalNeeds = needs.reduce((sum, item) => sum + item.amount, 0)
    const totalWants = wants.reduce((sum, item) => sum + item.amount, 0)
    const totalSavings = savings.reduce((sum, item) => sum + item.amount, 0)

    const netIncome = salary // salary is now already the net income
    const hasAdditional = hasAdditionalIncome(latestPayslip)
    const additionalIncome = additionalIncomeTotal(latestPayslip)
    const totalSpent = totalNeeds + totalWants + totalSavings
    const remaining = netIncome - totalSpent
    const allLines = [...needs, ...wants, ...savings]
    const fixedTotal = allLines
        .filter((item) => (item.allocation_tier || 'disposable') === 'fixed')
        .reduce((sum, item) => sum + (Number(item.amount) || 0), 0)
    const disposableTotal = allLines
        .filter((item) => (item.allocation_tier || 'disposable') !== 'fixed')
        .reduce((sum, item) => sum + (Number(item.amount) || 0), 0)
    const isOverBudget = remaining < 0

    // Percentage calculation helper
    const calculatePercentage = (amount, total = netIncome) => {
        if (total === 0) return 0
        return (amount / total) * 100
    }

    const selectedPeriodTitle = selectedMonth
        ? new Date(
              Number(selectedMonth.slice(0, 4)),
              Number(selectedMonth.slice(5, 7)) - 1,
              1,
          ).toLocaleDateString('en-ZA', { month: 'long', year: 'numeric' })
        : ''
    const periodTitle = currentPeriodLabel || selectedPeriodTitle
    const remainingPct = netIncome > 0 ? (remaining / netIncome) * 100 : 0
    const pct = (value) =>
        formatPercent(Math.abs(value), { minimumFractionDigits: 0, maximumFractionDigits: 0 })
    const incomeRows = latestPayslip
        ? [
              { label: 'Total earnings', value: formatCurrency(cashEarnings(latestPayslip)) },
              { label: 'Gross', value: formatCurrency(latestPayslip.gross_salary) },
              ...(hasAdditional
                  ? [{ label: 'Other earnings', value: formatCurrency(additionalIncome) }]
                  : []),
              { label: 'PAYE', value: formatCurrency(latestPayslip.paye) },
              { label: 'UIF', value: formatCurrency(latestPayslip.uif_employee_portion) },
          ]
        : []
    const allocatedRows = [
        { label: 'Needs', value: formatCurrency(totalNeeds) },
        { label: 'Wants', value: formatCurrency(totalWants) },
        { label: 'Savings', value: formatCurrency(totalSavings) },
    ]
    const remainingRows =
        netIncome > 0
            ? [
                  { label: 'Share', value: pct(remainingPct) },
                  { label: 'Of', value: 'Net income' },
                  {
                      label: 'Status',
                      value: isOverBudget ? 'Over budget' : remaining === 0 ? 'Fully allocated' : 'Still to allocate',
                  },
              ]
            : []
    const paidThisMonth =
        latestPayslip && Math.abs((latestPayslip.net_pay || 0) - netIncome) > 0.005
            ? latestPayslip.net_pay
            : null

    const allocation = [
        { name: 'Needs', amount: totalNeeds, color: PAPER_BUDGET_COLORS.Needs },
        { name: 'Wants', amount: totalWants, color: PAPER_BUDGET_COLORS.Wants },
        { name: 'Savings', amount: totalSavings, color: PAPER_BUDGET_COLORS.Savings },
        {
            name: isOverBudget ? 'Over budget' : 'Unallocated',
            amount: Math.abs(remaining),
            color: isOverBudget ? 'var(--paper-brick)' : PAPER_BUDGET_COLORS.Unallocated,
        },
    ]

    const planStatus = budgetPlanStatus(planMeta)
    const periodSwitcher = selectedMonth ? (
        <PeriodSwitcher
            value={selectedMonth}
            isCurrent={currentPeriodKey != null && selectedMonth === currentPeriodKey}
            onChange={showPeriod}
            onCurrent={() => currentPeriodKey && showPeriod(currentPeriodKey)}
        />
    ) : null

    if (!selectedMonth || loading) {
        return (
            <div className="mx-auto max-w-[1080px] space-y-8">
                <header className="flex flex-wrap items-end justify-between gap-4">
                    <div>
                        <h1 className={paperTitle}>Budget</h1>
                        <p className={`mt-1 ${paperEyebrow}`}>Loading…</p>
                    </div>
                    {periodSwitcher}
                </header>
            </div>
        )
    }

    return (
        <div className="mx-auto max-w-[1080px] space-y-8">
            <header className="flex flex-wrap items-end justify-between gap-4">
                <div>
                    <h1 className={paperTitle}>Budget</h1>
                    <p className={`mt-1 ${paperEyebrow}`}>
                        {periodTitle}
                        {latestPayslip?.company_name ? ` · ${latestPayslip.company_name}` : ''}
                        {latestPayslip?.title ? ` · ${latestPayslip.title}` : ''}
                    </p>
                    {planStatus ? (
                        <p className="mt-2 max-w-xl text-sm leading-relaxed text-[var(--paper-muted)]">{planStatus}</p>
                    ) : null}
                    {saveError ? (
                        <p className="mt-2 text-sm text-[var(--paper-brick)]" role="alert">{saveError}</p>
                    ) : null}
                </div>
                <div className="flex flex-wrap items-center gap-4 text-sm">
                    {periodSwitcher}
                    {isSaving ? (
                        <span className="text-xs text-[var(--paper-muted)]">Saving…</span>
                    ) : null}
                    <Link
                        to="/salary"
                        className="cursor-pointer text-[var(--paper-muted)] transition-colors hover:text-[var(--paper-ink)]"
                    >
                        Payslip
                    </Link>
                </div>
            </header>

            <PaperCard className="overflow-hidden">
                <div className="grid grid-cols-1 divide-y divide-[var(--paper-line)] md:grid-cols-3 md:divide-x md:divide-y-0">
                    <div className="flex flex-col p-5 sm:p-6">
                        <p className={paperEyebrow}>Net income</p>
                        <BlurredValue>
                            <p className={`mt-3 text-3xl text-[var(--paper-ink)] ${paperMoney}`}>
                                {formatCurrency(netIncome)}
                            </p>
                        </BlurredValue>
                        <SummaryMeta rows={incomeRows} />
                        {salarySkippedAdditional && salaryPayslipLabel ? (
                            <p className="mt-1 text-xs text-[var(--paper-muted)]">{salaryPayslipLabel}</p>
                        ) : null}
                    </div>
                    <div className="flex flex-col p-5 sm:p-6">
                        <p className={paperEyebrow}>Allocated</p>
                        <BlurredValue>
                            <p className={`mt-3 text-3xl text-[var(--paper-ink)] ${paperMoney}`}>
                                {formatCurrency(totalSpent)}
                            </p>
                        </BlurredValue>
                        <SummaryMeta rows={allocatedRows} />
                    </div>
                    <div className="flex flex-col p-5 sm:p-6">
                        <p className={paperEyebrow}>{isOverBudget ? 'Over budget' : 'Remaining'}</p>
                        <BlurredValue>
                            <p className={`mt-3 text-3xl ${paperMoney} ${isOverBudget ? paperMoneyTone(-1) : 'text-[var(--paper-ink)]'}`}>
                                {formatCurrency(Math.abs(remaining))}
                            </p>
                        </BlurredValue>
                        <SummaryMeta rows={remainingRows} />
                    </div>
                </div>
            </PaperCard>

            <PaperCard className="overflow-hidden">
                <div className="grid grid-cols-1 divide-y divide-[var(--paper-line)] md:grid-cols-2 md:divide-x md:divide-y-0">
                    <div className="flex flex-col p-5 sm:p-6">
                        <p className={paperEyebrow}>Fixed / committed</p>
                        <BlurredValue>
                            <p className={`mt-3 text-3xl text-[var(--paper-ink)] ${paperMoney}`}>
                                {formatCurrency(fixedTotal)}
                            </p>
                        </BlurredValue>
                    </div>
                    <div className="flex flex-col p-5 sm:p-6">
                        <p className={paperEyebrow}>Disposable budget</p>
                        <BlurredValue>
                            <p className={`mt-3 text-3xl text-[var(--paper-ink)] ${paperMoney}`}>
                                {formatCurrency(disposableTotal)}
                            </p>
                        </BlurredValue>
                    </div>
                </div>
            </PaperCard>

            {latestPayslip ? (
                <PaperCard className="p-5 sm:p-6">
                    <h2 className="text-lg font-semibold text-[var(--paper-ink)]">Income breakdown</h2>
                    <div className={`mt-2 ${paperDivider}`}>
                        <MetaRow
                            label="Total earnings"
                            tone={paperMoneyTone(1)}
                            value={<BlurredValue>{formatCurrency(cashEarnings(latestPayslip))}</BlurredValue>}
                        />
                        <MetaRow
                            label="Gross salary"
                            tone={paperMoneyTone(1)}
                            value={<BlurredValue>{formatCurrency(latestPayslip.gross_salary)}</BlurredValue>}
                        />
                        {hasAdditional ? (
                            <MetaRow
                                label="Other earnings"
                                tone={paperMoneyTone(1)}
                                value={<BlurredValue>{formatCurrency(additionalIncome)}</BlurredValue>}
                            />
                        ) : null}
                        <MetaRow
                            label="PAYE"
                            tone={paperMoneyTone(-1)}
                            value={<BlurredValue>{formatCurrency(latestPayslip.paye)}</BlurredValue>}
                        />
                        <MetaRow
                            label="UIF"
                            tone={paperMoneyTone(-1)}
                            value={<BlurredValue>{formatCurrency(latestPayslip.uif_employee_portion)}</BlurredValue>}
                        />
                        {paidThisMonth != null ? (
                            <MetaRow
                                label="Paid this month"
                                value={<BlurredValue>{formatCurrency(paidThisMonth)}</BlurredValue>}
                            />
                        ) : null}
                        <MetaRow
                            label="Net income"
                            hint={salarySkippedAdditional ? salaryPayslipLabel : null}
                            value={<BlurredValue>{formatCurrency(netIncome)}</BlurredValue>}
                        />
                    </div>
                </PaperCard>
            ) : null}

            {netIncome > 0 || totalSpent > 0 ? (
                <PaperCard className={`p-5 sm:p-6 ${blurSensitiveValues ? 'blur-[5px] select-none' : ''}`}>
                    <h2 className="text-lg font-semibold text-[var(--paper-ink)]">Budget split</h2>
                    <p className="mt-1 text-sm text-[var(--paper-muted)]">Share of net income</p>
                    <div className={`mt-2 ${paperDivider}`}>
                        {allocation.map((row) => (
                            <AllocationRow
                                key={row.name}
                                label={row.name}
                                amount={row.amount}
                                total={Math.max(netIncome, totalSpent)}
                                color={row.color}
                                hint={
                                    netIncome > 0
                                        ? formatPercent(calculatePercentage(row.amount), {
                                              minimumFractionDigits: 0,
                                              maximumFractionDigits: 0,
                                          })
                                        : null
                                }
                                display={<BlurredValue>{formatCurrency(row.amount)}</BlurredValue>}
                            />
                        ))}
                    </div>
                </PaperCard>
            ) : null}

            <PaperCard className="p-5 sm:p-6">
                <div className="flex gap-1 rounded-md bg-[var(--paper-canvas)] p-1">
                    {[
                        { id: 'needs', label: 'Needs', total: totalNeeds, color: PAPER_BUDGET_COLORS.Needs },
                        { id: 'wants', label: 'Wants', total: totalWants, color: PAPER_BUDGET_COLORS.Wants },
                        { id: 'savings', label: 'Savings', total: totalSavings, color: PAPER_BUDGET_COLORS.Savings },
                    ].map((tab) => (
                        <button
                            key={tab.id}
                            type="button"
                            onClick={() => setActiveTab(tab.id)}
                            className={`flex min-h-[48px] min-w-0 flex-1 cursor-pointer flex-col items-start justify-center rounded-md px-2 py-2 text-left transition-colors sm:px-4 ${
                                activeTab === tab.id
                                    ? 'bg-[var(--paper-card)] text-[var(--paper-ink)] shadow-sm'
                                    : 'text-[var(--paper-muted)] hover:text-[var(--paper-ink)]'
                            }`}
                        >
                            <span className="flex items-center gap-2 text-sm">
                                <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: tab.color }} />
                                {tab.label}
                            </span>
                            <span className={`mt-1 text-sm tabular-nums ${paperMoney}`}>
                                <BlurredValue>{formatCurrency(tab.total)}</BlurredValue>
                            </span>
                        </button>
                    ))}
                </div>
                <div className="mt-6">
                    <CategoryList
                        items={activeTab === 'needs' ? needs : activeTab === 'wants' ? wants : savings}
                        netIncome={netIncome}
                        readOnly={planMeta?.editable === false}
                        onAdd={(name, amount, transactionCategory) => addCategory(activeTab, name, amount, transactionCategory)}
                        onUpdate={(index, field, val) => updateCategory(activeTab, index, field, val)}
                        onRemove={(index) => removeCategory(activeTab, index)}
                        onMove={(fromIndex, toIndex) => moveCategory(activeTab, fromIndex, toIndex)}
                    />
                </div>
            </PaperCard>
        </div>
    )
}

function SummaryMeta({ rows }) {
    if (!rows.length) return null
    return (
        <div className="mt-2 space-y-0.5 text-sm text-[var(--paper-muted)]">
            {rows.map((row) => (
                <p key={row.label} className="flex justify-between gap-3">
                    <span>{row.label}</span>
                    <span className={`min-w-0 truncate text-right tabular-nums ${paperMoney}`}>{row.value}</span>
                </p>
            ))}
        </div>
    )
}

function MetaRow({ label, hint, value, tone }) {
    return (
        <div className="flex items-baseline justify-between gap-4 py-3">
            <div className="min-w-0">
                <p className="text-sm text-[var(--paper-muted)]">{label}</p>
                {hint ? <p className="mt-0.5 text-xs text-[var(--paper-muted)]">{hint}</p> : null}
            </div>
            <p className={`shrink-0 text-right text-sm font-medium tabular-nums ${tone || 'text-[var(--paper-ink)]'}`}>{value}</p>
        </div>
    )
}

const QUIET_MENU_GAP = 8
const QUIET_MENU_PAD = 12
const QUIET_MENU_MAX_HEIGHT = 256
const QUIET_MENU_MIN_WIDTH = 224

function placeQuietMenu(button, align) {
    const rect = button.getBoundingClientRect()
    const spaceBelow = window.innerHeight - rect.bottom - QUIET_MENU_GAP - QUIET_MENU_PAD
    const spaceAbove = rect.top - QUIET_MENU_GAP - QUIET_MENU_PAD
    const openUp = spaceBelow < QUIET_MENU_MAX_HEIGHT && spaceAbove > spaceBelow
    const room = Math.max(0, openUp ? spaceAbove : spaceBelow)
    const width = Math.min(
        Math.max(rect.width, QUIET_MENU_MIN_WIDTH),
        window.innerWidth - QUIET_MENU_PAD * 2,
    )
    const maxLeft = Math.max(QUIET_MENU_PAD, window.innerWidth - width - QUIET_MENU_PAD)
    const preferredLeft = align === 'right' ? rect.right - width : rect.left
    const left = Math.min(Math.max(QUIET_MENU_PAD, preferredLeft), maxLeft)

    if (openUp) {
        return {
            width,
            left,
            maxHeight: Math.min(QUIET_MENU_MAX_HEIGHT, room),
            top: 'auto',
            bottom: window.innerHeight - rect.top + QUIET_MENU_GAP,
        }
    }

    return {
        width,
        left,
        maxHeight: Math.min(QUIET_MENU_MAX_HEIGHT, room),
        top: rect.bottom + QUIET_MENU_GAP,
        bottom: 'auto',
    }
}

function QuietMenu({ value, options, labels, onChange, swatchFor, align = 'left', disabled = false }) {
    const [open, setOpen] = useState(false)
    const [placement, setPlacement] = useState(null)
    const ref = useRef(null)
    const buttonRef = useRef(null)
    const menuRef = useRef(null)

    useLayoutEffect(() => {
        if (!open) return undefined

        const place = () => {
            const button = buttonRef.current
            if (!button) return
            setPlacement(placeQuietMenu(button, align))
        }

        place()

        const onPointer = (event) => {
            if (ref.current?.contains(event.target) || menuRef.current?.contains(event.target)) return
            setOpen(false)
        }
        const onKey = (event) => {
            if (event.key === 'Escape') setOpen(false)
        }

        document.addEventListener('mousedown', onPointer)
        document.addEventListener('keydown', onKey)
        window.addEventListener('resize', place)
        window.addEventListener('scroll', place, true)
        return () => {
            document.removeEventListener('mousedown', onPointer)
            document.removeEventListener('keydown', onKey)
            window.removeEventListener('resize', place)
            window.removeEventListener('scroll', place, true)
        }
    }, [open, align])

    const swatch = swatchFor?.(value)

    return (
        <div className="relative w-[11rem] shrink-0" ref={ref}>
            <button
                ref={buttonRef}
                type="button"
                aria-haspopup="listbox"
                aria-expanded={open}
                disabled={disabled}
                onClick={() => {
                    if (!disabled) setOpen((current) => !current)
                }}
                className={`flex w-full items-center gap-1.5 text-left text-xs text-[var(--paper-muted)] transition-colors ${disabled ? 'cursor-default' : 'cursor-pointer hover:text-[var(--paper-ink)]'}`}
            >
                {swatch ? <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: swatch }} aria-hidden="true" /> : null}
                <span className="min-w-0 flex-1 truncate">{labels[value] || value}</span>
                <ChevronDown className={`h-3 w-3 shrink-0 transition-transform ${open ? 'rotate-180' : ''}`} aria-hidden="true" />
            </button>
            {open && placement
                ? createPortal(
                    <div
                        ref={menuRef}
                        role="listbox"
                        style={{
                            top: placement.top,
                            bottom: placement.bottom,
                            left: placement.left,
                            width: placement.width,
                            maxHeight: placement.maxHeight,
                        }}
                        className="fixed z-30 overflow-y-auto overscroll-contain rounded-md border border-[var(--paper-line)] bg-[var(--paper-card)] py-1 shadow-md"
                    >
                        {options.map((option) => (
                            <button
                                key={option}
                                type="button"
                                role="option"
                                aria-selected={option === value}
                                onClick={() => {
                                    onChange(option)
                                    setOpen(false)
                                }}
                                className={`flex w-full cursor-pointer items-center gap-2 px-3 py-2 text-left text-sm transition-colors hover:bg-[var(--paper-canvas)] ${
                                    option === value
                                        ? 'font-medium text-[var(--paper-ink)]'
                                        : 'text-[var(--paper-muted)]'
                                }`}
                            >
                                {swatchFor ? (
                                    <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: swatchFor(option) }} aria-hidden="true" />
                                ) : null}
                                {labels[option] || option}
                            </button>
                        ))}
                    </div>,
                    document.body,
                )
                : null}
        </div>
    )
}

const CategoryList = ({ items, netIncome, onAdd, onUpdate, onRemove, onMove, readOnly = false }) => {
    const [newName, setNewName] = useState('')
    const [newAmount, setNewAmount] = useState('')
    const [newTransactionCategory, setNewTransactionCategory] = useState('uncategorized')
    const [moveAnnouncement, setMoveAnnouncement] = useState('')
    const dragIndexRef = useRef(null)
    const [draggingIndex, setDraggingIndex] = useState(null)
    const [dragOverIndex, setDragOverIndex] = useState(null)

    const calculatePercentage = (amount) => {
        if (netIncome === 0) return 0
        return (amount / netIncome) * 100
    }

    const handleAdd = () => {
        if (newName.trim()) {
            onAdd(newName.trim(), parseFloat(newAmount) || 0, newTransactionCategory)
            setNewName('')
            setNewAmount('')
            setNewTransactionCategory('uncategorized')
        }
    }

    const announceMove = (item, toIndex) => {
        setMoveAnnouncement(`${item.name || 'Line'} moved to position ${toIndex + 1} of ${items.length}`)
    }

    const handleMove = (fromIndex, toIndex) => {
        if (!onMove) return
        if (fromIndex < 0 || fromIndex >= items.length) return
        if (toIndex < 0 || toIndex >= items.length || fromIndex === toIndex) return
        onMove(fromIndex, toIndex)
        // onMove's contract: the item ends up exactly at toIndex.
        announceMove(items[fromIndex], toIndex)
    }

    const handleMoveBy = (index, direction) => {
        handleMove(index, direction === 'up' ? index - 1 : index + 1)
    }

    const handleDragStart = (index) => {
        dragIndexRef.current = index
        setDraggingIndex(index)
    }

    const handleDragOver = (index) => {
        setDragOverIndex(index)
    }

    const handleDrop = (index) => {
        const fromIndex = dragIndexRef.current
        dragIndexRef.current = null
        setDragOverIndex(null)
        setDraggingIndex(null)
        if (fromIndex === null || fromIndex === index) return
        // Drop "before" the hovered row: when dragging downwards the hovered
        // index shifts one slot once the dragged row is removed.
        handleMove(fromIndex, index > fromIndex ? index - 1 : index)
    }

    const handleDragEnd = () => {
        dragIndexRef.current = null
        setDragOverIndex(null)
        setDraggingIndex(null)
    }

    // Row action icons (drag handle, exclude, move, delete) are revealed via
    // opacity classes only — never transition the opacity. Reordering moves
    // the row's DOM node, and Chromium can cancel a running opacity
    // transition mid-fade when its element is reparented, leaving the icons
    // stuck visible on rows that are no longer hovered. Colors can still
    // transition (transition-colors); opacity must snap.
    const renderCategoryItem = (item, index) => {
        const percentage = calculatePercentage(item.amount)
        const isExcluded = item.excluded ?? false
        // Dim the row being dragged, not the hovered drop target.
        const isDragSource = draggingIndex === index

        return (
            <div
                key={item.id ?? item._key ?? `new-${index}`}
                className={`group flex flex-wrap items-center gap-x-4 gap-y-2 py-3 sm:flex-nowrap ${isExcluded ? 'opacity-60' : ''} ${
                    isDragSource ? 'opacity-40' : ''
                }`}
                onDragOver={readOnly ? undefined : (e) => { e.preventDefault(); handleDragOver(index) }}
                onDrop={readOnly ? undefined : (e) => { e.preventDefault(); handleDrop(index) }}
            >
                {readOnly || !onMove ? null : (
                    <span
                        className="flex shrink-0 cursor-grab items-center text-[var(--paper-muted)] opacity-0 group-hover:opacity-100 focus-within:opacity-100"
                        title="Drag to reorder, or use the move buttons"
                    >
                        <button
                            type="button"
                            aria-label={`Reorder ${item.name} — drag, or press ArrowUp / ArrowDown`}
                            className="inline-flex min-h-[44px] min-w-[44px] cursor-grab items-center justify-center rounded-md p-1 outline-none focus-visible:ring-2 focus-visible:ring-[var(--paper-accent)]/40 lg:min-h-0 lg:min-w-0"
                            draggable
                            onDragStart={(e) => { e.dataTransfer.effectAllowed = 'move'; handleDragStart(index) }}
                            onDragEnd={handleDragEnd}
                            onKeyDown={(e) => {
                                if (e.key === 'ArrowUp') { e.preventDefault(); handleMoveBy(index, 'up') }
                                if (e.key === 'ArrowDown') { e.preventDefault(); handleMoveBy(index, 'down') }
                            }}
                        >
                            <GripVertical className="h-4 w-4" />
                        </button>
                    </span>
                )}
                <input
                    type="text"
                    value={item.name}
                    readOnly={readOnly}
                    onChange={(e) => onUpdate(index, 'name', e.target.value)}
                    className="min-w-0 flex-1 rounded-md border-none bg-transparent px-0 py-1 text-base font-medium text-[var(--paper-ink)] outline-none transition-all focus:ring-2 focus:ring-[var(--paper-accent)]/20 read-only:cursor-default lg:text-sm"
                />
                <QuietMenu
                    value={item.transaction_category || 'uncategorized'}
                    options={BUDGET_TRANSACTION_CATEGORIES}
                    labels={CATEGORY_LABELS}
                    swatchFor={(key) => CATEGORY_COLORS[key] || '#9ca3af'}
                    onChange={(next) => onUpdate(index, 'transaction_category', next)}
                    disabled={readOnly}
                />
                <QuietMenu
                    value={item.allocation_tier || 'disposable'}
                    options={['fixed', 'disposable']}
                    labels={{ fixed: 'Fixed', disposable: 'Disposable' }}
                    onChange={(next) => onUpdate(index, 'allocation_tier', next)}
                    disabled={readOnly}
                />
                <BlurredValue as="div" className="flex w-28 shrink-0 items-center justify-end gap-1">
                    <span className="text-sm tabular-nums text-[var(--paper-muted)]">R</span>
                    <input
                        type="text"
                        inputMode="decimal"
                        value={item.amount}
                        placeholder="0"
                        readOnly={readOnly}
                        onChange={(e) => onUpdate(index, 'amount', sanitizeAmount(e.target.value))}
                        onFocus={(e) => e.target.select()}
                        onKeyDown={amountKeyDown()}
                        className="w-full min-w-0 border-none bg-transparent py-1 text-right text-base tabular-nums text-[var(--paper-ink)] outline-none read-only:cursor-default lg:text-sm"
                    />
                </BlurredValue>
                <span className="w-8 shrink-0 text-right text-xs text-[var(--paper-muted)]">/mo</span>
                <span className="w-14 shrink-0 text-right text-xs text-[var(--paper-muted)]">
                    {isExcluded ? (
                        <span className="text-[var(--paper-accent)]" title="Not compared in Budget Analysis">Excl.</span>
                    ) : (
                        <BlurredValue>({formatNumber(percentage, { minimumFractionDigits: 1, maximumFractionDigits: 1 })}%)</BlurredValue>
                    )}
                </span>
                {readOnly ? null : (
                    <button
                        type="button"
                        onClick={() => onUpdate(index, 'excluded', !isExcluded)}
                        title="Exclude from Budget Analysis (transaction comparison)"
                        className={`inline-flex min-h-[44px] min-w-[44px] cursor-pointer items-center justify-center rounded-md p-2 text-[var(--paper-muted)] transition-colors sm:opacity-0 sm:group-hover:opacity-100 lg:min-h-0 lg:min-w-0 ${isExcluded ? 'text-[var(--paper-accent)]' : 'hover:text-[var(--paper-ink)]'}`}
                    >
                        <BarChart2 className="h-4 w-4" />
                    </button>
                )}
                {readOnly || !onMove ? null : (
                    <span className="flex shrink-0 items-center focus-within:opacity-100">
                        <button
                            type="button"
                            onClick={() => handleMoveBy(index, 'up')}
                            disabled={index === 0}
                            title={`Move ${item.name} up`}
                            aria-label={`Move ${item.name} up`}
                            className="inline-flex min-h-[44px] min-w-[44px] cursor-pointer items-center justify-center rounded-md p-2 text-[var(--paper-muted)] transition-colors hover:bg-[var(--paper-canvas)] hover:text-[var(--paper-ink)] disabled:cursor-default disabled:opacity-30 disabled:hover:bg-transparent disabled:hover:text-[var(--paper-muted)] sm:opacity-0 sm:group-hover:opacity-100 sm:focus-visible:opacity-100 sm:group-hover:disabled:opacity-40 lg:min-h-0 lg:min-w-0"
                        >
                            <ArrowUp className="h-4 w-4" />
                        </button>
                        <button
                            type="button"
                            onClick={() => handleMoveBy(index, 'down')}
                            disabled={index === items.length - 1}
                            title={`Move ${item.name} down`}
                            aria-label={`Move ${item.name} down`}
                            className="inline-flex min-h-[44px] min-w-[44px] cursor-pointer items-center justify-center rounded-md p-2 text-[var(--paper-muted)] transition-colors hover:bg-[var(--paper-canvas)] hover:text-[var(--paper-ink)] disabled:cursor-default disabled:opacity-30 disabled:hover:bg-transparent disabled:hover:text-[var(--paper-muted)] sm:opacity-0 sm:group-hover:opacity-100 sm:focus-visible:opacity-100 sm:group-hover:disabled:opacity-40 lg:min-h-0 lg:min-w-0"
                        >
                            <ArrowDown className="h-4 w-4" />
                        </button>
                    </span>
                )}
                {readOnly ? null : (
                    <button
                        type="button"
                        onClick={() => onRemove(index)}
                        className="inline-flex min-h-[44px] min-w-[44px] cursor-pointer items-center justify-center rounded-md p-2 text-[var(--paper-muted)] transition-colors hover:bg-[var(--paper-canvas)] hover:text-[var(--paper-brick)] sm:opacity-0 sm:group-hover:opacity-100 lg:min-h-0 lg:min-w-0"
                        aria-label="Delete item"
                    >
                        <Trash2 className="h-4 w-4" />
                    </button>
                )}
            </div>
        )
    }

    return (
        <div>
            <p className="sr-only" role="status" aria-live="polite">{moveAnnouncement}</p>
            <div className={paperDivider}>
                {items.map((item, index) => renderCategoryItem(item, index))}
                {items.length === 0 ? (
                    <p className="py-6 text-center text-sm text-[var(--paper-muted)]">No categories yet</p>
                ) : null}
            </div>
            {readOnly ? null : (
            <div className="flex flex-col gap-3 border-t border-[var(--paper-line)] pt-4 sm:flex-row sm:items-center">
                <input
                    type="text"
                    placeholder="Category name…"
                    value={newName}
                    onChange={(e) => setNewName(e.target.value)}
                    onKeyDown={(e) => e.key === 'Enter' && handleAdd()}
                    className={`${fieldInput} min-w-0 flex-1`}
                />
                <QuietMenu
                    value={newTransactionCategory}
                    options={BUDGET_TRANSACTION_CATEGORIES}
                    labels={CATEGORY_LABELS}
                    swatchFor={(key) => CATEGORY_COLORS[key] || '#9ca3af'}
                    onChange={setNewTransactionCategory}
                />
                <BlurredValue as="div" className="flex w-full items-center gap-1 sm:w-32">
                    <span className="text-sm tabular-nums text-[var(--paper-muted)]">R</span>
                    <input
                        type="text"
                        inputMode="decimal"
                        placeholder="0.00"
                        value={newAmount}
                        onChange={(e) => setNewAmount(sanitizeAmount(e.target.value))}
                        onKeyDown={amountKeyDown(() => handleAdd())}
                        onFocus={(e) => e.target.select()}
                        className="w-full border-none bg-transparent py-1 text-right text-base tabular-nums text-[var(--paper-ink)] outline-none lg:text-sm"
                    />
                </BlurredValue>
                <button type="button" onClick={handleAdd} className={btnPrimary}>
                    Add
                </button>
            </div>
            )}
        </div>
    )
}
