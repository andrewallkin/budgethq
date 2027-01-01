import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import { summarizeAccountBalances } from './accountBalances.js'

describe('summarizeAccountBalances', () => {
    it('splits Investec and manual accounts by their stored type', () => {
        const result = summarizeAccountBalances(
            [
                { id: 1, account_name: 'Cheque', current_balance: 10000, is_active: true, account_type: 'transactional' },
                { id: 2, reference_name: 'Car', current_balance: -50000, is_active: true, account_type: 'loan' },
            ],
            [
                { id: 9, name: 'Savings', balance: 2000, account_type: 'savings' },
                { id: 8, name: 'Personal', balance: 3000, account_type: 'loan' },
            ],
        )

        assert.equal(result.cashTotal, 12000)
        assert.equal(result.liabilityTotal, 53000)
        assert.equal(result.loanCount, 2)
        assert.deepEqual(result.cashAccounts.map((row) => row.id), ['investec-1', 'manual-9'])
        assert.deepEqual(result.loanAccounts.map((row) => row.id), ['investec-2', 'manual-8'])
        assert.equal(result.loanAccounts[0].name, 'Car')
        assert.equal(result.loanAccounts[0].value, 50000)
    })

    it('goes by the type, not the name', () => {
        const result = summarizeAccountBalances(
            [{ id: 1, product_name: 'Vehicle finance', current_balance: 40000, is_active: true, account_type: 'savings' }],
            [],
        )
        assert.equal(result.cashTotal, 40000)
        assert.equal(result.loanCount, 0)
    })

    it('excludes inactive Investec accounts', () => {
        const result = summarizeAccountBalances(
            [
                { id: 1, account_name: 'Live', current_balance: 100, is_active: true },
                { id: 2, account_name: 'Dead', current_balance: 999, is_active: false },
            ],
            [],
        )
        assert.equal(result.cashTotal, 100)
        assert.equal(result.cashAccounts.length, 1)
    })

    it('copes with empty lists and missing balances', () => {
        const empty = summarizeAccountBalances(null, undefined)
        assert.deepEqual([empty.cashTotal, empty.liabilityTotal, empty.loanCount], [0, 0, 0])
        const blank = summarizeAccountBalances([{ id: 1, is_active: true }], [{ id: 2, name: 'Manual' }])
        assert.equal(blank.cashTotal, 0)
        assert.equal(blank.cashAccounts.length, 2)
        assert.deepEqual(blank.withoutType, ['Investec', 'Manual'])
    })
})
