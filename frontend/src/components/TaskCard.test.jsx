import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import TaskCard from './TaskCard'
import { declineTask, sendCommand } from '../api'

vi.mock('../api', () => ({
  sendCommand: vi.fn(() => Promise.resolve({ task_id: 'new-task' })),
  declineTask: vi.fn(() => Promise.resolve({})),
  approveTask: vi.fn(),
  errorMessage: (err) => err.message,
  waitingOnCall: () => false,
}))

afterEach(() => { cleanup(); vi.clearAllMocks() })

const task = (status, steps = []) => ({ task_id: 't1', request: 'Book a haircut', status, steps, created_at: '2026-12-13T08:00:00Z' })

describe('TaskCard', () => {
  it('offers Try again on failed tasks and starts a new one', async () => {
    const onTaskStarted = vi.fn()
    render(<TaskCard task={task('failed')} onTaskStarted={onTaskStarted} />)
    fireEvent.click(screen.getByRole('button', { name: /Try again/ }))
    await waitFor(() => expect(onTaskStarted).toHaveBeenCalledWith('new-task'))
    expect(sendCommand).toHaveBeenCalledWith('Book a haircut')
  })

  it("doesn't offer Try again on finished or running tasks", () => {
    for (const status of ['completed', 'executing', 'awaiting_approval']) {
      render(<TaskCard task={task(status)} onTaskStarted={() => {}} />)
      expect(screen.queryByRole('button', { name: /Try again/ })).toBeNull()
      cleanup()
    }
  })

  it('shows when a scheduled call goes out and can cancel it', async () => {
    const onDecided = vi.fn()
    const steps = [{ status: 'scheduled', tool: 'call_business',
      output: { status: 'scheduled', message: 'Outside calling hours, Jarvis will call at 8am tomorrow' } }]
    render(<TaskCard task={task('scheduled', steps)} onDecided={onDecided} />)
    expect(screen.getAllByText('Outside calling hours, Jarvis will call at 8am tomorrow').length).toBeGreaterThan(0)
    fireEvent.click(screen.getByRole('button', { name: "Don't call" }))
    await waitFor(() => expect(onDecided).toHaveBeenCalled())
    expect(declineTask).toHaveBeenCalledWith('t1')
  })
})
