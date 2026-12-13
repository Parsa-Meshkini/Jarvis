import { CalendarPlus, Check, Copy, RefreshCw } from 'lucide-react'
import { useState } from 'react'
import { errorMessage, fetchCalendarFeed, resetCalendarFeed } from '../api'
import { Spinner } from './StatusBadge'

/** Private .ics link so Apple Calendar, Outlook or Google can subscribe to your bookings. */
export default function CalendarFeed() {
  const [url, setUrl] = useState('')
  const [busy, setBusy] = useState(false)
  const [copied, setCopied] = useState(false)
  const [error, setError] = useState('')

  const load = async (fn) => {
    setBusy(true)
    setError('')
    try {
      setUrl((await fn()).url)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(url)
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    } catch {
      setError('Copy failed, select the link and copy it yourself')
    }
  }

  return (
    <section aria-labelledby="calendar-feed" className="card space-y-3 p-4">
      <div className="flex items-start gap-3">
        <CalendarPlus size={18} className="mt-0.5 shrink-0 text-brand-soft" />
        <div>
          <h2 id="calendar-feed" className="text-sm font-medium text-ink-100">Subscribe in your calendar</h2>
          <p className="text-xs text-ink-400">
            A private link for Apple Calendar, Outlook or any calendar app, useful if you haven't connected Google.
            It updates as Jarvis books, moves or cancels things. Anyone with the link can see your bookings.
          </p>
        </div>
      </div>

      {!url ? (
        <button type="button" className="btn-ghost text-sm" disabled={busy} onClick={() => load(fetchCalendarFeed)}>
          {busy ? <Spinner /> : <CalendarPlus size={15} />} Get my calendar link
        </button>
      ) : (
        <div className="space-y-2">
          <div className="flex flex-col gap-2 sm:flex-row">
            <input className="input font-mono text-xs" readOnly value={url} aria-label="Calendar link"
              onFocus={(e) => e.target.select()} />
            <button type="button" className="btn-ghost shrink-0 text-sm" onClick={copy}>
              {copied ? <Check size={15} /> : <Copy size={15} />} {copied ? 'Copied' : 'Copy'}
            </button>
            <a className="btn-ghost shrink-0 text-sm" href={url.replace(/^https?:/, 'webcal:')}>Open in calendar</a>
          </div>
          <button type="button" className="btn-quiet gap-1.5 text-xs" disabled={busy}
            onClick={() => load(resetCalendarFeed)}>
            <RefreshCw size={13} /> Make a new link (the old one stops working)
          </button>
        </div>
      )}

      {error && <p className="text-xs text-bad">{error}</p>}
    </section>
  )
}
