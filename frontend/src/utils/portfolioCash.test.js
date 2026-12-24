import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import {
    accountValueWithCash,
    buyCashCost,
    netSellProceeds,
} from './portfolioCash.js'

describe('portfolio cash math', () => {
    it('subtracts disinvestment fees from sale proceeds', () => {
        assert.equal(netSellProceeds(2, 100, 8), 192)
    })

    it('adds buy costs to the cash spent', () => {
        assert.equal(buyCashCost(2, 100, 10), 210)
    })

    it('adds cash to holdings for account value', () => {
        assert.equal(accountValueWithCash(1000, 75), 1075)
    })
})
