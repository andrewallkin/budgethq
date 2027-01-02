import { useState, useEffect, useCallback } from 'react'
import axios from 'axios'
import { RefreshCw, AlertTriangle, Plus, Trash2 } from 'lucide-react'
import { formatCurrency, formatDateSafe, formatDateTimeSafe } from '../utils/numberFormatting'
import {
    clearInvestecEmergencyCleared,
    withInvestecEmergencyOverlay,
} from '../utils/accountLocalMeta'
import { summarizeAccountBalances } from '../utils/accountBalances'
import {
    accountKindLabel,
    investecAccountKind,
    kindSetsUnderlyingType,
    manualAccountKind,
    patchFromInvestecKind,
    patchFromManualKind,
    statusMarksForInvestec,
    statusMarksForManual,
} from '../utils/accountTypes'
import AccountTypePrompt from '../components/AccountTypePrompt'
import BlurredValue from '../components/BlurredValue'
import AddManualAccountModal from '../components/AddManualAccountModal'
import AccountActionsMenu from '../components/AccountActionsMenu'
import AccountKindPickerModal from '../components/AccountKindPickerModal'
import SyncCheckWarning from '../components/SyncCheckWarning'
import { BankingLoading, BankingPageHeader } from '../components/BankingNav'
import ConfirmModal from '../components/ConfirmModal'
import SyncIntegrityPanel, { accountName } from '../components/SyncIntegrityPanel'
import { useAutoClearingMessage } from '../hooks/useAutoClearingMessage'
import {
    readDailySyncSummary,
    readDismissedSyncFingerprint,
    reconcileHasProblem,
    sastCalendarDay,
    syncProblemFingerprint,
    writeDailySyncSummary,
    writeDismissedSyncFingerprint,
} from '../utils/syncCheck'
import {
    PaperCard,
    paperDivider,
    paperEyebrow,
    paperMoney,
    paperMoneyTone,
} from '../components/appUi'

const btnBase =
    'inline-flex min-h-[40px] cursor-pointer items-center justify-center gap-2 rounded-md px-4 py-2 text-sm font-medium transition-colors duration-200 disabled:cursor-not-allowed disabled:opacity-50'
const btnPrimary = `${btnBase} bg-[var(--paper-ink)] text-[var(--paper-card)] hover:opacity-90`
const btnGhost = `${btnBase} border border-[var(--paper-line)] bg-[var(--paper-card)] text-[var(--paper-ink)] hover:bg-[var(--paper-canvas)]`
const fieldInput =
    'w-full rounded-md border border-[var(--paper-line)] bg-[var(--paper-card)] px-3 py-2 text-sm text-[var(--paper-ink)] outline-none transition-colors focus:ring-2 focus:ring-[var(--paper-accent)]/20'
const setTypeBtn =
    'mt-2 inline-flex min-h-[36px] cursor-pointer items-center rounded-md border border-[var(--paper-brick)] px-3 text-xs font-medium text-[var(--paper-brick)] transition-colors hover:bg-[var(--paper-canvas)]'

function StatusMarks({ marks }) {
    const visible = marks.filter(Boolean)
    if (visible.length === 0) return null
    return (
        <p className="mt-1 flex flex-wrap items-center gap-x-1.5 text-[10px] font-medium uppercase tracking-[0.12em] text-[var(--paper-muted)]">
            {visible.map((mark, i) => (
                <span key={mark.label} className="inline-flex items-center gap-1.5">
                    {i > 0 ? <span aria-hidden="true">·</span> : null}
                    <span className={mark.className}>{mark.label}</span>
                </span>
            ))}
        </p>
    )
}

function MetaFacts({ items }) {
    return (
        <dl className="mt-3 grid max-w-xl grid-cols-2 gap-x-8 gap-y-2 sm:grid-cols-3">
            {items.map((item) => (
                <div key={item.label} className="min-w-0">
                    <dt className="text-[11px] text-[var(--paper-muted)]">{item.label}</dt>
                    <dd className="mt-0.5 truncate text-sm tabular-nums text-[var(--paper-ink)]">{item.value}</dd>
                </div>
            ))}
        </dl>
    )
}

function shortDateTime(value) {
    if (!value) return '—'
    return formatDateTimeSafe(value, {
        day: 'numeric',
        month: 'short',
        hour: '2-digit',
        minute: '2-digit',
        hour12: false,
    })
}

export default function AccountsDashboard() {
    const [loading, setLoading] = useState(true)
    const [syncing, setSyncing] = useState(false)
    const [accounts, setAccounts] = useState([])
    const [manualAccounts, setManualAccounts] = useState([])
    const [showArchived, setShowArchived] = useState(false)
    const [error, setError] = useState('')
    const [success, setSuccess] = useAutoClearingMessage(8000)
    const [confirmDeactivateOpen, setConfirmDeactivateOpen] = useState(false)
    const [confirmDeleteManualOpen, setConfirmDeleteManualOpen] = useState(false)
    const [confirmPrimaryOpen, setConfirmPrimaryOpen] = useState(false)
    const [pendingInvestecAccountId, setPendingInvestecAccountId] = useState(null)
    const [pendingManualAccountId, setPendingManualAccountId] = useState(null)
    const [pendingPrimaryAccount, setPendingPrimaryAccount] = useState(null)
    const [addModalOpen, setAddModalOpen] = useState(false)
    const [editingBalanceId, setEditingBalanceId] = useState(null)
    const [editingBalanceValue, setEditingBalanceValue] = useState('')
    const [typeChange, setTypeChange] = useState(null)
    const [kindPicker, setKindPicker] = useState(null)
    const [syncSummary, setSyncSummary] = useState(() => readDailySyncSummary())
    const [dismissedSyncFingerprint, setDismissedSyncFingerprint] = useState(() => readDismissedSyncFingerprint())
    const [syncPanelExpanded, setSyncPanelExpanded] = useState(false)
    const [syncPresetAccountId, setSyncPresetAccountId] = useState('')
    const [syncPresetFromDate, setSyncPresetFromDate] = useState('')
    const [syncPresetToDate, setSyncPresetToDate] = useState('')

    useEffect(() => {
        fetchAllAccounts()
    }, [])

    const fetchAllAccounts = async () => {
        try {
            setError('')
            const [investecRes, manualRes] = await Promise.all([
                axios.get('/api/investec/accounts'),
                axios.get('/api/manual-accounts', { params: { include_archived: true } }),
            ])
            setAccounts(investecRes.data)
            setManualAccounts(manualRes.data)
        } catch (err) {
            setError(err.response?.data?.detail || 'Failed to load accounts')
        } finally {
            setLoading(false)
        }
    }

    const runDailyBackgroundSyncCheck = useCallback(async (activeAccounts) => {
        const day = sastCalendarDay()
        const stored = readDailySyncSummary()
        if (stored?.day === day) {
            setSyncSummary(stored)
            if (!stored.problems?.length) {
                writeDismissedSyncFingerprint(null)
                setDismissedSyncFingerprint(null)
            }
            return
        }
        let fromDate = ''
        let toDate = ''
        try {
            const { data } = await axios.get('/api/budget/period/current')
            fromDate = data.from_date
            toDate = data.to_date
        } catch {
            const end = new Date()
            const start = new Date()
            start.setDate(start.getDate() - 30)
            const iso = (d) => d.toISOString().slice(0, 10)
            fromDate = iso(start)
            toDate = iso(end)
        }
        const problems = []
        for (const account of activeAccounts) {
            try {
                const { data } = await axios.get('/api/investec/reconcile', {
                    params: { account_id: account.id, from_date: fromDate, to_date: toDate },
                })
                if (reconcileHasProblem(data)) {
                    problems.push({ id: account.id, name: accountName(account) })
                }
            } catch {
                /* failed request is not an out-of-sync result */
            }
        }
        const summary = { day, fromDate, toDate, problems }
        writeDailySyncSummary(summary)
        setSyncSummary(summary)
        if (!problems.length) {
            writeDismissedSyncFingerprint(null)
            setDismissedSyncFingerprint(null)
        }
    }, [])

    useEffect(() => {
        if (loading) return
        const active = accounts.filter((account) => account.is_active)
        if (active.length === 0) return
        runDailyBackgroundSyncCheck(active)
    }, [loading, accounts, runDailyBackgroundSyncCheck])

    const handleSyncCheckComplete = (summary) => {
        setSyncSummary(summary)
        writeDailySyncSummary(summary)
        const fp = syncProblemFingerprint(summary)
        if (!summary.problems?.length) {
            writeDismissedSyncFingerprint(null)
            setDismissedSyncFingerprint(null)
        } else if (dismissedSyncFingerprint && dismissedSyncFingerprint !== fp) {
            writeDismissedSyncFingerprint(null)
            setDismissedSyncFingerprint(null)
        }
    }

    const openSyncCheckForAccount = (accountId) => {
        setSyncPresetAccountId(String(accountId))
        setSyncPresetFromDate(syncSummary?.fromDate || '')
        setSyncPresetToDate(syncSummary?.toDate || '')
        setSyncPanelExpanded(true)
    }

    const handleSyncAll = async () => {
        setError('')
        setSuccess('')
        setSyncing(true)

        try {
            await axios.post('/api/investec/accounts/sync')
            setSuccess('All accounts synced successfully')
            await fetchAllAccounts()
        } catch (err) {
            setError(err.response?.data?.detail || 'Failed to sync accounts')
        } finally {
            setSyncing(false)
        }
    }

    const requestKindChange = (target, nextKind) => {
        const change = {
            url: target.url,
            name: target.name,
            kind: nextKind,
            payload: target.payloadFromKind(nextKind),
            label: accountKindLabel(nextKind).toLowerCase(),
        }
        setTypeChange(
            kindSetsUnderlyingType(target.currentType, nextKind) ? change : { ...change, skipConfirm: true },
        )
    }

    useEffect(() => {
        if (!typeChange?.skipConfirm) return
        const run = async () => {
            setError('')
            try {
                if (typeChange.url.includes('/investec/')) clearInvestecEmergencyCleared()
                await axios.patch(typeChange.url, typeChange.payload)
                setSuccess(`${typeChange.name} is now ${typeChange.label}`)
                await fetchAllAccounts()
            } catch (err) {
                setError(err.response?.data?.detail || 'Failed to change the account type')
            } finally {
                setTypeChange(null)
            }
        }
        run()
    }, [typeChange])

    const handleTypeConfirm = async () => {
        if (!typeChange || typeChange.skipConfirm) return
        setError('')
        try {
            if (typeChange.url.includes('/investec/')) clearInvestecEmergencyCleared()
            await axios.patch(typeChange.url, typeChange.payload)
            setSuccess(`${typeChange.name} is now ${typeChange.label}`)
            await fetchAllAccounts()
        } catch (err) {
            setError(err.response?.data?.detail || 'Failed to change the account type')
        }
    }

    const handleSetPrimaryConfirm = async () => {
        if (!pendingPrimaryAccount) return
        try {
            await axios.patch(`/api/investec/accounts/${pendingPrimaryAccount.id}`, { is_primary: true })
            setSuccess('Primary account updated')
            await fetchAllAccounts()
        } catch (err) {
            setError(err.response?.data?.detail || 'Failed to update account')
        } finally {
            setPendingPrimaryAccount(null)
            setConfirmPrimaryOpen(false)
        }
    }

    const handleDeactivateRequest = (accountId) => {
        setPendingInvestecAccountId(accountId)
        setConfirmDeactivateOpen(true)
    }

    const handleDeactivateConfirm = async () => {
        if (pendingInvestecAccountId == null) return
        const accountId = pendingInvestecAccountId
        setPendingInvestecAccountId(null)
        try {
            await axios.patch(`/api/investec/accounts/${accountId}`, { is_active: false })
            setSuccess('Account deactivated')
            await fetchAllAccounts()
        } catch (err) {
            setError(err.response?.data?.detail || 'Failed to deactivate account')
        }
    }

    const handleUpdateManualAccount = async (accountId, updates) => {
        try {
            await axios.patch(`/api/manual-accounts/${accountId}`, updates)
            setSuccess('Account updated')
            setEditingBalanceId(null)
            await fetchAllAccounts()
        } catch (err) {
            setError(err.response?.data?.detail || 'Failed to update account')
        }
    }

    const handleDeleteManualRequest = (accountId) => {
        setPendingManualAccountId(accountId)
        setConfirmDeleteManualOpen(true)
    }

    const handleDeleteManualConfirm = async () => {
        if (pendingManualAccountId == null) return
        const accountId = pendingManualAccountId
        setPendingManualAccountId(null)
        try {
            await axios.delete(`/api/manual-accounts/${accountId}`)
            setSuccess('Account deleted')
            await fetchAllAccounts()
        } catch (err) {
            setError(err.response?.data?.detail || 'Failed to delete account')
        }
    }

    const handleBalanceBlur = (accountId) => {
        const num = parseFloat(editingBalanceValue)
        if (!isNaN(num) && num >= 0) {
            handleUpdateManualAccount(accountId, { balance: num })
        }
        setEditingBalanceId(null)
        setEditingBalanceValue('')
    }

    const visibleInvestec = accounts
        .filter((a) => a.is_active)
        .map((account) => withInvestecEmergencyOverlay(account))

    const balances = summarizeAccountBalances(
        accounts,
        manualAccounts.filter((account) => !account.is_archived),
    )
    const lastSynced =
        accounts.length > 0
            ? accounts.reduce((latest, acc) => {
                  if (!acc.last_synced) return latest
                  const accDate = new Date(acc.last_synced)
                  return accDate > latest ? accDate : latest
              }, new Date(0))
            : null

    const sortedInvestecAccounts = [...visibleInvestec].sort((a, b) => {
        if (a.is_primary !== b.is_primary) return a.is_primary ? -1 : 1
        if (a.is_emergency_fund_account !== b.is_emergency_fund_account) return a.is_emergency_fund_account ? -1 : 1
        return a.id - b.id
    })

    if (loading) {
        return <BankingLoading title="Accounts" message="Loading accounts…" />
    }

    return (
        <div className="mx-auto max-w-[1080px] space-y-6">
            <BankingPageHeader
                title="Accounts"
                actions={
                    <>
                        <button
                            type="button"
                            onClick={handleSyncAll}
                            disabled={syncing || accounts.length === 0}
                            className={btnPrimary}
                        >
                            <RefreshCw className={`h-4 w-4 ${syncing ? 'animate-spin' : ''}`} />
                            {syncing ? 'Syncing...' : 'Sync all'}
                        </button>
                        <button type="button" onClick={() => setAddModalOpen(true)} className={btnGhost}>
                            <Plus className="h-4 w-4" />
                            Add manual account
                        </button>
                    </>
                }
            />

            {error && (
                <PaperCard role="alert" className="flex items-center gap-2 p-4 text-[var(--paper-brick)]">
                    <AlertTriangle className="h-5 w-5 shrink-0" />
                    <span>{error}</span>
                </PaperCard>
            )}

            {success && (
                <PaperCard role="status" className="p-4 text-[var(--paper-olive)]">{success}</PaperCard>
            )}

            <SyncCheckWarning
                summary={syncSummary}
                dismissedFingerprint={dismissedSyncFingerprint}
                onDismiss={(fp) => {
                    writeDismissedSyncFingerprint(fp)
                    setDismissedSyncFingerprint(fp)
                }}
                onViewCheck={openSyncCheckForAccount}
            />

            <AccountTypePrompt names={balances.withoutType} showLink={false} />

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <PaperCard className="p-5">
                    <p className={paperEyebrow}>Total cash</p>
                    <BlurredValue>
                        <p className={`mt-3 text-right text-2xl ${paperMoney} ${paperMoneyTone(balances.cashTotal)}`}>
                            {formatCurrency(balances.cashTotal)}
                        </p>
                    </BlurredValue>
                </PaperCard>

                <PaperCard className="p-5">
                    <p className={paperEyebrow}>Liabilities</p>
                    <BlurredValue>
                        <p className={`mt-3 text-right text-2xl ${paperMoney} text-[var(--paper-brick)]`}>
                            {formatCurrency(balances.liabilityTotal)}
                        </p>
                    </BlurredValue>
                </PaperCard>

                <PaperCard className="p-5">
                    <p className={paperEyebrow}>Accounts</p>
                    <p className={`mt-3 text-right text-2xl text-[var(--paper-ink)] ${paperMoney}`}>
                        {visibleInvestec.length + manualAccounts.length}
                    </p>
                </PaperCard>

                <PaperCard className="p-5">
                    <p className={paperEyebrow}>Last synced</p>
                    <p className="mt-3 text-right text-sm font-medium tabular-nums text-[var(--paper-ink)]">
                        {lastSynced && lastSynced > new Date(0)
                            ? formatDateSafe(lastSynced.toISOString(), {
                                  day: 'numeric',
                                  month: 'short',
                                  year: 'numeric',
                                  hour: '2-digit',
                                  minute: '2-digit',
                              })
                            : '—'}
                    </p>
                </PaperCard>
            </div>

            <PaperCard className="p-5 sm:p-6">
                <p className={paperEyebrow}>Investec accounts</p>
                {accounts.length === 0 ? (
                    <div className="mt-6 text-center">
                        <p className="text-sm text-[var(--paper-muted)]">
                            No Investec accounts connected. Connect in Settings to sync balances and transactions.
                        </p>
                        <a href="/settings" className={`${btnPrimary} mt-4 inline-flex`}>
                            Go to Settings
                        </a>
                    </div>
                ) : (
                    <div className={`mt-1 ${paperDivider}`}>
                        {sortedInvestecAccounts.map((account) => {
                            const isLoan = account.account_type === 'loan'
                            const balance = account.current_balance || 0
                            const headline = account.reference_name || account.product_name || 'Investec'
                            const subline =
                                account.product_name && account.product_name !== headline
                                    ? account.product_name
                                    : null
                            const canSetPrimary =
                                investecAccountKind(account) === 'everyday' && !account.is_primary
                            const menuItems = [
                                {
                                    key: 'type',
                                    label: 'Change type…',
                                    onClick: () =>
                                        setKindPicker({
                                            url: `/api/investec/accounts/${account.id}`,
                                            name: account.account_name,
                                            value: investecAccountKind(account),
                                            currentType: account.account_type,
                                            payloadFromKind: patchFromInvestecKind,
                                        }),
                                },
                                canSetPrimary
                                    ? {
                                        key: 'primary',
                                        label: 'Set as primary',
                                        onClick: () => {
                                            setPendingPrimaryAccount(account)
                                            setConfirmPrimaryOpen(true)
                                        },
                                    }
                                    : null,
                                {
                                    key: 'sync',
                                    label: 'Sync check',
                                    onClick: () => openSyncCheckForAccount(account.id),
                                },
                                { separator: true },
                                {
                                    key: 'deactivate',
                                    label: 'Deactivate',
                                    danger: true,
                                    onClick: () => handleDeactivateRequest(account.id),
                                },
                            ].filter(Boolean)

                            return (
                                <article key={account.id} className="py-5">
                                    <div className="flex items-start justify-between gap-4">
                                        <div className="min-w-0 flex-1">
                                            <h3 className="text-sm font-medium text-[var(--paper-ink)]">
                                                {account.account_name}
                                            </h3>
                                            <StatusMarks marks={statusMarksForInvestec(account)} />
                                            {!account.account_type ? (
                                                <button
                                                    type="button"
                                                    className={setTypeBtn}
                                                    onClick={() =>
                                                        setKindPicker({
                                                            url: `/api/investec/accounts/${account.id}`,
                                                            name: account.account_name,
                                                            value: '',
                                                            currentType: account.account_type,
                                                            payloadFromKind: patchFromInvestecKind,
                                                        })
                                                    }
                                                >
                                                    Set type
                                                </button>
                                            ) : null}
                                            <p className="mt-2 text-sm text-[var(--paper-ink)]">{headline}</p>
                                            {subline ? (
                                                <p className="mt-0.5 text-xs text-[var(--paper-muted)]">{subline}</p>
                                            ) : null}
                                        </div>
                                        <div className="flex shrink-0 items-start gap-2">
                                            <BlurredValue>
                                                <div className="text-right">
                                                    {isLoan ? (
                                                        <p className={`text-xl ${paperMoney} text-[var(--paper-brick)]`}>
                                                            {formatCurrency(Math.abs(balance))}
                                                        </p>
                                                    ) : (
                                                        <p className={`text-xl ${paperMoney} ${paperMoneyTone(balance)}`}>
                                                            {formatCurrency(balance)}
                                                        </p>
                                                    )}
                                                </div>
                                            </BlurredValue>
                                            <AccountActionsMenu label={`Actions for ${account.account_name}`} items={menuItems} />
                                        </div>
                                    </div>
                                    <MetaFacts
                                        items={[
                                            { label: 'Available', value: formatCurrency(account.available_balance || 0) },
                                            { label: 'Updated', value: shortDateTime(account.balance_updated_at) },
                                            { label: 'Synced', value: shortDateTime(account.last_synced) },
                                        ]}
                                    />
                                </article>
                            )
                        })}
                    </div>
                )}
            </PaperCard>

            <PaperCard className="p-5 sm:p-6">
                <div className="flex items-center justify-between gap-3">
                    <p className={paperEyebrow}>Manual accounts</p>
                    <button type="button" onClick={() => setShowArchived((open) => !open)} className={btnGhost}>
                        {showArchived ? 'Hide archived' : 'Show archived'}
                    </button>
                </div>
                {manualAccounts.filter((account) => showArchived || !account.is_archived).length === 0 ? (
                    <div className="mt-6 text-center">
                        <p className="text-sm text-[var(--paper-muted)]">
                            No manual accounts yet. Add accounts you track manually (e.g. other bank accounts).
                        </p>
                        <button type="button" onClick={() => setAddModalOpen(true)} className={`${btnGhost} mt-4`}>
                            <Plus className="h-4 w-4" />
                            Add manual account
                        </button>
                    </div>
                ) : (
                    <div className={`mt-1 ${paperDivider}`}>
                        {manualAccounts.filter((account) => showArchived || !account.is_archived).map((account) => {
                            const isLoan = account.account_type === 'loan'
                            const balance = account.balance || 0
                            const menuItems = [
                                {
                                    key: 'type',
                                    label: 'Change type…',
                                    onClick: () =>
                                        setKindPicker({
                                            url: `/api/manual-accounts/${account.id}`,
                                            name: account.name,
                                            value: manualAccountKind(account),
                                            currentType: account.account_type,
                                            payloadFromKind: patchFromManualKind,
                                        }),
                                },
                                {
                                    key: 'archive',
                                    label: account.is_archived ? 'Unarchive' : 'Archive',
                                    onClick: async () => {
                                        const path = account.is_archived ? 'unarchive' : 'archive'
                                        await axios.post(`/api/manual-accounts/${account.id}/${path}`)
                                        fetchAllAccounts()
                                    },
                                },
                                { separator: true },
                                {
                                    key: 'delete',
                                    label: 'Delete',
                                    danger: true,
                                    onClick: () => handleDeleteManualRequest(account.id),
                                },
                            ]

                            return (
                                <article key={account.id} className="py-5">
                                    {editingBalanceId === account.id ? (
                                        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                                            <div className="min-w-0">
                                                <h3 className="text-sm font-medium text-[var(--paper-ink)]">{account.name}</h3>
                                                <p className="mt-1 text-xs text-[var(--paper-muted)]">Manual</p>
                                            </div>
                                            <BlurredValue as="div" className="w-40 shrink-0">
                                                <input
                                                    type="number"
                                                    step="0.01"
                                                    min="0"
                                                    value={editingBalanceValue}
                                                    onChange={(e) => setEditingBalanceValue(e.target.value)}
                                                    onBlur={() => handleBalanceBlur(account.id)}
                                                    onKeyDown={(e) => e.key === 'Enter' && handleBalanceBlur(account.id)}
                                                    className={`${fieldInput} text-right text-lg font-semibold tabular-nums`}
                                                    autoFocus
                                                />
                                            </BlurredValue>
                                        </div>
                                    ) : (
                                        <div>
                                            <div className="flex items-start justify-between gap-4">
                                                <div className="min-w-0 flex-1">
                                                    <h3 className="text-sm font-medium text-[var(--paper-ink)]">{account.name}</h3>
                                                    <StatusMarks marks={statusMarksForManual(account)} />
                                                    {!account.account_type ? (
                                                        <button
                                                            type="button"
                                                            className={setTypeBtn}
                                                            onClick={() =>
                                                                setKindPicker({
                                                                    url: `/api/manual-accounts/${account.id}`,
                                                                    name: account.name,
                                                                    value: '',
                                                                    currentType: account.account_type,
                                                                    payloadFromKind: patchFromManualKind,
                                                                })
                                                            }
                                                        >
                                                            Set type
                                                        </button>
                                                    ) : null}
                                                    <p className="mt-2 text-sm text-[var(--paper-muted)]">Manual</p>
                                                </div>
                                                <div className="flex shrink-0 items-start gap-2">
                                                    <span
                                                        className="cursor-pointer rounded-md px-1 text-right transition-colors hover:bg-[var(--paper-canvas)]"
                                                        onClick={() => {
                                                            setEditingBalanceId(account.id)
                                                            setEditingBalanceValue(String(account.balance ?? 0))
                                                        }}
                                                    >
                                                        <BlurredValue>
                                                            <p
                                                                className={`min-w-[6rem] text-xl ${paperMoney} ${
                                                                    isLoan ? 'text-[var(--paper-brick)]' : paperMoneyTone(balance)
                                                                }`}
                                                            >
                                                                {formatCurrency(isLoan ? Math.abs(balance) : balance)}
                                                            </p>
                                                        </BlurredValue>
                                                    </span>
                                                    <AccountActionsMenu label={`Actions for ${account.name}`} items={menuItems} />
                                                </div>
                                            </div>
                                        </div>
                                    )}
                                </article>
                            )
                        })}
                    </div>
                )}
            </PaperCard>

            <SyncIntegrityPanel
                accounts={accounts}
                expanded={syncPanelExpanded}
                onExpandedChange={setSyncPanelExpanded}
                presetAccountId={syncPresetAccountId}
                presetFromDate={syncPresetFromDate}
                presetToDate={syncPresetToDate}
                onCheckComplete={handleSyncCheckComplete}
            />

            <AddManualAccountModal
                isOpen={addModalOpen}
                onClose={() => setAddModalOpen(false)}
                onSuccess={() => {
                    setSuccess('Manual account added')
                    fetchAllAccounts()
                }}
            />

            <AccountKindPickerModal
                open={kindPicker != null}
                title={kindPicker ? `Type for ${kindPicker.name}` : 'Account type'}
                value={kindPicker?.value || ''}
                onClose={() => setKindPicker(null)}
                onChoose={(kind) => {
                    const target = kindPicker
                    setKindPicker(null)
                    if (!target) return
                    requestKindChange(
                        {
                            url: target.url,
                            name: target.name,
                            currentType: target.currentType,
                            payloadFromKind: target.payloadFromKind,
                        },
                        kind,
                    )
                }}
            />

            <ConfirmModal
                isOpen={typeChange != null && !typeChange.skipConfirm}
                onClose={() => setTypeChange(null)}
                onConfirm={handleTypeConfirm}
                title={`Set type to ${accountKindLabel(typeChange?.kind)}?`}
                message={`The type of ${typeChange?.name} affects current and future budget figures. Money paid into a loan account counts as spending. Saved periods don't change.`}
                confirmText="Set type"
                variant="warning"
            />

            <ConfirmModal
                isOpen={confirmPrimaryOpen}
                onClose={() => {
                    setConfirmPrimaryOpen(false)
                    setPendingPrimaryAccount(null)
                }}
                onConfirm={handleSetPrimaryConfirm}
                title="Set as primary account?"
                message="This changes which Investec account's spending counts toward your budget."
                confirmText="Set as primary"
                variant="warning"
            />

            <ConfirmModal
                isOpen={confirmDeactivateOpen}
                onClose={() => {
                    setConfirmDeactivateOpen(false)
                    setPendingInvestecAccountId(null)
                }}
                onConfirm={handleDeactivateConfirm}
                title="Deactivate account?"
                message="Deactivate this account? Transaction history will be preserved."
                confirmText="Deactivate"
                variant="warning"
            />

            <ConfirmModal
                isOpen={confirmDeleteManualOpen}
                onClose={() => {
                    setConfirmDeleteManualOpen(false)
                    setPendingManualAccountId(null)
                }}
                onConfirm={handleDeleteManualConfirm}
                title="Delete manual account?"
                message="Delete this manual account?"
                confirmText="Delete"
                variant="danger"
            />
        </div>
    )
}