import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import TaskHistory from './TaskHistory'
import { fetchTasks } from '../api'

vi.mock('../api', () => ({ fetchTasks: vi.fn() }))

const make = (n, text = `task ${n}`) => ({
  task_id: `t${n}`, request: text, status: 'completed', created_at: new Date(2026, 11, 1, 12, 60 - n).toISOString(),
})

beforeEach(() => vi.useFakeTimers())
afterEach(() => { cleanup(); vi.clearAllMocks(); vi.useRealTimers() })

describe('TaskHistory', () => {
  it('searches after typing stops and shows the matches', async () => {
    fetchTasks.mockResolvedValue([make(1, 'Book a haircut')])
    render(<TaskHistory tasks={[make(1, 'Book a haircut'), make(2, 'Table for 4')]} loading={false} onSelect={() => {}} />)
    fireEvent.change(screen.getByLabelText('Search your requests'), { target: { value: 'haircut' } })
    expect(fetchTasks).not.toHaveBeenCalled()  // debounced
    await act(async () => { await vi.advanceTimersByTimeAsync(300) })
    expect(fetchTasks).toHaveBeenCalledWith({ q: 'haircut', limit: 30 })
    expect(screen.queryByText('Table for 4')).toBeNull()
    expect(screen.getByText('Book a haircut')).toBeTruthy()
  })

  it('says when nothing matches and clears back to the list', async () => {
    fetchTasks.mockResolvedValue([])
    render(<TaskHistory tasks={[make(1)]} loading={false} onSelect={() => {}} />)
    fireEvent.change(screen.getByLabelText('Search your requests'), { target: { value: 'zzz' } })
    await act(async () => { await vi.advanceTimersByTimeAsync(300) })
    expect(screen.getByText('Nothing matches that.')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Clear search' }))
    expect(screen.getByText('task 1')).toBeTruthy()
  })

  it('loads older tasks from the last one shown', async () => {
    const page = Array.from({ length: 30 }, (_, i) => make(i + 1))
    fetchTasks.mockResolvedValue([make(99, 'an old one')])
    render(<TaskHistory tasks={page} loading={false} onSelect={() => {}} />)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Show older' })) })
    expect(fetchTasks).toHaveBeenCalledWith({ limit: 30, before: page[29].created_at })
    expect(screen.getByText('an old one')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Show older' })).toBeNull()  // a short page means no more
  })
})
