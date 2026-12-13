import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ApprovalCard from './ApprovalCard'
import { approveTask, declineTask } from '../api'

vi.mock('../api', () => ({
  approveTask: vi.fn(() => Promise.resolve({})),
  declineTask: vi.fn(() => Promise.resolve({})),
  errorMessage: (err) => err.message,
}))

const booking = {
  message: 'Call Fade Bros to book a haircut on Mon Dec 14, afternoon',
  editable: true, date: '2026-12-14', time: 'afternoon',
}

afterEach(() => { cleanup(); vi.clearAllMocks() })

describe('ApprovalCard', () => {
  it('approves as planned when nothing was changed', async () => {
    const onDecided = vi.fn()
    render(<ApprovalCard taskId="t1" output={booking} onDecided={onDecided} />)
    fireEvent.click(screen.getByRole('button', { name: /Call now/ }))
    await waitFor(() => expect(onDecided).toHaveBeenCalledWith('approve'))
    expect(approveTask).toHaveBeenCalledWith('t1', undefined)
  })

  it('sends a changed day or time with the approval', async () => {
    render(<ApprovalCard taskId="t1" output={booking} />)
    fireEvent.click(screen.getByRole('button', { name: /Change day or time/ }))
    fireEvent.change(screen.getByLabelText('Time'), { target: { value: '5pm' } })
    fireEvent.click(screen.getByRole('button', { name: /Call with these changes/ }))
    await waitFor(() => expect(approveTask).toHaveBeenCalled())
    expect(approveTask).toHaveBeenCalledWith('t1', { date: '2026-12-14', time: '5pm' })
  })

  it("doesn't offer changes for calls without a time", () => {
    render(<ApprovalCard taskId="t1" output={{ message: 'Call Rogers', editable: false }} />)
    expect(screen.queryByRole('button', { name: /Change day or time/ })).toBeNull()
  })

  it('declines and shows errors', async () => {
    declineTask.mockRejectedValueOnce(new Error('This task isn\'t waiting for approval'))
    render(<ApprovalCard taskId="t1" output={booking} />)
    fireEvent.click(screen.getByRole('button', { name: /Don't call/ }))
    expect((await screen.findByRole('alert')).textContent).toBe("This task isn't waiting for approval")
  })
})
