import { Ban, PhoneForwarded, PhoneIncoming, PhoneOutgoing, ShieldCheck } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { errorMessage, fetchCall, fetchCalls, saveScreenRule } from '../api'
import { holdPhase, offerText } from '../lib/callPhase'
import ScreeningRules from './ScreeningRules'
import StatusBadge, { Spinner } from './StatusBadge'

const CATEGORY = {
  appointment: ['Appointment', 'text-brand-soft bg-brand/10'],
  delivery: ['Delivery', 'text-brand-cyan bg-brand-cyan/10'],
  business: ['Business', 'text-ink-200 bg-ink-700/60'],
  personal: ['Personal', 'text-ok bg-ok/10'],
  spam: ['Likely spam', 'text-bad bg-bad/10'],
}

function CategoryTag({ category }) {
  if (!CATEGORY[category]) return null
  const [label, style] = CATEGORY[category]
  return <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${style}`}>{label}</span>
}

/** Who called, why and their message, plus allow / block buttons for the number. */
function ScreenedDetails({ call, onRuleSaved }) {
  const [busy, setBusy] = useState('')
  const [note, setNote] = useState('')

  const decide = async (action) => {
    setBusy(action)
    setNote('')
    try {
      await saveScreenRule(call.caller, action, call.caller_name || undefined)
      setNote(action === 'allow' ? 'Next time this number is put straight through.' : 'This number is blocked now.')
      onRuleSaved?.()
    } catch (err) {
      setNote(errorMessage(err))
    } finally {
      setBusy('')
    }
  }

  const rows = [
    ['From', [call.caller_name, call.caller].filter(Boolean).join(' · ') || 'Unknown number'],
    ['Reason', call.reason],
    ['Message', call.message],
    ['Call back on', call.callback],
  ].filter(([, value]) => value)

  return (
    <div className="space-y-3 border-b border-ink-700/60 bg-ink-850 px-4 py-3 text-sm">
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
        {rows.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-ink-400">{label}</dt>
            <dd className="text-ink-100">{value}</dd>
          </div>
        ))}
      </dl>
      {call.summary && <p className="text-ink-300">{call.summary}</p>}
      {call.caller && (
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className="btn-ghost px-3 py-1.5 text-xs" disabled={!!busy} onClick={() => decide('allow')}>
            {busy === 'allow' ? <Spinner className="h-3 w-3" /> : <PhoneForwarded size={14} />} Always put through
          </button>
          <button type="button" className="btn-ghost px-3 py-1.5 text-xs hover:text-bad" disabled={!!busy}
            onClick={() => decide('block')}>
            {busy === 'block' ? <Spinner className="h-3 w-3" /> : <Ban size={14} />} Block number
          </button>
          {note && <p className="text-xs text-ink-400" role="status">{note}</p>}
        </div>
      )}
    </div>
  )
}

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

function Transcript({ callId, onRuleSaved }) {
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
  const screened = call.purpose === 'screen'
  const other = call.direction === 'inbound' ? call.caller_name || 'Caller' : call.business || 'Business'
  const phase = holdPhase(call)
  return (
    <div className="card overflow-hidden">
      <div className="flex items-center justify-between gap-3 border-b border-ink-700/60 px-4 py-3">
        <div className="min-w-0">
          <p className="truncate text-sm font-medium text-ink-100">
            {screened ? call.caller_name || call.caller || 'Unknown caller' : call.business || 'Phone call'}
          </p>
          <p className="flex items-center gap-2 text-xs text-ink-400">
            {screened
              ? <><ShieldCheck size={12} /> Screened by Jarvis <CategoryTag category={call.category} /></>
              : phase
              ? <span className="font-mono tabular-nums text-brand-cyan">{phase}</span>
              : <>{call.service ? `${call.service} · ` : ''}{call.booked_time ? `booked for ${call.booked_time}` : call.direction}</>}
          </p>
        </div>
        <StatusBadge status={call.status} />
      </div>
      {screened && <ScreenedDetails call={call} onRuleSaved={onRuleSaved} />}
      {!screened && (call.summary || call.answer || call.offers?.length > 0) && (
        <div className="space-y-1 border-b border-ink-700/60 bg-ink-850 px-4 py-3 text-sm">
          {call.answer && <p className="text-ink-100"><span className="font-medium">Answer:</span> {call.answer}</p>}
          {call.offers?.map((offer, i) => (
            <p key={i} className="text-ink-100"><span className="font-medium">Offer:</span> {offerText(offer)}</p>
          ))}
          {call.summary && <p className="text-ink-300">{call.summary}</p>}
        </div>
      )}
      <div className="max-h-[28rem] space-y-3 overflow-y-auto p-4" aria-live="polite">
        {call.transcript.length === 0 && (
          <p className="text-sm text-ink-500">{screened ? 'Nothing was said on this call.' : 'Waiting for someone to pick up…'}</p>
        )}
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
  const [rulesVersion, setRulesVersion] = useState(0)
  const [filter, setFilter] = useState('all')
  const onRuleSaved = () => setRulesVersion((v) => v + 1)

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
      <>
        <div className="card flex flex-col items-center gap-2 px-6 py-14 text-center">
          <PhoneOutgoing className="text-ink-500" />
          <p className="font-medium text-ink-200">No calls yet</p>
          <p className="max-w-sm text-sm text-ink-400">
            When Jarvis phones a business for you, or answers a call for you, you can follow the conversation here.
          </p>
        </div>
        <ScreeningRules version={rulesVersion} />
      </>
    )
  }

  const groups = {
    all: calls,
    outgoing: calls.filter((c) => c.purpose !== 'screen'),
    messages: calls.filter((c) => c.purpose === 'screen'),
  }
  const shown = groups[filter].length ? groups[filter] : calls
  const current = shown.some((c) => c.call_id === selected) ? selected : shown[0].call_id
  return (
    <>
    {groups.messages.length > 0 && groups.outgoing.length > 0 && (
      <div role="group" aria-label="Show calls" className="mb-3 flex flex-wrap gap-2">
        {[['all', 'All'], ['outgoing', "Jarvis's calls"], ['messages', 'Messages']].map(([id, label]) => (
          <button key={id} type="button" onClick={() => setFilter(id)} aria-pressed={filter === id}
            className={`rounded-full border px-3 py-1.5 text-xs transition-colors
              ${filter === id ? 'border-brand/50 bg-brand/10 text-ink-100' : 'border-ink-700 text-ink-300 hover:border-ink-500'}`}>
            {label} <span className="text-ink-500">{groups[id].length}</span>
          </button>
        ))}
      </div>
    )}
    <div className="grid gap-4 lg:grid-cols-[minmax(0,18rem)_1fr]">
      <ul className="space-y-2">
        {shown.map((call) => {
          const screened = call.purpose === 'screen'
          const Icon = screened ? ShieldCheck : call.direction === 'inbound' ? PhoneIncoming : PhoneOutgoing
          const title = screened ? call.caller_name || call.caller || 'Unknown caller' : call.business || 'Call'
          const preview = screened ? call.reason || call.message || call.last_message : holdPhase(call) || call.last_message
          return (
            <li key={call.call_id}>
              <button type="button" onClick={() => setSelected(call.call_id)} aria-current={current === call.call_id || undefined}
                className={`w-full rounded-xl border px-4 py-3 text-left transition-colors
                  ${current === call.call_id ? 'border-brand/50 bg-brand/5' : 'border-ink-700/70 bg-ink-900 hover:border-ink-600'}`}>
                <div className="flex items-center justify-between gap-2">
                  <span className="flex min-w-0 items-center gap-2 text-sm font-medium text-ink-100">
                    <Icon size={14} className="shrink-0 text-ink-400" />
                    <span className="truncate">{title}</span>
                  </span>
                  <StatusBadge status={call.status} />
                </div>
                {screened && <div className="mt-1.5"><CategoryTag category={call.category} /></div>}
                {preview && <p className="mt-1 truncate text-xs text-ink-400">{preview}</p>}
              </button>
            </li>
          )
        })}
      </ul>
      <Transcript callId={current} onRuleSaved={onRuleSaved} />
    </div>
    <ScreeningRules version={rulesVersion} />
    </>
  )
}
