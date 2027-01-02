import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import axios from 'axios'
import AccountsDashboard from './AccountsDashboard'

vi.mock('../components/BlurredValue', () => ({ default: ({ children }) => <span>{children}</span> }))

const investec = [{
    id: 3,
    account_name: 'Normal Savings',
    account_type: 'savings',
    is_active: true,
    current_balance: 10,
    is_emergency_fund_account: false,
    is_primary: false,
}]
const manual = [{ id: 8, name: 'Jar', account_type: 'savings', balance: 5, is_emergency_savings: false }]

beforeEach(() => {
    vi.spyOn(axios, 'get').mockImplementation(async (url, config) => {
        if (url === '/api/investec/accounts') return { data: investec }
        if (url === '/api/manual-accounts') return { data: manual }
        if (url === '/api/budget/period/current') return { data: { from_date: '2026-12-20', to_date: '2027-01-19' } }
        if (url === '/api/investec/reconcile') {
            return { data: { in_sync: true, feed_count: 1, db_count: 1, latest_balance_match: { matches: true } } }
        }
        return { data: {} }
    })
    try {
        window.localStorage.clear()
        window.sessionStorage.clear()
    } catch {
        // jsdom may not implement Storage.clear in all environments
    }
})
afterEach(cleanup)

const show = () => render(<MemoryRouter><AccountsDashboard /></MemoryRouter>)

async function openInvestecMenu() {
    await userEvent.click(await screen.findByRole('button', { name: 'Actions for Normal Savings' }))
}

test('warns before changing an account type, then saves it on the server', async () => {
    const patch = vi.spyOn(axios, 'patch').mockResolvedValue({ data: {} })
    show()
    await openInvestecMenu()
    await userEvent.click(screen.getByRole('menuitem', { name: 'Change type…' }))
    await userEvent.click(screen.getByRole('button', { name: 'Loan' }))
    expect(screen.getByText(/affects current and future budget figures/)).toBeTruthy()
    expect(patch).not.toHaveBeenCalled()
    await userEvent.click(screen.getAllByRole('button', { name: 'Set type' }).pop())
    await waitFor(() =>
        expect(patch).toHaveBeenCalledWith('/api/investec/accounts/3', {
            account_type: 'loan',
            is_emergency_fund_account: false,
        }),
    )

    await userEvent.click(screen.getByRole('button', { name: 'Actions for Jar' }))
    await userEvent.click(screen.getByRole('menuitem', { name: 'Change type…' }))
    await userEvent.click(screen.getByRole('button', { name: 'Everyday' }))
    await userEvent.click(screen.getByRole('button', { name: 'Set type' }))
    expect(patch).toHaveBeenLastCalledWith('/api/manual-accounts/8', {
        account_type: 'transactional',
        is_emergency_savings: false,
    })
})

test('saves emergency fund type and flag together for Investec', async () => {
    const patch = vi.spyOn(axios, 'patch').mockResolvedValue({ data: {} })
    show()
    await openInvestecMenu()
    await userEvent.click(screen.getByRole('menuitem', { name: 'Change type…' }))
    await userEvent.click(screen.getByRole('button', { name: 'Emergency fund' }))
    await waitFor(() =>
        expect(patch).toHaveBeenCalledWith('/api/investec/accounts/3', {
            account_type: 'savings',
            is_emergency_fund_account: true,
        }),
    )
})

test('shows status badges instead of inline toggles', async () => {
    axios.get.mockImplementation(async (url) => {
        if (url === '/api/investec/accounts') {
            return {
                data: [{
                    ...investec[0],
                    account_name: 'Daily',
                    account_type: 'transactional',
                    is_primary: true,
                }],
            }
        }
        if (url === '/api/manual-accounts') return { data: manual }
        if (url === '/api/budget/period/current') return { data: { from_date: '2026-12-20', to_date: '2027-01-19' } }
        if (url === '/api/investec/reconcile') {
            return { data: { in_sync: true, feed_count: 1, db_count: 1, latest_balance_match: { matches: true } } }
        }
        return { data: {} }
    })
    show()
    const article = await screen.findByRole('heading', { name: 'Daily' })
    const row = article.closest('article')
    expect(within(row).getByText('Everyday')).toBeTruthy()
    expect(within(row).getByText('Primary')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /Primary/ })).toBeNull()
})

test('a manual account needs a type', async () => {
    const post = vi.spyOn(axios, 'post').mockResolvedValue({ data: {} })
    show()
    await userEvent.click(await screen.findByRole('button', { name: 'Add manual account' }))
    await userEvent.type(screen.getByLabelText('Account name'), 'Notice')
    await userEvent.type(screen.getByLabelText('Balance'), '100')
    await userEvent.click(screen.getByRole('button', { name: 'Add account' }))
    expect(screen.getByText('Choose an account type')).toBeTruthy()
    expect(post).not.toHaveBeenCalled()
    await userEvent.click(screen.getByLabelText('Savings'))
    await userEvent.click(screen.getByRole('button', { name: 'Add account' }))
    expect(post.mock.calls[0][1]).toMatchObject({
        name: 'Notice',
        balance: 100,
        account_type: 'savings',
        is_emergency_savings: false,
    })
})

test('an account without a type says so and can be set', async () => {
    axios.get.mockImplementation(async (url) => {
        if (url === '/api/investec/accounts') {
            return { data: [{ ...investec[0], account_name: 'Vehicle Finance', account_type: null }] }
        }
        if (url === '/api/manual-accounts') return { data: manual }
        if (url === '/api/budget/period/current') return { data: { from_date: '2026-12-20', to_date: '2027-01-19' } }
        if (url === '/api/investec/reconcile') {
            return { data: { in_sync: true, feed_count: 1, db_count: 1, latest_balance_match: { matches: true } } }
        }
        return { data: {} }
    })
    const patch = vi.spyOn(axios, 'patch').mockResolvedValue({ data: {} })
    show()
    const prompt = await screen.findByRole('region', { name: 'Set account type' })
    expect(prompt.textContent).toContain('Not set: Vehicle Finance.')
    await userEvent.click(screen.getByRole('button', { name: 'Set type' }))
    await userEvent.click(screen.getByRole('button', { name: 'Loan' }))
    await userEvent.click(screen.getAllByRole('button', { name: 'Set type' }).pop())
    await waitFor(() =>
        expect(patch).toHaveBeenCalledWith('/api/investec/accounts/3', {
            account_type: 'loan',
            is_emergency_fund_account: false,
        }),
    )
})

test('no prompt when every account has a type', async () => {
    show()
    await screen.findByRole('button', { name: 'Actions for Jar' })
    expect(screen.queryByRole('region', { name: 'Set account type' })).toBeNull()
})

test('sync check panel is collapsed by default', async () => {
    show()
    expect(await screen.findByRole('button', { name: /Sync check/ })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Check' })).toBeNull()
})