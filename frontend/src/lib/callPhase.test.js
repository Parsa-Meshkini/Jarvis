import { describe, expect, it } from 'vitest'
import { holdPhase, offerText } from './callPhase'

describe('offerText', () => {
  it('reads like a sentence', () => {
    expect(offerText({ price: '$55/month' })).toBe('$55/month')
    expect(offerText({ price: '$55/month', term: '12 months', conditions: '2-year term' }))
      .toBe('$55/month for 12 months (2-year term)')
  })
})

describe('holdPhase', () => {
  it('describes hold-for-me phases and nothing else', () => {
    expect(holdPhase({ status: 'in-menu' })).toBe('In the menu')
    expect(holdPhase({ status: 'on-hold' })).toBe('On hold')
    expect(holdPhase({ status: 'on-hold', on_hold_since: new Date(Date.now() - 65_000).toISOString() }))
      .toMatch(/^On hold 1:0[5-6]$/)
    expect(holdPhase({ status: 'transferring' })).toBe('Human answered, calling you')
    expect(holdPhase({ status: 'calling' })).toBeNull()
    expect(holdPhase(null)).toBeNull()
  })
})
