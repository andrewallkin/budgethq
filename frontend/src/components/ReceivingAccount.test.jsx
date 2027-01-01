import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import axios from 'axios'
import ReceivingAccount from './ReceivingAccount'

const accounts = [
    { id: 1, account_name: 'Daily', account_type: 'transactional' },
    { id: 4, account_name: 'Vehicle Finance', account_type: 'loan' },
]
const payment = { id: 1405, account_id: 1, receiving_account_id: 4, receiving_account_source: 'auto' }

beforeEach(() => vi.spyOn(axios, 'get').mockResolvedValue({ data: accounts }))
afterEach(cleanup)

test('shows the paired loan account and lets the user change it', async () => {
    const patch = vi.spyOn(axios, 'patch').mockResolvedValue({ data: {} })
    const onChanged = vi.fn()
    render(<ReceivingAccount transaction={payment} onChanged={onChanged} />)
    expect(await screen.findByRole('option', { name: 'Automatic: Vehicle Finance' })).toBeTruthy()
    expect(screen.getByText(/counts once as Loan Repayment/)).toBeTruthy()
    expect(screen.queryByRole('option', { name: 'Daily' })).toBeNull()

    const select = screen.getByLabelText('Receiving account')
    await userEvent.selectOptions(select, 'Vehicle Finance')
    await userEvent.selectOptions(select, 'Not my own account')
    expect(patch.mock.calls.map(([url, body]) => [url, body])).toEqual([
        ['/api/investec/transactions/1405/receiving-account', { account_id: 4 }],
        ['/api/investec/transactions/1405/receiving-account', { account_id: null }],
    ])
    expect(onChanged).toHaveBeenCalledTimes(2)
})

test('shows why a change was refused', async () => {
    vi.spyOn(axios, 'patch').mockRejectedValue({ response: { data: { detail: "This budget period is saved and can't change" } } })
    render(<ReceivingAccount transaction={payment} />)
    await screen.findByRole('option', { name: 'Vehicle Finance' })
    await userEvent.selectOptions(screen.getByLabelText('Receiving account'), 'Not my own account')
    expect((await screen.findByRole('alert')).textContent).toMatch(/saved and can't change/)
})
