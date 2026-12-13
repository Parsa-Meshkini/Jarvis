import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ErrorBoundary from './ErrorBoundary'

function Broken() {
  throw new Error('boom')
}

afterEach(() => { cleanup(); vi.restoreAllMocks() })

describe('ErrorBoundary', () => {
  it('renders its children when nothing is wrong', () => {
    render(<ErrorBoundary><p>Dashboard</p></ErrorBoundary>)
    expect(screen.getByText('Dashboard')).toBeTruthy()
  })

  it('shows a way out instead of a blank page', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {})
    // The thrown error is expected; keep jsdom from printing it as if it were a failure.
    const quiet = (event) => event.preventDefault()
    window.addEventListener('error', quiet)
    render(<ErrorBoundary><Broken /></ErrorBoundary>)
    expect(screen.getByRole('alert').textContent).toContain('Something went wrong')
    expect(screen.getByRole('button', { name: 'Reload' })).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Go home' }).getAttribute('href')).toBe('/')
    window.removeEventListener('error', quiet)
  })
})
