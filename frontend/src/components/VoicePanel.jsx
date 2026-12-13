import { PhoneIncoming, PhoneOutgoing } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { fetchCall, fetchCalls } from '../api'
import { holdPhase, offerText } from '../lib/callPhase'
import StatusBadge from './StatusBadge'

/** Runs `fn` now and then every `ms`, stopping when deps change or on unmount. */
function usePolling(fn, ms, deps) {
  useEffect(() => {
    let alive = true
    let timer
    const tick = async () => {
      await fn(() => alive)
      if (alive) timer = setTimeout(tick, ms)
    }
    tick()
    return () => { alive = false; clearTimeout(timer) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps)
}

function Transcript({ callId }) {
  const [call, setCall] = useState(null)
  const end = useRef(null)

  usePolling(async (alive) => {
    try {
      const data = await fetchCall(callId)
      if (alive()) setCall(data)
    } catch { /* keep the last snapshot */ }
  }, 1500, [callId])

  useEffect(() => { end.current?.scrollIntoView({ block: 'nearest' }) }, [call?.transcript?.length])

  if (!call) return <div className="h-40 animate-pulse rounded-2xl bg-ink-800/60" />
  const other = call.direction === 'inbound' ? 'Caller' : call.business || 'Business'
  const phase = holdPhase(call)
  return (
    <div className="card overflow-hidden">
      <div className="flex items-center justify-between gap-3 border-b border-ink-700/60 px-4 py-3">
        <div className="min-w-0">
          <p className="truncate text-sm font-medium text-ink-100">{call.business || 'Phone call'}</p>
          <p className="text-xs text-ink-400">
            {phase
              ? <span className="font-mono tabular-nums text-brand-cyan">{phase}</span>
              : <>{call.service ? `${call.service} · ` : ''}{call.booked_time ? `booked for ${call.booked_time}` : call.direction}</>}
          </p>
        </div>
        <StatusBadge status={call.status} />
      </div>
      {(call.summary || call.answer || call.offers?.length > 0) && (
        <div className="space-y-1 border-b border-ink-700/60 bg-ink-850 px-4 py-3 text-sm">
          {call.answer && <p className="text-ink-100"><span className="font-medium">Answer:</span> {call.answer}</p>}
          {call.offers?.map((offer, i) => (
            <p key={i} className="text-ink-100"><span className="font-medium">Offer:</span> {offerText(offer)}</p>
          ))}
          {call.summary && <p className="text-ink-300">{call.summary}</p>}
        </div>
      )}
      <div className="max-h-[28rem] space-y-3 overflow-y-auto p-4" aria-live="polite">
        {call.transcript.length === 0 && <p className="text-sm text-ink-500">Waiting for someone to pick up…</p>}
        {call.transcript.map((turn, i) => {
          const jarvis = turn.role === 'assistant'
          return (
            <div key={i} className={`flex ${jarvis ? '' : 'justify-end'}`}>
              <div className={`max-w-[85%] rounded-2xl px-3.5 py-2 text-sm leading-relaxed text-ink-100
                ${jarvis ? 'rounded-tl-sm bg-ink-800' : 'rounded-tr-sm bg-brand/15'}`}>
                <span className="mb-0.5 block text-xs font-medium text-ink-400">{jarvis ? 'Jarvis' : other}</span>
                {turn.content}
              </div>
            </div>
          )
        })}
        <div ref={end} />
      </div>
    </div>
  )
}

export default function VoicePanel() {
  const [calls, setCalls] = useState(null)
  const [selected, setSelected] = useState(null)

  usePolling(async (alive) => {
    try {
      const data = await fetchCalls()
      if (alive()) setCalls(data.calls)
    } catch {
      if (alive()) setCalls((c) => c ?? [])
    }
  }, 2500, [])

  if (calls === null) return <div className="h-32 animate-pulse rounded-2xl bg-ink-800/60" />
  if (!calls.length) {
    return (
      <div className="card flex flex-col items-center gap-2 px-6 py-14 text-center">
        <PhoneOutgoing className="text-ink-500" />
        <p className="font-medium text-ink-200">No calls yet</p>
        <p className="max-w-sm text-sm text-ink-400">
          When Jarvis phones a business for you, you can follow the conversation here as it happens.
        </p>
      </div>
    )
  }

  const current = selected || calls[0].call_id
  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,18rem)_1fr]">
      <ul className="space-y-2">
        {calls.map((call) => {
          const Icon = call.direction === 'inbound' ? PhoneIncoming : PhoneOutgoing
          return (
            <li key={call.call_id}>
              <button type="button" onClick={() => setSelected(call.call_id)} aria-current={current === call.call_id || undefined}
                className={`w-full rounded-xl border px-4 py-3 text-left transition-colors
                  ${current === call.call_id ? 'border-brand/50 bg-brand/5' : 'border-ink-700/70 bg-ink-900 hover:border-ink-600'}`}>
                <div className="flex items-center justify-between gap-2">
                  <span className="flex min-w-0 items-center gap-2 text-sm font-medium text-ink-100">
                    <Icon size={14} className="shrink-0 text-ink-400" />
                    <span className="truncate">{call.business || 'Call'}</span>
                  </span>
                  <StatusBadge status={call.status} />
                </div>
                {(holdPhase(call) || call.last_message) && (
                  <p className="mt-1 truncate text-xs text-ink-400">{holdPhase(call) || call.last_message}</p>
                )}
              </button>
            </li>
          )
        })}
      </ul>
      <Transcript callId={current} />
    </div>
  )
}
