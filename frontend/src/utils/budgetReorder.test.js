import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import { moveTo } from './budgetReorder.js'

describe('budgetReorder helpers', () => {
    it('moves an item down by one', () => {
        const list = ['a', 'b', 'c']
        assert.deepEqual(moveTo(list, 0, 1), ['b', 'a', 'c'])
    })

    it('moves an item up by one', () => {
        const list = ['a', 'b', 'c']
        assert.deepEqual(moveTo(list, 2, 1), ['a', 'c', 'b'])
    })

    it('does nothing when moving the first item up', () => {
        const list = ['a', 'b', 'c']
        assert.equal(moveTo(list, 0, -1), list)
    })

    it('does nothing when moving the last item down', () => {
        const list = ['a', 'b', 'c']
        assert.equal(moveTo(list, 2, 3), list)
    })

    it('does nothing for out-of-range indexes', () => {
        const list = ['a', 'b']
        assert.equal(moveTo(list, -1, 0), list)
        assert.equal(moveTo(list, 5, 0), list)
        assert.equal(moveTo(list, 0, 9), list)
        assert.equal(moveTo(list, 0, -1), list)
    })

    it('moves an item to an explicit position', () => {
        const list = ['a', 'b', 'c', 'd']
        assert.deepEqual(moveTo(list, 3, 1), ['a', 'd', 'b', 'c'])
        assert.deepEqual(moveTo(list, 0, 2), ['b', 'c', 'a', 'd'])
    })

    it('does nothing when the target equals the current index', () => {
        const list = ['a', 'b', 'c']
        assert.equal(moveTo(list, 1, 1), list)
    })

    it('does not mutate the original list', () => {
        const list = ['a', 'b', 'c']
        moveTo(list, 0, 1)
        assert.deepEqual(list, ['a', 'b', 'c'])
    })
})
