import { describe, expect, it } from 'vitest'
import { TERMINAL, errorMessage, waitingOnCall } from './api'

describe('errorMessage', () => {
  it('uses the API detail when there is one', () => {
    expect(errorMessage({ response: { data: { detail: 'Too many sign-in attempts' } } })).toBe('Too many sign-in attempts')
    expect(errorMessage({ response: { data: { detail: [{ msg: 'Value error, Enter a valid email address' }] } } }))
      .toBe('Enter a valid email address')
  })

  it('falls back when there is nothing useful', () => {
    expect(errorMessage({}, 'Could not save')).toBe('Could not save')
  })
})

describe('task polling', () => {
  it('stops for tasks waiting on the user, including scheduled calls', () => {
    for (const status of ['completed', 'failed', 'awaiting_approval', 'scheduled']) expect(TERMINAL).toContain(status)
    expect(TERMINAL).not.toContain('executing')
  })

  it('keeps going while a call is still live', () => {
    expect(waitingOnCall({ steps: [{ status: 'deferred' }] })).toBe(true)
    expect(waitingOnCall({ steps: [{ status: 'completed', output: { status: 'calling' } }] })).toBe(true)
    expect(waitingOnCall({ steps: [{ status: 'completed', output: { status: 'booked' } }] })).toBe(false)
    expect(waitingOnCall(null)).toBeFalsy()
  })
})
