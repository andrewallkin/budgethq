import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import axios from 'axios'
import BankTransactions from './BankTransactions'

vi.mock('../components/BlurredValue', () => ({ default: ({ children }) => <span>{children}</span> }))

const posted = {
    id: 1, account_id: 1, transaction_type: 'DEBIT', status: 'POSTED', amount: 100, uncovered_amount: 100,
    description: 'ZIPPED', transaction_date: '2026-12-30T00:00:00', waiting_for_cover: true,
}
const pending = { pending_key: 'k', status: 'pending', amount: 60, description: 'CAFE', transaction_type: 'DEBIT', transaction_id: 5, waiting_for_cover: false }

const respond = (url) => {
    if (url.startsWith('/api/investec/transactions')) return { data: { transactions: [posted], hidden_count: 0 } }
    if (url === '/api/investec/accounts') return { data: [{ id: 1, account_name: 'Daily', is_primary: true, is_active: true }] }
    return { data: { pending: [pending], dismissed_restore_count: 0 } }
}

afterEach(() => { cleanup(); vi.restoreAllMocks() })

test('shows, filters and marks waiting transactions, including pending ones', async () => {
    const get = vi.spyOn(axios, 'get').mockImplementation(async (url) => respond(url))
    const patch = vi.spyOn(axios, 'patch').mockResolvedValue({ data: {} })
    render(<MemoryRouter><BankTransactions /></MemoryRouter>)
    await screen.findByText('ZIPPED')
    expect(screen.getByRole('switch', { name: 'Wait for cover' })).toBeTruthy()

    await userEvent.click(screen.getByRole('switch', { name: 'Wait for cover' }))
    expect(patch).toHaveBeenCalledWith('/api/investec/pending-transactions/k', { waiting_for_cover: true, waiting_for_cover_note: null })

    await userEvent.click(screen.getByRole('button', { name: 'Filters' }))
    await userEvent.click(screen.getByLabelText('Only waiting to be covered'))
    await userEvent.click(screen.getByRole('button', { name: 'Show results' }))
    await waitFor(() => expect(get.mock.calls.some(([url]) => url.includes('waiting_for_cover=true'))).toBe(true))
})
