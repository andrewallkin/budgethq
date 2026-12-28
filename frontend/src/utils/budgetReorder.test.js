import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import { moveItem, moveTo } from './budgetReorder.js'

describe('budgetReorder helpers', () => {
    it('moves an item down', () => {
        const list = ['a', 'b', 'c']
        assert.deepEqual(moveItem(list, 0, 'down'), ['b', 'a', 'c'])
    })

    it('moves an item up', () => {
        const list = ['a', 'b', 'c']
        assert.deepEqual(moveItem(list, 2, 'up'), ['a', 'c', 'b'])
    })

    it('does nothing when moving the first item up', () => {
        const list = ['a', 'b', 'c']
        assert.equal(moveItem(list, 0, 'up'), list)
    })

    it('does nothing when moving the last item down', () => {
        const list = ['a', 'b', 'c']
        assert.equal(moveItem(list, 2, 'down'), list)
    })

    it('does nothing for out-of-range indexes', () => {
        const list = ['a', 'b']
        assert.equal(moveItem(list, -1, 'up'), list)
        assert.equal(moveItem(list, 5, 'down'), list)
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
        moveItem(list, 0, 'down')
        assert.deepEqual(list, ['a', 'b', 'c'])
    })
})
