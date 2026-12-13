import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import AccountData from './AccountData'
import { deleteAccount } from '../api'

const logout = vi.fn()
vi.mock('../store/authStore', () => ({
  default: () => ({ user: { email: 'ada@example.com' }, logout }),
}))
vi.mock('../api', () => ({
  deleteAccount: vi.fn(() => Promise.resolve({})),
  exportData: vi.fn(() => Promise.resolve({})),
  errorMessage: (err) => err.message,
}))

afterEach(() => { cleanup(); vi.clearAllMocks() })

describe('Delete my account', () => {
  it('only deletes once the email is typed, then signs out', async () => {
    render(<AccountData />)
    fireEvent.click(screen.getByRole('button', { name: /Delete my account/ }))
    const confirm = screen.getByRole('button', { name: 'Delete everything' })
    expect(confirm.disabled).toBe(true)

    fireEvent.change(screen.getByLabelText(/to confirm/), { target: { value: 'someone@else.com' } })
    expect(confirm.disabled).toBe(true)
    fireEvent.change(screen.getByLabelText(/to confirm/), { target: { value: ' ADA@example.com ' } })
    expect(confirm.disabled).toBe(false)

    fireEvent.click(confirm)
    await waitFor(() => expect(logout).toHaveBeenCalled())
    expect(deleteAccount).toHaveBeenCalledWith(' ADA@example.com ')
  })
})
