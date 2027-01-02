import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import axios from 'axios'
import TransactionDetailsModal from './TransactionDetailsModal'

vi.mock('./ReceivingAccount', () => ({ default: () => null })) // has its own test
vi.mock('./BlurredValue', () => ({ default: ({ children }) => <span>{children}</span> }))

const debit = {
    id: 1, account_id: 1, transaction_type: 'DEBIT', status: 'POSTED', amount: 1575, uncovered_amount: 1575,
    category: 'household_home', description: 'LUNGI CLEANING', transaction_date: '2026-12-30T00:00:00',
    linked_credits: [], linked_debits: [], splits: [], waiting_for_cover: false,
}
const credit = {
    id: 2, account_id: 1, transaction_type: 'CREDIT', status: 'POSTED', amount: 900, uncovered_amount: 900,
    category: 'transfers', description: 'NORMAL SAVINGS', transaction_date: '2026-12-30T00:00:00', linked_debits: [],
}
const cover = { link_id: 7, transaction_id: 2, description: 'NORMAL SAVINGS', link_amount: 675 }

let onUpdated
const show = (transaction) =>
    render(<TransactionDetailsModal isOpen onClose={() => {}} transaction={transaction} onTransactionUpdated={onUpdated} primaryAccountId={1} />)

beforeEach(() => { onUpdated = vi.fn() })
afterEach(() => { cleanup(); vi.restoreAllMocks() })

test('covers part of a purchase with a Normal Savings transfer', async () => {
    const salary = { ...credit, id: 3, category: 'salary', description: 'PAYDAY' }
    const get = vi.spyOn(axios, 'get').mockResolvedValue({ data: { transactions: [credit, salary] } })
    const post = vi.spyOn(axios, 'post').mockResolvedValue({ data: {} })
    show(debit)
    await userEvent.click(screen.getByRole('button', { name: 'Add cover' }))
    await userEvent.click(screen.getByRole('button', { name: 'Add money in that pays for this' }))
    await userEvent.click(await screen.findByRole('button', { name: /NORMAL SAVINGS/ }))
    expect(screen.queryByText('PAYDAY')).toBeNull()
    expect(get.mock.calls[0][1].params).toMatchObject({ transaction_type: 'CREDIT', account_id: 1 })
    const amount = screen.getByLabelText('Amount covered')
    expect(amount.value).toBe('900')
    await userEvent.clear(amount)
    await userEvent.type(amount, '675')
    await userEvent.click(screen.getByRole('button', { name: 'Save cover' }))
    expect(post).toHaveBeenCalledWith('/api/investec/transactions/1/links', { amount: 675, credit_transaction_id: 2 })
    await waitFor(() => expect(onUpdated).toHaveBeenCalled())
})

test('one credit can cover a second purchase with what is left', async () => {
    vi.spyOn(axios, 'get').mockResolvedValue({ data: { transactions: [debit, { ...debit, id: 9, description: 'PETROL', uncovered_amount: 300 }] } })
    const post = vi.spyOn(axios, 'post').mockResolvedValue({ data: {} })
    show({ ...credit, uncovered_amount: 225, linked_debits: [{ ...cover, transaction_id: 1, description: 'LUNGI CLEANING' }] })
    await userEvent.click(screen.getByRole('button', { name: 'Edit cover' }))
    expect(screen.getByText('not used', { exact: false })).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Choose what this pays for' }))
    await userEvent.click(await screen.findByRole('button', { name: /PETROL/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Save cover' }))
    expect(post).toHaveBeenCalledWith('/api/investec/transactions/2/links', { amount: 225, debit_transaction_id: 9 })
})

test('edits an amount and shows why the server refused it', async () => {
    const patch = vi.spyOn(axios, 'patch').mockRejectedValue({ response: { data: { detail: 'Only R900.00 of the money in is left to use' } } })
    show({ ...debit, uncovered_amount: 900, linked_credits: [cover] })
    await userEvent.click(screen.getByRole('button', { name: 'Edit cover' }))
    await userEvent.click(screen.getByRole('button', { name: 'Edit amount for NORMAL SAVINGS' }))
    await userEvent.clear(screen.getByLabelText('Amount covered'))
    await userEvent.type(screen.getByLabelText('Amount covered'), '1000')
    await userEvent.click(screen.getByRole('button', { name: 'Save amount' }))
    expect(patch).toHaveBeenCalledWith('/api/investec/transaction-links/7', { amount: 1000 })
    expect((await screen.findByRole('alert')).textContent).toBe('Only R900.00 of the money in is left to use')
})

test('removes a cover only after confirmation', async () => {
    const remove = vi.spyOn(axios, 'delete').mockResolvedValue({})
    show({ ...debit, uncovered_amount: 900, linked_credits: [cover] })
    await userEvent.click(screen.getByRole('button', { name: 'Edit cover' }))
    await userEvent.click(screen.getByRole('button', { name: 'Remove cover for NORMAL SAVINGS' }))
    expect(remove).not.toHaveBeenCalled()
    await userEvent.click(within(screen.getByRole('dialog', { name: 'Remove this cover?' })).getByRole('button', { name: 'Remove cover' }))
    expect(remove).toHaveBeenCalledWith('/api/investec/transaction-links/7')
    await waitFor(() => expect(onUpdated).toHaveBeenCalled())
})

test('salary offers no cover', async () => {
    show({ ...credit, category: 'salary' })
    await userEvent.click(screen.getByRole('button', { name: 'Add cover' }))
    expect(screen.queryByRole('button', { name: 'Choose what this pays for' })).toBeNull()
    expect(screen.getByText("Salary can't cover a purchase.")).toBeTruthy()
})

test('sets and clears the waiting marker with a note', async () => {
    const patch = vi.spyOn(axios, 'patch').mockResolvedValue({ data: {} })
    show(debit)
    await userEvent.click(screen.getByRole('button', { name: 'Waiting to be covered' }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'Waiting to be covered' }))
    expect(patch).toHaveBeenLastCalledWith('/api/investec/transactions/1', { waiting_for_cover: true, waiting_for_cover_note: null })
    cleanup()
    show({ ...debit, waiting_for_cover: true })
    await userEvent.click(screen.getByRole('button', { name: 'Edit' }))
    await userEvent.type(await screen.findByLabelText('Who or what will pay'), 'Keean')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(patch).toHaveBeenLastCalledWith('/api/investec/transactions/1', { waiting_for_cover: true, waiting_for_cover_note: 'Keean' })
    await userEvent.click(screen.getByRole('checkbox', { name: 'Waiting to be covered' }))
    expect(patch).toHaveBeenLastCalledWith('/api/investec/transactions/1', { waiting_for_cover: false, waiting_for_cover_note: 'Keean' })
})
