import {
  CalendarCheck, CalendarClock, CalendarPlus, CalendarX, ChevronDown, ExternalLink, Headset, MapPin,
  MessageCircleQuestion, PackageSearch, Phone, PiggyBank, Receipt, Route, Star, Wrench,
} from 'lucide-react'
import { useState } from 'react'
import { offerText } from '../lib/callPhase'
import Itinerary from './Itinerary'
import QuoteTable from './QuoteTable'
import StockTable from './StockTable'
import StatusBadge from './StatusBadge'

const TOOLS = {
  search_places:      { icon: MapPin, label: 'Search places' },
  check_calendar:     { icon: CalendarCheck, label: 'Check calendar' },
  call_business:      { icon: Phone, label: 'Call to book' },
  ask_business:       { icon: MessageCircleQuestion, label: 'Call to ask' },
  get_quotes:         { icon: Receipt, label: 'Get quotes' },
  check_stock:        { icon: PackageSearch, label: 'Check stock' },
  reschedule_booking: { icon: CalendarClock, label: 'Call to reschedule' },
  cancel_booking:     { icon: CalendarX, label: 'Call to cancel' },
  hold_for_me:        { icon: Headset, label: 'Hold for me' },
  lower_my_bill:      { icon: PiggyBank, label: 'Lower my bill' },
  add_to_calendar:    { icon: CalendarPlus, label: 'Add to calendar' },
  plan_day:           { icon: Route, label: 'Plan the day' },
}
const CALL_TOOLS = new Set([
  'call_business', 'ask_business', 'get_quotes', 'check_stock', 'reschedule_booking', 'cancel_booking', 'hold_for_me',
  'lower_my_bill',
])

const hm = (iso) => new Date(iso).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })

function Places({ output }) {
  if (!output.results?.length) return <p className="text-ink-400">{output.message}</p>
  return (
    <ul className="divide-y divide-ink-700/60">
      {output.results.map((place, i) => (
        <li key={place.place_id || i} className="flex items-start justify-between gap-4 py-2.5 first:pt-0 last:pb-0">
          <div className="min-w-0">
            <p className="font-medium text-ink-100">
              {place.name}
              {i === 0 && <span className="ml-2 rounded-full bg-brand/15 px-2 py-0.5 text-xs text-brand-soft">top pick</span>}
            </p>
            <p className="truncate text-ink-400">{place.address}</p>
            {place.phone_number && <p className="font-mono text-xs text-ink-400">{place.phone_number}</p>}
          </div>
          <div className="flex shrink-0 items-center gap-3 text-xs">
            {place.open_now === true && <span className="text-ok">open now</span>}
            {place.rating && (
              <span className="inline-flex items-center gap-1 text-warn">
                <Star size={12} fill="currentColor" /> {place.rating}
              </span>
            )}
            {place.maps_url && (
              <a href={place.maps_url} target="_blank" rel="noreferrer" className="text-ink-400 hover:text-ink-100"
                aria-label={`Open ${place.name} in Google Maps`}>
                <ExternalLink size={14} />
              </a>
            )}
          </div>
        </li>
      ))}
    </ul>
  )
}

function Calendar({ output }) {
  return (
    <div className="space-y-1.5">
      <p className={output.status === 'error' ? 'text-bad' : output.available ? 'text-ok' : 'text-warn'}>{output.message}</p>
      {output.busy_slots?.map((slot, i) => (
        <p key={i} className="text-ink-300">{slot.title} · {hm(slot.start)}–{hm(slot.end)}</p>
      ))}
    </div>
  )
}

function Message({ output }) {
  return (
    <div className="space-y-1.5">
      {output.answer ? (
        <blockquote className="border-l-2 border-ok pl-3 text-ink-100">{output.answer}</blockquote>
      ) : (
        <p className="text-ink-200">{output.message || 'Done.'}</p>
      )}
      {output.offers?.length > 0 && (
        <ul className="space-y-1">
          {output.offers.map((offer, i) => (
            <li key={i} className="rounded-lg bg-ok/10 px-3 py-1.5 text-ink-100">{offerText(offer)}</li>
          ))}
        </ul>
      )}
      {output.link && (
        <a href={output.link} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-brand-soft hover:underline">
          Open in Google Calendar <ExternalLink size={12} />
        </a>
      )}
    </div>
  )
}

const BODIES = { search_places: Places, check_calendar: Calendar }

export default function StepRow({ step, index, taskId, steps, onOpenVoice, onTaskStarted }) {
  const [open, setOpen] = useState(
    step.tool === 'search_places' || step.tool === 'plan_day' || step.status === 'failed'
      || (step.tool === 'get_quotes' && !!step.output?.quotes)
      || (step.tool === 'check_stock' && !!step.output?.stores),
  )
  const meta = TOOLS[step.tool] || { icon: Wrench, label: step.tool }
  const Icon = meta.icon
  const output = step.output && typeof step.output === 'object' ? step.output : null
  const Body = BODIES[step.tool] || Message
  const headline = output?.top_pick?.name || output?.message

  return (
    <li className="animate-fade-up rounded-xl border border-ink-700/70 bg-ink-950/40" style={{ animationDelay: `${index * 60}ms` }}>
      <button type="button" onClick={() => output && setOpen(!open)} aria-expanded={output ? open : undefined}
        className="flex w-full items-center gap-3 px-4 py-3 text-left">
        <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-ink-800 text-ink-300">
          <Icon size={16} />
        </span>
        <span className="min-w-0 flex-1">
          <span className="flex items-center gap-2 text-sm font-medium text-ink-100">
            {meta.label}
            {output?.simulated && (
              <span className="rounded bg-warn/10 px-1.5 py-0.5 text-xs font-semibold uppercase tracking-wide text-warn">simulated</span>
            )}
          </span>
          {headline && !open && <span className="block truncate text-xs text-ink-400">{headline}</span>}
        </span>
        <StatusBadge status={step.status} />
        {output && <ChevronDown size={16} className={`shrink-0 text-ink-500 transition-transform ${open ? 'rotate-180' : ''}`} />}
      </button>
      {open && output && (
        <div className="border-t border-ink-700/60 px-4 py-3 text-sm">
          {step.tool === 'get_quotes' && output.quotes
            ? <QuoteTable taskId={taskId} output={output} onTaskStarted={onTaskStarted} />
            : step.tool === 'check_stock' && output.stores
              ? <StockTable output={output} />
              : step.tool === 'plan_day' && output.itinerary
                ? <Itinerary output={output} steps={steps} />
                : <Body output={output} />}
          {CALL_TOOLS.has(step.tool) && output.call_id && onOpenVoice && (
            <button type="button" onClick={onOpenVoice} className="mt-2 text-xs text-brand-soft hover:underline">
              Follow the call →
            </button>
          )}
        </div>
      )}
    </li>
  )
}
