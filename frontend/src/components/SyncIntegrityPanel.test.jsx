import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import axios from 'axios'
import SyncIntegrityPanel from './SyncIntegrityPanel'

vi.mock('./BlurredValue', () => ({ default: ({ children }) => <span>{children}</span> }))

const accounts = [
    { id: 1, account_name: 'Daily', is_active: true },
    { id: 3, account_name: 'Normal Savings', is_active: true },
]
const inSync = { in_sync: true, feed_count: 4, db_count: 4, latest_balance_match: { matches: true } }
const movement = { transaction_date: '2026-12-30', transaction_type: 'DEBIT', amount: 1575, description: 'LUNGI' }

beforeEach(() => {
    vi.spyOn(axios, 'get').mockImplementation(async (url) => {
        if (url === '/api/budget/period/current') {
            return { data: { from_date: '2026-12-20', to_date: '2027-01-19' } }
        }
        return { data: inSync }
    })
})

const show = (props = {}) =>
    render(
        <MemoryRouter>
            <SyncIntegrityPanel accounts={accounts} collapsible={false} {...props} />
        </MemoryRouter>,
    )

afterEach(cleanup)

test('checks every account without starting a sync', async () => {
    const get = vi.spyOn(axios, 'get').mockImplementation(async (url) => {
        if (url === '/api/budget/period/current') return { data: { from_date: '2026-12-20', to_date: '2027-01-19' } }
        return { data: inSync }
    })
    const post = vi.spyOn(axios, 'post')
    show()
    await userEvent.click(screen.getByRole('button', { name: 'Check' }))
    expect(await screen.findAllByText('In sync')).toHaveLength(2)
    expect(get.mock.calls.filter(([url]) => url === '/api/investec/reconcile').map(([, options]) => options.params.account_id)).toEqual([1, 3])
    expect(post).not.toHaveBeenCalled()
    expect(screen.getByRole('status').textContent).toBe('All checked accounts are in sync.')
})

test('shows a mismatch and links to the reported transaction', async () => {
    vi.spyOn(axios, 'get').mockImplementation(async (url) => {
        if (url === '/api/budget/period/current') return { data: { from_date: '2026-12-20', to_date: '2027-01-19' } }
        return {
            data: {
                ...inSync,
                in_sync: false,
                missing_from_budgethq: [{ ...movement, description: 'MISSING ONE' }],
                extra_in_budgethq: [{ ...movement, transaction_id: 1491 }],
            },
        }
    })
    show()
    await userEvent.selectOptions(screen.getByLabelText('Account'), '1')
    await userEvent.click(screen.getByRole('button', { name: 'Check' }))
    expect(await screen.findByText('Does not match')).toBeTruthy()
    expect(screen.getByText('MISSING ONE')).toBeTruthy()
    expect(screen.getByRole('link', { name: /Open transaction 1491/ }).getAttribute('href')).toBe(
        '/investec/transactions?transaction=1491',
    )
})

test('shows the error for an account that could not be checked', async () => {
    vi.spyOn(axios, 'get').mockImplementation(async (url) => {
        if (url === '/api/budget/period/current') return { data: { from_date: '2026-12-20', to_date: '2027-01-19' } }
        throw { response: { data: { detail: 'Investec is unavailable' } } }
    })
    show()
    await userEvent.selectOptions(screen.getByLabelText('Account'), '3')
    await userEvent.click(screen.getByRole('button', { name: 'Check' }))
    expect((await screen.findByRole('alert')).textContent).toBe('Investec is unavailable')
})

test('lists payments whose receiving account is unclear', async () => {
    vi.spyOn(axios, 'get').mockImplementation(async (url) => {
        if (url === '/api/budget/period/current') return { data: { from_date: '2026-12-20', to_date: '2027-01-19' } }
        return {
            data: {
                ...inSync,
                ambiguous_payments: [
                    { ...movement, transaction_id: 77, candidates: [{ account_name: 'Vehicle Finance' }, { account_name: 'Normal Savings' }] },
                ],
            },
        }
    })
    show()
    await userEvent.selectOptions(screen.getByLabelText('Account'), '1')
    await userEvent.click(screen.getByRole('button', { name: 'Check' }))
    expect(await screen.findByText('Unclear receiving account (1)')).toBeTruthy()
    expect(screen.getByText(/Could be Vehicle Finance or Normal Savings/)).toBeTruthy()
    expect(screen.getByRole('link', { name: /Open transaction 77/ })).toBeTruthy()
})

test('lists accounts without a type once, even when every account is in sync', async () => {
    const accounts_without_type = [
        { source: 'investec', account_id: 4, account_name: 'Vehicle Finance' },
        { source: 'manual', account_id: 4, account_name: 'Irregular Costs' },
    ]
    vi.spyOn(axios, 'get').mockImplementation(async (url) => {
        if (url === '/api/budget/period/current') return { data: { from_date: '2026-12-20', to_date: '2027-01-19' } }
        return { data: { ...inSync, accounts_without_type } }
    })
    show()
    await userEvent.click(screen.getByRole('button', { name: 'Check' }))
    expect(await screen.findAllByText('In sync')).toHaveLength(2)
    expect(screen.getAllByText('No account type (2)')).toHaveLength(1)
    expect(screen.getByText('Vehicle Finance')).toBeTruthy()
    expect(screen.getByText('Irregular Costs')).toBeTruthy()
    expect(screen.getByRole('status').textContent).toBe('All checked accounts are in sync. Accounts without a type: 2.')
})

test('dismisses results with the close control', async () => {
    vi.spyOn(axios, 'get').mockImplementation(async (url) => {
        if (url === '/api/budget/period/current') return { data: { from_date: '2026-12-20', to_date: '2027-01-19' } }
        return { data: inSync }
    })
    show()
    await userEvent.click(screen.getByRole('button', { name: 'Check' }))
    expect((await screen.findAllByText('In sync')).length).toBeGreaterThan(0)
    await userEvent.click(screen.getByRole('button', { name: 'Dismiss sync check results' }))
    expect(screen.queryByText('In sync')).toBeNull()
})

test('collapsible mode hides the check form until expanded', async () => {
    render(
        <MemoryRouter>
            <SyncIntegrityPanel accounts={accounts} />
        </MemoryRouter>,
    )
    expect(screen.queryByRole('button', { name: 'Check' })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: /Sync check/ }))
    expect(screen.getByRole('button', { name: 'Check' })).toBeTruthy()
})