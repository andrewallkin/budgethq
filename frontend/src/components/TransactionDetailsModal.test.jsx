import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import axios from 'axios'
import TransactionDetailsModal from './TransactionDetailsModal'

vi.mock('./CoverEditor', () => ({ default: () => <div>Cover panel</div> }))
vi.mock('./ReceivingAccount', () => ({ default: () => null }))
vi.mock('./WaitingForCover', () => ({ default: () => null }))
vi.mock('./BlurredValue', () => ({ default: ({ children }) => <span>{children}</span> }))

const debit = {
    id: 3,
    account_id: 1,
    transaction_type: 'DEBIT',
    status: 'POSTED',
    amount: 344,
    uncovered_amount: 344,
    category: 'groceries',
    description: 'Seed purchase',
    transaction_date: '2027-01-02T00:00:00',
    linked_credits: [],
    splits: [],
    waiting_for_cover: false,
}

let onClose
beforeEach(() => {
    onClose = vi.fn()
})
afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
})

const show = (transaction, props = {}) =>
    render(
        <TransactionDetailsModal
            isOpen
            onClose={onClose}
            transaction={transaction}
            onTransactionUpdated={vi.fn()}
            primaryAccountId={1}
            {...props}
        />,
    )

test('saves and clears notes; warns on close when unsaved', async () => {
    const patch = vi.spyOn(axios, 'patch').mockResolvedValue({ data: {} })
    vi.spyOn(window, 'confirm').mockReturnValue(false)
    show(debit)
    expect(screen.queryByRole('button', { name: 'Save note' })).toBeNull()
    await userEvent.type(screen.getByLabelText('Note'), 'hello')
    await userEvent.click(screen.getByRole('button', { name: 'Save note' }))
    expect(patch).toHaveBeenCalledWith('/api/investec/transactions/3/note', { note: 'hello' })
    cleanup()
    show({ ...debit, note: 'hello' })
    await userEvent.clear(screen.getByLabelText('Note'))
    await userEvent.click(screen.getByRole('button', { name: 'Save note' }))
    expect(patch).toHaveBeenLastCalledWith('/api/investec/transactions/3/note', { note: null })
    cleanup()
    show(debit)
    await userEvent.type(screen.getByLabelText('Note'), 'draft')
    const closes = screen.getAllByRole('button', { name: 'Close' })
    await userEvent.click(closes[closes.length - 1])
    expect(onClose).not.toHaveBeenCalled()
    vi.mocked(window.confirm).mockReturnValue(true)
    await userEvent.click(closes[closes.length - 1])
    expect(onClose).toHaveBeenCalled()
})

test('shows note errors and character counter near the limit', async () => {
    vi.spyOn(axios, 'patch').mockRejectedValue({ response: { data: { detail: 'Too long' } } })
    show(debit)
    const long = 'x'.repeat(221)
    await userEvent.type(screen.getByLabelText('Note'), long)
    expect(screen.getByText('221/255')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Save note' }))
    expect((await screen.findByRole('alert')).textContent).toBe('Too long')
})

test('split editor opens alone and starts with an empty category', async () => {
    const put = vi.spyOn(axios, 'put').mockResolvedValue({})
    show(debit)
    await userEvent.click(screen.getByRole('button', { name: 'Split' }))
    expect(screen.getByLabelText('Split category 1').value).toBe('')
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    await userEvent.click(screen.getByRole('button', { name: 'Budget period' }))
    expect(screen.queryByLabelText('Split amount 1')).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    await userEvent.click(screen.getByRole('button', { name: 'Split' }))
    await userEvent.type(screen.getByLabelText('Split amount 1'), '344')
    await userEvent.click(screen.getByRole('button', { name: 'Save split' }))
    expect(screen.getByRole('alert').textContent).toContain('Choose a category')
    await userEvent.selectOptions(screen.getByLabelText('Split category 1'), 'groceries')
    await userEvent.click(screen.getByRole('button', { name: 'Save split' }))
    await waitFor(() =>
        expect(put).toHaveBeenCalledWith('/api/investec/transactions/3/splits', {
            splits: [{ amount: 344, category: 'groceries' }],
        }),
    )
})

test('existing split shows as a summary until edit is chosen', () => {
    show({
        ...debit,
        splits: [
            { category: 'groceries', amount: 200 },
            { category: 'household_home', amount: 144 },
        ],
    })
    expect(screen.getByRole('button', { name: 'Edit' })).toBeTruthy()
    expect(screen.queryByLabelText('Split amount 1')).toBeNull()
})