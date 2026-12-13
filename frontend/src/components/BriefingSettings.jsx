import { Eye, Sunrise } from 'lucide-react'
import { useEffect, useState } from 'react'
import { errorMessage, fetchBriefing, previewBriefing, saveBriefing } from '../api'
import { Spinner } from './StatusBadge'

/** Opt-in morning briefing call: on/off, time, and a preview of what Jarvis would say. */
export default function BriefingSettings({ phoneVersion = 0 }) {
  const [info, setInfo] = useState(null)
  const [time, setTime] = useState('08:00')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [preview, setPreview] = useState(null)

  useEffect(() => {
    fetchBriefing()
      .then((d) => { setInfo(d); setTime(d.time) })
      .catch((err) => setError(errorMessage(err)))
  }, [phoneVersion])

  const save = async (enabled, at = time) => {
    setBusy(true)
    setError('')
    try {
      setInfo(await saveBriefing(enabled, at))
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const showPreview = async () => {
    setError('')
    try {
      setPreview(await previewBriefing())
    } catch (err) {
      setError(errorMessage(err))
    }
  }

  if (!info) return error ? <p className="text-sm text-bad">{error}</p> : null

  return (
    <section aria-labelledby="briefing" className="card space-y-4 p-4">
      <div className="flex items-start justify-between gap-4">
        <div className="flex items-start gap-3">
          <Sunrise size={18} className="mt-0.5 shrink-0 text-brand-soft" />
          <div>
            <h2 id="briefing" className="text-sm font-medium text-ink-100">Morning briefing call</h2>
            <p className="text-xs text-ink-400">
              Jarvis calls your phone and reads today's bookings, your calendar and anything waiting for your OK.
              Answer with a change, like "move my 3pm haircut to 5", and it becomes a task.
              {info.real_calls ? ' Each call uses a minute or two of Twilio time.' : ' Without Twilio keys the call is simulated and shows up in Calls.'}
            </p>
          </div>
        </div>
        <button type="button" role="switch" aria-checked={info.enabled} aria-labelledby="briefing"
          disabled={busy || (!info.enabled && !info.has_phone)} onClick={() => save(!info.enabled)}
          className={`relative h-6 w-11 shrink-0 rounded-full transition-colors disabled:opacity-50
            ${info.enabled ? 'bg-brand' : 'bg-ink-700'}`}>
          <span className={`absolute top-0.5 h-5 w-5 rounded-full bg-white transition-transform
            ${info.enabled ? 'translate-x-5' : 'translate-x-0.5'}`} />
        </button>
      </div>

      {!info.has_phone && <p className="text-xs text-warn">Add your phone number above so Jarvis knows where to call.</p>}

      <div className="flex flex-wrap items-center gap-2">
        <label htmlFor="briefing-time" className="text-sm text-ink-300">Call me at</label>
        <input id="briefing-time" type="time" className="input w-32 py-2" value={time}
          onChange={(e) => setTime(e.target.value)} />
        <span className="text-xs text-ink-500">{info.timezone}</span>
        {time !== info.time && (
          <button type="button" className="btn-ghost px-3 py-1.5 text-sm" disabled={busy || !time}
            onClick={() => save(info.enabled, time)}>
            {busy ? <Spinner /> : 'Save time'}
          </button>
        )}
        <button type="button" className="btn-quiet ml-auto gap-1.5 text-sm" onClick={showPreview}>
          <Eye size={14} /> Preview
        </button>
      </div>

      {preview && (
        <blockquote className="rounded-xl border border-ink-700/60 bg-ink-850 px-4 py-3 text-sm leading-relaxed text-ink-200">
          {preview.script} <span className="text-ink-400">{preview.ask}</span>
        </blockquote>
      )}
      {error && <p className="text-xs text-bad">{error}</p>}
    </section>
  )
}
