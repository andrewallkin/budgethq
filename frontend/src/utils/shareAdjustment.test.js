import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import { formatSignedShareDelta, hasShareCountChange, shareCountDelta } from './shareAdjustment.js'

const formatNumber = (value) => Number(value).toFixed(4).replace(/\.?0+$/, '')

describe('shareCountDelta', () => {
    it('returns a positive delta when the new total is higher', () => {
        assert.equal(Number(shareCountDelta(82.4377, 82.4512).toFixed(4)), 0.0135)
    })

    it('returns a negative delta when the new total is lower', () => {
        assert.equal(Number(shareCountDelta(114.6275, 114.62).toFixed(4)), -0.0075)
    })
})

describe('hasShareCountChange', () => {
    it('is false when the new total matches the current holding', () => {
        assert.equal(hasShareCountChange(82.4377, 82.4377), false)
    })
})

describe('formatSignedShareDelta', () => {
    it('prefixes gains with plus and losses with a minus sign', () => {
        assert.equal(formatSignedShareDelta(0.0135, formatNumber), '+0.0135')
        assert.equal(formatSignedShareDelta(-0.0041, formatNumber), '−0.0041')
    })
})
