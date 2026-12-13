import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import UpcomingPanel from './UpcomingPanel'
import { saveBookingNotes, startRepeating, stopRepeating } from '../api'

const booking = {
  booking_id: 'b1', kind: 'appointment', business: 'Smile Dental', service: 'cleaning',
  date: '2026-12-21', time: '10am', status: 'confirmed', notes: null, repeat_every_weeks: null,
}

vi.mock('../api', () => ({
  fetchBookings: vi.fn(() => Promise.resolve([booking])),
  saveBookingNotes: vi.fn((id, notes) => Promise.resolve({ ...booking, notes: notes.trim() || null })),
  startRepeating: vi.fn((id, weeks) => Promise.resolve({ ...booking, repeat_every_weeks: weeks })),
  stopRepeating: vi.fn(() => Promise.resolve({ ...booking, repeat_every_weeks: null })),
  cancelBooking: vi.fn(), rescheduleBooking: vi.fn(),
  fetchCalendarFeed: vi.fn(), resetCalendarFeed: vi.fn(),
  errorMessage: (err) => err.message,
}))

afterEach(() => { cleanup(); vi.clearAllMocks() })

describe('Upcoming booking card', () => {
  it('capitalises the title', async () => {
    render(<UpcomingPanel onTaskStarted={() => {}} />)
    expect(await screen.findByText(/Cleaning at Smile Dental/)).toBeTruthy()
  })

  it('adds a note', async () => {
    render(<UpcomingPanel onTaskStarted={() => {}} />)
    fireEvent.click(await screen.findByRole('button', { name: /Add a note/ }))
    fireEvent.change(screen.getByLabelText('Note for this booking'), { target: { value: 'Bring my insurance card' } })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Save' })) })
    expect(saveBookingNotes).toHaveBeenCalledWith('b1', 'Bring my insurance card')
    expect(screen.getByText('Bring my insurance card')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Edit' })).toBeTruthy()
  })

  it('turns repeating on and off', async () => {
    render(<UpcomingPanel onTaskStarted={() => {}} />)
    fireEvent.click(await screen.findByRole('button', { name: /Repeat…/ }))
    fireEvent.change(screen.getByLabelText('Every'), { target: { value: '6' } })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Save' })) })
    expect(startRepeating).toHaveBeenCalledWith('b1', 6)
    expect(screen.getByText(/Every 6 weeks/)).toBeTruthy()

    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Stop repeating' })) })
    expect(stopRepeating).toHaveBeenCalledWith('b1')
    await waitFor(() => expect(screen.queryByText(/Every 6 weeks/)).toBeNull())
    expect(screen.getByRole('button', { name: /Repeat…/ })).toBeTruthy()
  })
})
