import { act, cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { Showcase } from './HomePage'

vi.mock('../components/JarvisOrb', () => ({ default: () => null }))
vi.mock('../components/ScrollStory', () => ({ default: () => null }))
vi.mock('../store/authStore', () => ({ default: (pick) => pick({ token: null }) }))

let onChange
beforeEach(() => {
  vi.useFakeTimers()
  globalThis.IntersectionObserver = class {
    constructor(cb) { onChange = cb }
    observe() {}
    disconnect() {}
  }
})
afterEach(() => { cleanup(); vi.useRealTimers(); delete globalThis.IntersectionObserver })

// Each typed character schedules the next one after a render, so advance in small steps.
async function play(ms) {
  for (let t = 0; t < ms; t += 50) await act(async () => { await vi.advanceTimersByTimeAsync(50) })
}

const typedLine = () => screen.getByRole('tabpanel').querySelector('p').textContent
const selected = () => screen.getAllByRole('tab').find((t) => t.getAttribute('aria-selected') === 'true').textContent

describe('One sentence. Any errand.', () => {
  it("doesn't play until it's on screen, then starts with Book", async () => {
    render(<MemoryRouter><Showcase /></MemoryRouter>)
    await play(20_000) // scrolling through the story above
    expect(selected()).toBe('Book')
    expect(typedLine().trim()).toBe('›')

    await act(async () => { onChange([{ isIntersecting: true }]) })
    await play(500)
    expect(selected()).toBe('Book')
    expect(typedLine()).toContain('Book me a')
  })

  it('moves to Reserve only after Book has played, and starts it from the beginning', async () => {
    render(<MemoryRouter><Showcase /></MemoryRouter>)
    await act(async () => { onChange([{ isIntersecting: true }]) })
    await play(5_000)
    expect(selected()).toBe('Book')
    await play(2_500)
    expect(selected()).toBe('Reserve')
    expect(typedLine()).not.toContain('Table for 4 Friday at 7pm, somewhere Italian')
  })

  it('pauses when scrolled away', async () => {
    render(<MemoryRouter><Showcase /></MemoryRouter>)
    await act(async () => { onChange([{ isIntersecting: true }]) })
    await play(300)
    await act(async () => { onChange([{ isIntersecting: false }]) })
    const paused = typedLine()
    await play(10_000)
    expect(typedLine()).toBe(paused)
    expect(selected()).toBe('Book')
  })
})
