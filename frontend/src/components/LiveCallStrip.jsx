import { ChevronRight, PhoneOff } from 'lucide-react'
import { useEffect, useState } from 'react'
import { errorMessage, fetchActiveCalls, hangUpCall } from '../api'
import { clock, holdPhase } from '../lib/callPhase'
import SignalMark from './SignalMark'

const VERB = {
  book: 'Booking with', inquire: 'Asking', cancel: 'Cancelling with', reschedule: 'Rescheduling with',
  stock: 'Checking stock with', hold: 'Getting you a person at', bills: 'Asking for a better deal from',
  screen: 'Screening a call from',
}

/** Shown on every screen while Jarvis is on the phone. */
export default function LiveCallStrip({ onOpen }) {
  const [call, setCall] = useState(null)
  const [ending, setEnding] = useState(false)
  const [error, setError] = useState('')
  const [, tick] = useState(0)

  useEffect(() => {
    let alive = true
    const load = () => fetchActiveCalls()
      .then((d) => alive && setCall(d.active_calls?.[0] || null))
      .catch(() => {})
    load()
    const poll = setInterval(load, 3000)
    const clock = setInterval(() => tick((n) => n + 1), 1000)
    return () => { alive = false; clearInterval(poll); clearInterval(clock) }
  }, [])

  if (!call) return null
  const phase = holdPhase(call)

  const hangUp = async () => {
    setEnding(true)
    setError('')
    try {
      await hangUpCall(call.call_id)
      setCall(null)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setEnding(false)
    }
  }

  return (
    <div className="animate-fade-up space-y-1">
      <div className="flex w-full items-center gap-2 rounded-2xl border border-brand-cyan/30 bg-brand-cyan/10 pr-2 transition-colors hover:border-brand-cyan/60">
        <button type="button" onClick={onOpen} className="flex min-w-0 flex-1 items-center gap-3 px-4 py-3 text-left">
          <span className="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-brand text-white">
            <SignalMark live className="h-5 w-5" />
          </span>
          <span className="min-w-0 flex-1">
            <span className="block text-sm font-medium text-ink-100">
              {call.purpose === 'briefing'
                ? 'Reading you your morning briefing'
                : `${VERB[call.purpose] || 'On the phone with'} ${call.business || 'a business'}`}
            </span>
            <span className="block truncate text-xs text-ink-300">
              {phase || (call.last_message ? `“${call.last_message}”` : 'Ringing…')}
            </span>
          </span>
          <span className="font-mono text-xs tabular-nums text-ink-300">{clock(call.created_at)}</span>
          <ChevronRight size={16} className="text-ink-400" />
        </button>
        {call.direction !== 'inbound' && (
          <button type="button" onClick={hangUp} disabled={ending} aria-label="Hang up"
            title="Hang up, Jarvis won't call anyone else for this"
            className="btn shrink-0 gap-1.5 bg-bad px-3 py-2 text-sm text-white hover:bg-bad/90 disabled:opacity-50">
            <PhoneOff size={15} /> <span className="hidden sm:inline">{ending ? 'Ending…' : 'Hang up'}</span>
          </button>
        )}
      </div>
      {error && <p className="px-1 text-xs text-bad">{error}</p>}
    </div>
  )
}
