import { FlaskConical, ShieldAlert, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { fetchIntegrations } from '../api'

const LABELS = { ai: 'AI planning', maps: 'Maps search', calendar: 'Calendar', calls: 'Phone calls' }

/** Tells the user which tools are running in simulated mode, so stub results are never mistaken for real ones. */
export default function IntegrationNotice() {
  const [missing, setMissing] = useState([])
  const [unsigned, setUnsigned] = useState(false)
  const [hidden, setHidden] = useState(() => sessionStorage.getItem('jarvis_hide_integrations') === '1')

  useEffect(() => {
    fetchIntegrations()
      .then((flags) => {
        setMissing(Object.keys(LABELS).filter((k) => !flags[k]))
        setUnsigned(flags.calls && flags.webhook_signatures === false)
      })
      .catch(() => {})
  }, [])

  // Not dismissible: this one is a security problem, not a reminder.
  const warning = unsigned && (
    <p role="alert" className="flex items-start gap-3 rounded-xl border border-bad/30 bg-bad/5 px-4 py-3 text-sm text-ink-200">
      <ShieldAlert size={16} className="mt-0.5 shrink-0 text-bad" />
      <span>
        Twilio signature checks are off (<code className="font-mono text-xs">VALIDATE_TWILIO_SIGNATURE=false</code>),
        so anyone who finds your public URL can fake call events. Turn it back on unless you're testing.
      </span>
    </p>
  )
  if (hidden || !missing.length) return warning || null
  const aiMissing = missing.includes('ai')

  return (
    <>
    {warning}
    <div className={`flex items-start gap-3 rounded-xl border px-4 py-3 text-sm
      ${aiMissing ? 'border-bad/30 bg-bad/5' : 'border-warn/25 bg-warn/5'}`}>
      <FlaskConical size={16} className={`mt-0.5 shrink-0 ${aiMissing ? 'text-bad' : 'text-warn'}`} />
      <p className="flex-1 text-ink-300">
        {aiMissing
          ? 'AI planning is not configured (OPENAI_API_KEY), so commands will fail. '
          : ''}
        <span className="text-ink-200">Simulated:</span> {missing.filter((k) => k !== 'ai').map((k) => LABELS[k]).join(', ') || 'none'}.
        {' '}Those steps return sample results until their keys are added to <code className="font-mono text-xs">.env</code>.
      </p>
      <button type="button" className="text-ink-500 hover:text-ink-200" aria-label="Dismiss"
        onClick={() => { sessionStorage.setItem('jarvis_hide_integrations', '1'); setHidden(true) }}>
        <X size={16} />
      </button>
    </div>
    </>
  )
}
