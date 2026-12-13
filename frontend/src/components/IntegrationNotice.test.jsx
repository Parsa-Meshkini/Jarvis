import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import IntegrationNotice from './IntegrationNotice'
import { fetchIntegrations } from '../api'

vi.mock('../api', () => ({ fetchIntegrations: vi.fn() }))

const all = { ai: true, maps: true, calendar: true, calls: true, webhook_signatures: true }

afterEach(() => { cleanup(); vi.clearAllMocks(); sessionStorage.clear() })

describe('IntegrationNotice', () => {
  it('says nothing when everything is set up', async () => {
    fetchIntegrations.mockResolvedValue(all)
    const { container } = render(<IntegrationNotice />)
    await Promise.resolve()
    expect(container.textContent).toBe('')
  })

  it('lists simulated tools', async () => {
    fetchIntegrations.mockResolvedValue({ ...all, maps: false })
    render(<IntegrationNotice />)
    expect((await screen.findByText(/Simulated:/)).parentElement.textContent).toContain('Maps search')
  })

  it('warns, even if dismissed, when Twilio signature checks are off', async () => {
    sessionStorage.setItem('jarvis_hide_integrations', '1')
    fetchIntegrations.mockResolvedValue({ ...all, webhook_signatures: false })
    render(<IntegrationNotice />)
    expect((await screen.findByRole('alert')).textContent).toContain('signature checks are off')
  })

  it("doesn't warn about signatures without Twilio", async () => {
    fetchIntegrations.mockResolvedValue({ ...all, calls: false, webhook_signatures: false })
    render(<IntegrationNotice />)
    await screen.findByText(/Simulated:/)
    expect(screen.queryByRole('alert')).toBeNull()
  })
})
