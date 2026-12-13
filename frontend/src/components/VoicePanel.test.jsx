import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import VoicePanel from './VoicePanel'

const calls = [
  { call_id: 'a', purpose: 'book', direction: 'outbound', business: 'Fade Bros', status: 'booked' },
  { call_id: 'b', purpose: 'quote', direction: 'outbound', business: 'Oil Place', status: 'ended' },
  { call_id: 'c', purpose: 'screen', direction: 'inbound', caller_name: 'Maria', status: 'screened', category: 'appointment' },
]

vi.mock('../api', () => ({
  fetchCalls: vi.fn(() => Promise.resolve({ calls })),
  fetchCall: vi.fn((id) => Promise.resolve({ ...calls.find((c) => c.call_id === id), transcript: [] })),
  fetchScreening: vi.fn(() => Promise.resolve({ enabled: true, owner: true, number: null, rules: [] })),
  saveScreenRule: vi.fn(), deleteScreenRule: vi.fn(), hangUpCall: vi.fn(),
  errorMessage: (err) => err.message,
}))

afterEach(cleanup)

const listed = () => screen.getAllByRole('listitem').map((li) => li.textContent)

describe('Calls tab filters', () => {
  it('counts each kind and filters the list', async () => {
    render(<VoicePanel />)
    expect(await screen.findByRole('button', { name: /All\s*3/ })).toBeTruthy()
    expect(screen.getByRole('button', { name: /Jarvis's calls\s*2/ })).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: /Messages\s*1/ }))
    expect(listed().join(' ')).toContain('Maria')
    expect(listed().join(' ')).not.toContain('Fade Bros')

    fireEvent.click(screen.getByRole('button', { name: /Jarvis's calls/ }))
    expect(listed().join(' ')).toContain('Fade Bros')
    expect(listed().join(' ')).not.toContain('Maria')
  })
})
