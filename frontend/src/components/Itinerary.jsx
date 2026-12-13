import { Bike, Car, ExternalLink, Footprints, TrainFront } from 'lucide-react'

/** '13:30' → '1:30pm', '10:00' → '10am'. */
const friendlyClock = (hhmm) => {
  const [h, m] = (hhmm || '').split(':').map(Number)
  if (Number.isNaN(h)) return hhmm
  return `${h % 12 || 12}${m ? `:${String(m).padStart(2, '0')}` : ''}${h < 12 ? 'am' : 'pm'}`
}

const MODES = {
  drive: { icon: Car, verb: 'drive' },
  walk: { icon: Footprints, verb: 'walk' },
  bicycle: { icon: Bike, verb: 'ride' },
  transit: { icon: TrainFront, verb: 'by transit' },
}

/** Where each stop's booking call stands, from the task's call steps. */
function booking(leg, steps) {
  if (!leg.book) return { text: 'walk-in', tone: 'text-ink-400' }
  const call = steps?.find((s) => s.tool === 'call_business' && s.output?.stop === leg.stop.toLowerCase())
  const out = call?.output || {}
  if (out.status === 'booked') return { text: `booked ${out.booked_time || ''}`.trim(), tone: 'text-ok' }
  if (call?.status === 'awaiting_approval') return { text: 'needs your OK', tone: 'text-brand-soft' }
  if (out.status === 'calling') return { text: 'calling', tone: 'text-brand-cyan' }
  if (call?.status === 'failed' || call?.status === 'skipped') return { text: 'not booked', tone: 'text-warn' }
  return { text: 'Jarvis will call to book', tone: 'text-ink-400' }
}

function Travel({ leg, mode }) {
  const { icon: Icon, verb } = MODES[mode] || MODES.drive
  return (
    <li className="relative flex items-center gap-2 py-1.5 pl-[5.75rem] text-xs text-ink-400">
      <Icon size={13} className="shrink-0" />
      <span>
        {leg.travel_minutes} min {verb}
        {leg.travel_km != null && ` · ${leg.travel_km} km`}
      </span>
      {leg.travel_estimated && (
        <span className="rounded bg-warn/10 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-warn">estimate</span>
      )}
    </li>
  )
}

/** A day plan as a timeline: each stop with its time, and the travel between stops. */
export default function Itinerary({ output, steps }) {
  const legs = output.itinerary || []
  if (!legs.length) return <p className="text-ink-300">{output.message}</p>
  return (
    <div className="space-y-3">
      <p className="text-ink-200">{output.message}</p>
      <ol className="relative" aria-label="Itinerary">
        {/* The line the stops hang off. */}
        <span aria-hidden className="absolute bottom-3 left-[5.03rem] top-3 w-px bg-ink-700" />
        {legs.map((leg, i) => {
          const status = booking(leg, steps)
          return [
            i > 0 && leg.travel_minutes != null && <Travel key={`${leg.stop}-travel`} leg={leg} mode={output.mode} />,
            <li key={leg.stop} className="relative flex gap-3 py-2">
              <span className="w-16 shrink-0 pt-0.5 text-right font-mono text-xs text-ink-300">
                {friendlyClock(leg.start)}
                <span className="block text-ink-500">{friendlyClock(leg.end)}</span>
              </span>
              <span aria-hidden
                className={`relative z-10 mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full ring-4 ring-ink-950 ${leg.fits ? 'bg-brand' : 'bg-warn'}`} />
              <div className="min-w-0 flex-1">
                <p className="font-medium text-ink-100">
                  {leg.name || leg.query}
                  <span className="ml-2 rounded-full bg-ink-800 px-2 py-0.5 text-xs font-normal text-ink-300">{leg.stop}</span>
                </p>
                {leg.address && <p className="truncate text-xs text-ink-400">{leg.address}</p>}
                <p className="mt-0.5 flex flex-wrap items-center gap-x-3 text-xs">
                  <span className={status.tone}>{status.text}</span>
                  {leg.maps_url && (
                    <a href={leg.maps_url} target="_blank" rel="noreferrer"
                      className="inline-flex items-center gap-1 text-ink-400 hover:text-ink-100">
                      Map <ExternalLink size={11} />
                    </a>
                  )}
                </p>
                {leg.note && <p className={`mt-0.5 text-xs ${leg.fits ? 'text-ink-400' : 'text-warn'}`}>{leg.note}</p>}
              </div>
            </li>,
          ]
        })}
      </ol>
      {output.calendar_simulated && (
        <p className="text-xs text-ink-400">Calendar not connected, so Jarvis assumed you're free all day.</p>
      )}
    </div>
  )
}
