import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import axios from 'axios'
import BudgetAnalysis from './BudgetAnalysis'
import { formatCurrency } from '../utils/numberFormatting'

// The page uses non-breaking spaces, which Testing Library reads as plain ones.
const plain = (text) => text.replace(/\s/g, ' ')
const money = (value) => plain(formatCurrency(value))

vi.mock('../context/AuthContext', () => ({ useAuth: () => ({ blurSensitiveValues: false }) }))
vi.mock('../components/BlurredValue', () => ({ default: ({ children, className }) => <span className={className}>{children}</span> }))
vi.mock('recharts', () => {
    const Box = ({ children }) => <div>{children}</div>
    const None = () => null
    return { Bar: None, BarChart: Box, CartesianGrid: None, Cell: None, LabelList: None, ResponsiveContainer: Box, Tooltip: None, XAxis: None, YAxis: None }
})

const row = (category_key, label, budgeted, actual, extra = {}) => ({ category_key, label, budgeted, actual, remaining: budgeted - actual, ...extra })
const figures = (changes = {}) => ({
    period: { year: 2027, month: 1, from_date: '2026-12-20', to_date: '2027-01-19', custom: false },
    frozen: false,
    is_current: true,
    budget: 41302.78,
    extra_money_in: 66.81,
    spent: 14003.92,
    left_to_spend: 27365.67,
    covers_total: 27375,
    waiting_for_cover_total: 200,
    waiting_for_cover: [{ id: 9, description: 'DINNER', date: '2026-12-28', status: 'POSTED', amount: 300, covered_amount: 100, uncovered_amount: 200, note: 'Keean owes R200' }],
    tiers: {
        fixed: { budgeted: 24177.78, extra_money_in: 0, spent: 8094.53, remaining: 16083.25, rows: [row('bills', 'Bills', 9377.78, 2894.53)] },
        disposable: { budgeted: 17125, extra_money_in: 66.81, spent: 5909.39, remaining: 11282.42, rows: [row('irregular', 'Irregular', 0, 404.89)] },
    },
    rows: [
        row('bills', 'Bills', 9377.78, 2894.53, { tier: 'fixed', transaction_ids: [] }),
        row('irregular', 'Irregular', 0, 404.89, { tier: 'disposable', transaction_ids: [5] }),
    ],
    spent_by_category: { bills: 2894.53, irregular: 404.89 },
    credits: [],
    ...changes,
})
const safe = {
    safe_to_spend: 10925.61, budget_available: true, pending_disposable_spend: 290, upcoming_committed_unpaid: 16083.25,
    days_left_in_period: 19, waiting_for_cover: figures().waiting_for_cover, waiting_for_cover_total: 200,
}
const txn = { id: 5, account_id: 1, transaction_type: 'DEBIT', amount: 404.89, uncovered_amount: 404.89, description: 'GIFT SHOP', transaction_date: '2026-12-22', category: 'irregular', status: 'POSTED' }

let answers
beforeEach(() => {
    answers = { '2027-1': figures(), '2026-12': figures({ frozen: true, is_current: false, period: { year: 2026, month: 12, from_date: '2026-11-20', to_date: '2026-12-19' }, spent: 555.55 }) }
    vi.spyOn(axios, 'get').mockImplementation(async (url, options) => {
        const { year, month } = options?.params || {}
        if (url === '/api/budget/period/current') return { data: { end_year: 2027, end_month: 1 } }
        if (url === '/api/budget/comparison') {
            const answer = answers[`${year}-${month}`]
            if (answer instanceof Error) throw answer
            return { data: answer }
        }
        if (url === '/api/budget/safe-to-spend') return { data: safe }
        if (url === '/api/investec/transactions') return { data: { transactions: [txn], count: 1 } }
        if (url === '/api/investec/transactions/5') return { data: txn }
        if (url === '/api/investec/accounts') return { data: [{ id: 1, account_name: 'Daily', is_primary: true }] }
        return { data: {} }
    })
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })

const show = () => render(<MemoryRouter><BudgetAnalysis /></MemoryRouter>)
const calls = (url) => axios.get.mock.calls.filter(([called]) => called === url).length

test('shows the server figures, by fixed and disposable', async () => {
    show()
    const section = await screen.findByRole('region', { name: 'Budget figures' })
    for (const value of [41302.78, 66.81, 14003.92, 27365.67, 24177.78, 17125, 8094.53, 5909.39, 16083.25, 11282.42]) {
        expect(within(section).getAllByText(money(value)).length).toBeGreaterThan(0)
    }
    expect(within(screen.getByRole('region', { name: 'Safe to spend' })).getByText(money(10925.61))).toBeTruthy()
    const table = screen.getByRole('table')
    expect(within(table).getByText('Irregular')).toBeTruthy()
    expect(within(table).getByText(money(404.89))).toBeTruthy()
    expect(screen.getByText('DINNER').closest('button').textContent).toContain('Keean owes R200')
})

test('a saved period shows its label and no safe to spend', async () => {
    show()
    await screen.findByRole('region', { name: 'Safe to spend' })
    const before = calls('/api/budget/safe-to-spend')
    await userEvent.click(screen.getByRole('button', { name: 'Previous period' }))
    expect(await screen.findByText('Saved period')).toBeTruthy()
    expect(screen.getByText(money(555.55))).toBeTruthy()
    expect(screen.queryByRole('region', { name: 'Safe to spend' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Edit period dates' })).toBeNull()
    expect(screen.getByText('20 Nov – 19 Dec 2026')).toBeTruthy()
    expect(calls('/api/budget/safe-to-spend')).toBe(before)
})

test('shows the period caption under the switcher on the current period', async () => {
    show()
    expect(await screen.findByText('20 Dec – 19 Jan')).toBeTruthy()
})

test('editing a transaction from a category refreshes the figures', async () => {
    vi.spyOn(axios, 'patch').mockResolvedValue({ data: {} })
    show()
    await userEvent.click(await screen.findByRole('button', { name: 'Expand Irregular' }))
    await userEvent.click(screen.getByRole('button', { name: /GIFT SHOP/ }))
    expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull()
    answers['2027-1'] = figures({ spent: 1.23 })
    await userEvent.click(await screen.findByRole('button', { name: 'Hide' }))
    await waitFor(() => expect(screen.getByText(money(1.23))).toBeTruthy())
})

test('a failed load shows an error and no zero figures', async () => {
    answers['2027-1'] = new Error('offline')
    show()
    expect((await screen.findByRole('alert')).textContent).toContain('Could not load budget analysis')
    expect(screen.queryByRole('region', { name: 'Budget figures' })).toBeNull()
})

test('asks for missing account types and links to Accounts', async () => {
    answers['2027-1'] = figures({ accounts_without_type: [{ source: 'investec', account_id: 4, account_name: 'Vehicle Finance' }] })
    show()
    const prompt = await screen.findByRole('region', { name: 'Set account type' })
    expect(prompt.textContent).toContain('Vehicle Finance')
    expect(within(prompt).getByRole('link', { name: 'Set account types' }).getAttribute('href')).toBe('/investec/accounts')
})
