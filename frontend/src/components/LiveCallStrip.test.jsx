import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import LiveCallStrip from './LiveCallStrip'
import { fetchActiveCalls, hangUpCall } from '../api'

vi.mock('../api', () => ({
  fetchActiveCalls: vi.fn(),
  hangUpCall: vi.fn(() => Promise.resolve({})),
  errorMessage: (err) => err.message,
}))

const live = (extra = {}) => ({
  call_id: 'c1', purpose: 'book', business: 'Fade Bros', direction: 'outbound', status: 'in-progress',
  created_at: new Date().toISOString(), last_message: 'Do you have anything at 3?', ...extra,
})

afterEach(() => { cleanup(); vi.clearAllMocks() })

describe('LiveCallStrip', () => {
  it('shows nothing without a live call', async () => {
    fetchActiveCalls.mockResolvedValue({ active_calls: [] })
    const { container } = render(<LiveCallStrip onOpen={() => {}} />)
    await act(async () => {})
    expect(container.textContent).toBe('')
  })

  it('shows the call and hangs up', async () => {
    fetchActiveCalls.mockResolvedValue({ active_calls: [live()] })
    render(<LiveCallStrip onOpen={() => {}} />)
    expect(await screen.findByText('Booking with Fade Bros')).toBeTruthy()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Hang up' })) })
    expect(hangUpCall).toHaveBeenCalledWith('c1')
    expect(screen.queryByText('Booking with Fade Bros')).toBeNull()
  })

  it('shows why a hang-up failed and keeps the call', async () => {
    fetchActiveCalls.mockResolvedValue({ active_calls: [live()] })
    hangUpCall.mockRejectedValueOnce(new Error('That call has already ended'))
    render(<LiveCallStrip onOpen={() => {}} />)
    await screen.findByText('Booking with Fade Bros')
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Hang up' })) })
    expect(screen.getByText('That call has already ended')).toBeTruthy()
    expect(screen.getByText('Booking with Fade Bros')).toBeTruthy()
  })

  it("doesn't offer hang up on calls coming in to your number", async () => {
    fetchActiveCalls.mockResolvedValue({ active_calls: [live({ direction: 'inbound', purpose: 'screen', business: '+16475550199' })] })
    render(<LiveCallStrip onOpen={() => {}} />)
    await screen.findByText(/Screening a call from/)
    expect(screen.queryByRole('button', { name: 'Hang up' })).toBeNull()
  })
})
