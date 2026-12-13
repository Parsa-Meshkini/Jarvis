import { useState } from 'react'
import { bookQuote, errorMessage } from '../api'
import { Spinner } from './StatusBadge'

const priceValue = (price) => {
  const numbers = (price || '').match(/\d[\d,]*(\.\d+)?/g)
  return numbers ? Math.min(...numbers.map((n) => Number(n.replace(/,/g, '')))) : null
}

function tomorrow() {
  const d = new Date()
  d.setDate(d.getDate() + 1)
  return d.toISOString().slice(0, 10)
}

/** The places Jarvis called, side by side, with the cheapest marked. */
export default function QuoteTable({ taskId, output, onTaskStarted }) {
  const [booking, setBooking] = useState(null) // index being booked
  const [date, setDate] = useState(tomorrow())
  const [time, setTime] = useState('afternoon')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const quotes = output.quotes || []

  const priced = quotes.filter((q) => q.status === 'quoted' && priceValue(q.price) !== null)
  const cheapest = priced.length ? priced.reduce((a, b) => (priceValue(a.price) <= priceValue(b.price) ? a : b)) : null

  const submit = async (e) => {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      const { task_id: id } = await bookQuote(taskId, booking, date, time)
      onTaskStarted?.(id)
    } catch (err) {
      setError(errorMessage(err))
      setBusy(false)
    }
  }

  if (!quotes.length) return <p className="text-ink-300">{output.message}</p>
  return (
    <div className="space-y-3">
      {output.message && <p className="text-ink-200">{output.message}</p>}
      <ul className="divide-y divide-ink-700/60 rounded-xl border border-ink-700/60">
        {quotes.map((q, i) => (
          <li key={`${q.business}-${i}`} className="px-3 py-3">
            <div className="flex items-start gap-3">
              <div className="min-w-0 flex-1">
                <p className="font-medium text-ink-100">
                  {q.business}
                  {q === cheapest && <span className="ml-2 rounded-full bg-ok/15 px-2 py-0.5 text-xs text-ok">cheapest</span>}
                </p>
                {q.status === 'quoted' ? (
                  <>
                    {q.earliest && <p className="text-xs text-ink-300">Earliest: {q.earliest}</p>}
                    {q.answer && <p className="mt-0.5 text-xs text-ink-400">“{q.answer}”</p>}
                  </>
                ) : (
                  <p className="text-xs text-ink-400">{q.answer || 'No quote'}</p>
                )}
              </div>
              <div className="shrink-0 text-right">
                <p className={`font-display text-lg font-semibold ${q.status === 'quoted' ? 'text-ink-100' : 'text-ink-500'}`}>
                  {q.status === 'quoted' ? q.price || ', ' : ', '}
                </p>
                {q.status === 'quoted' && onTaskStarted && booking !== i && (
                  <button type="button" className="text-xs font-medium text-brand-soft hover:underline" onClick={() => setBooking(i)}>
                    Book this
                  </button>
                )}
              </div>
            </div>
            {booking === i && (
              <form onSubmit={submit} className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-end">
                <div className="flex-1">
                  <label className="label" htmlFor={`qd-${i}`}>Date</label>
                  <input id={`qd-${i}`} type="date" className="input py-2" value={date} required onChange={(e) => setDate(e.target.value)} />
                </div>
                <div className="flex-1">
                  <label className="label" htmlFor={`qt-${i}`}>Time</label>
                  <input id={`qt-${i}`} className="input py-2" value={time} required maxLength={40}
                    placeholder="e.g. 10am or morning" onChange={(e) => setTime(e.target.value)} />
                </div>
                <button type="button" className="btn-ghost" disabled={busy} onClick={() => setBooking(null)}>Back</button>
                <button type="submit" className="btn-primary" disabled={busy}>{busy && <Spinner />} Book with {q.business}</button>
              </form>
            )}
          </li>
        ))}
      </ul>
      {error && <p role="alert" className="text-sm text-bad">{error}</p>}
    </div>
  )
}
