import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import axios from 'axios'
import AccountsDashboard from './AccountsDashboard'

vi.mock('../components/BlurredValue', () => ({ default: ({ children }) => <span>{children}</span> }))

const investec = [{ id: 3, account_name: 'Normal Savings', account_type: 'savings', is_active: true, current_balance: 10 }]
const manual = [{ id: 8, name: 'Jar', account_type: 'savings', balance: 5 }]

beforeEach(() => {
    vi.spyOn(axios, 'get').mockImplementation(async (url) => ({ data: url === '/api/investec/accounts' ? investec : manual }))
})
afterEach(cleanup)

const show = () => render(<MemoryRouter><AccountsDashboard /></MemoryRouter>)

test('warns before changing an account type, then saves it on the server', async () => {
    const patch = vi.spyOn(axios, 'patch').mockResolvedValue({ data: {} })
    show()
    await userEvent.selectOptions(await screen.findByLabelText('Account type for Normal Savings'), 'loan')
    expect(screen.getByText(/affects current and future budget figures/)).toBeTruthy()
    expect(patch).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Set type' }))
    expect(patch).toHaveBeenCalledWith('/api/investec/accounts/3', { account_type: 'loan' })

    await userEvent.selectOptions(screen.getByLabelText('Account type for Jar'), 'transactional')
    await userEvent.click(screen.getByRole('button', { name: 'Set type' }))
    expect(patch).toHaveBeenLastCalledWith('/api/manual-accounts/8', { account_type: 'transactional' })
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
    await userEvent.selectOptions(screen.getByLabelText('Account type'), 'savings')
    await userEvent.click(screen.getByRole('button', { name: 'Add account' }))
    expect(post.mock.calls[0][1]).toMatchObject({ name: 'Notice', balance: 100, account_type: 'savings' })
})

test('an account without a type says so and can be set', async () => {
    axios.get.mockImplementation(async (url) => ({
        data: url === '/api/investec/accounts' ? [{ ...investec[0], account_name: 'Vehicle Finance', account_type: null }] : manual,
    }))
    const patch = vi.spyOn(axios, 'patch').mockResolvedValue({ data: {} })
    show()
    const prompt = await screen.findByRole('region', { name: 'Set account type' })
    expect(prompt.textContent).toContain('Not set: Vehicle Finance.')
    const select = screen.getByLabelText('Account type for Vehicle Finance')
    expect(select.selectedOptions[0].textContent).toBe('Not set')
    await userEvent.selectOptions(select, 'loan')
    await userEvent.click(screen.getByRole('button', { name: 'Set type' }))
    expect(patch).toHaveBeenCalledWith('/api/investec/accounts/3', { account_type: 'loan' })
})

test('no prompt when every account has a type', async () => {
    show()
    await screen.findByLabelText('Account type for Jar')
    expect(screen.queryByRole('region', { name: 'Set account type' })).toBeNull()
})
