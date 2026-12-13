import { CalendarDays, MapPin, Repeat, StickyNote, UtensilsCrossed, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { cancelBooking, errorMessage, fetchBookings, rescheduleBooking, saveBookingNotes, startRepeating, stopRepeating } from '../api'
import CalendarFeed from './CalendarFeed'
import { Spinner } from './StatusBadge'

function dayLabel(iso) {
  const day = new Date(`${iso}T12:00:00`)
  const today = new Date()
  const tomorrow = new Date()
  tomorrow.setDate(today.getDate() + 1)
  if (day.toDateString() === today.toDateString()) return 'Today'
  if (day.toDateString() === tomorrow.toDateString()) return 'Tomorrow'
  return day.toLocaleDateString([], { weekday: 'long', month: 'long', day: 'numeric' })
}

function Booking({ booking, onStarted }) {
  const [mode, setMode] = useState(null) // null | 'reschedule' | 'cancel'
  const [date, setDate] = useState(booking.date)
  const [time, setTime] = useState(booking.time)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [repeats, setRepeats] = useState(booking.repeat_every_weeks)

  const [notes, setNotes] = useState(booking.notes || '')
  const [draft, setDraft] = useState(null) // null when not editing the note
  const saveNotes = async (e) => {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      setNotes((await saveBookingNotes(booking.booking_id, draft)).notes || '')
      setDraft(null)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }
  const [picking, setPicking] = useState(false)
  const [weeks, setWeeks] = useState(4)

  const changeSeries = async (call) => {
    setBusy(true)
    setError('')
    try {
      setRepeats((await call()).repeat_every_weeks)
      setPicking(false)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }
  const endSeries = () => changeSeries(() => stopRepeating(booking.booking_id))
  const startSeries = () => changeSeries(() => startRepeating(booking.booking_id, weeks))
  const Icon = booking.kind === 'reservation' ? UtensilsCrossed : CalendarDays
  const title = booking.kind === 'reservation' ? `Table for ${booking.party_size || 2}` : booking.service

  const run = async (action) => {
    setBusy(true)
    setError('')
    try {
      const { task_id: taskId } = await action()
      onStarted(taskId)
    } catch (err) {
      setError(errorMessage(err))
      setBusy(false)
    }
  }

  return (
    <li className="card p-4">
      <div className="flex items-start gap-3">
        <span className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-brand/10 text-brand-soft"><Icon size={18} /></span>
        <div className="min-w-0 flex-1">
          <p className="font-medium text-ink-100">
            <span className="first-letter:uppercase">{title}</span> at {booking.business}
          </p>
          <p className="text-sm text-ink-300">{booking.time}</p>
          {booking.address && (
            <p className="mt-1 flex items-center gap-1 truncate text-xs text-ink-400"><MapPin size={12} /> {booking.address}</p>
          )}
          {repeats && (
            <p className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-ink-400">
              <span className="flex items-center gap-1">
                <Repeat size={12} /> Every {repeats} weeks, Jarvis asks you before booking the next one
              </span>
              <button type="button" className="text-ink-300 underline underline-offset-2 hover:text-ink-100"
                disabled={busy} onClick={endSeries}>Stop repeating</button>
            </p>
          )}
          {draft === null ? (
            notes ? (
              <p className="mt-1 flex items-start gap-1 text-xs text-ink-300">
                <StickyNote size={12} className="mt-0.5 shrink-0" /> <span className="min-w-0 break-words">{notes}</span>
                <button type="button" className="ml-1 text-ink-400 underline underline-offset-2 hover:text-ink-100"
                  onClick={() => setDraft(notes)}>Edit</button>
              </p>
            ) : (
              <button type="button" className="mt-1 flex items-center gap-1 text-xs text-ink-400 hover:text-ink-200"
                onClick={() => setDraft('')}>
                <StickyNote size={12} /> Add a note
              </button>
            )
          ) : (
            <form onSubmit={saveNotes} className="mt-2 flex flex-wrap items-center gap-2">
              <input className="input min-w-0 flex-1 py-1.5 text-xs" value={draft} maxLength={500} autoFocus
                onChange={(e) => setDraft(e.target.value)} placeholder="e.g. bring my insurance card"
                aria-label="Note for this booking" />
              <button type="submit" className="btn-ghost px-3 py-1.5 text-xs" disabled={busy}>
                {busy ? <Spinner /> : 'Save'}
              </button>
              <button type="button" className="btn-quiet px-2 text-xs" onClick={() => setDraft(null)}>Cancel</button>
            </form>
          )}
          {!repeats && !picking && (
            <button type="button" className="mt-1 flex items-center gap-1 text-xs text-ink-400 hover:text-ink-200"
              onClick={() => setPicking(true)}>
              <Repeat size={12} /> Repeat…
            </button>
          )}
          {!repeats && picking && (
            <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-ink-300">
              <label htmlFor={`repeat-${booking.booking_id}`}>Every</label>
              <select id={`repeat-${booking.booking_id}`} className="input w-auto py-1.5 text-xs" value={weeks}
                onChange={(e) => setWeeks(Number(e.target.value))}>
                {[1, 2, 3, 4, 6, 8, 12, 26].map((n) => <option key={n} value={n}>{n} week{n > 1 ? 's' : ''}</option>)}
              </select>
              <button type="button" className="btn-ghost px-3 py-1.5 text-xs" disabled={busy} onClick={startSeries}>
                {busy ? <Spinner /> : 'Save'}
              </button>
              <button type="button" className="btn-quiet px-2 text-xs" onClick={() => setPicking(false)}>Cancel</button>
              <span className="w-full text-ink-500">Jarvis asks you before booking each next one.</span>
            </div>
          )}
        </div>
        {!mode && (
          <div className="flex shrink-0 gap-1">
            <button type="button" className="btn-ghost px-3 py-2" onClick={() => setMode('reschedule')}>Reschedule</button>
            <button type="button" className="btn-quiet hover:text-bad" onClick={() => setMode('cancel')}
              aria-label={`Cancel ${title} at ${booking.business}`}><X size={16} /></button>
          </div>
        )}
      </div>

      {mode === 'reschedule' && (
        <form className="mt-4 flex flex-col gap-2 border-t border-ink-700/60 pt-4 sm:flex-row sm:items-end"
          onSubmit={(e) => { e.preventDefault(); run(() => rescheduleBooking(booking.booking_id, date, time)) }}>
          <div className="flex-1">
            <label className="label" htmlFor={`d-${booking.booking_id}`}>New date</label>
            <input id={`d-${booking.booking_id}`} type="date" className="input py-2" value={date} required
              onChange={(e) => setDate(e.target.value)} />
          </div>
          <div className="flex-1">
            <label className="label" htmlFor={`t-${booking.booking_id}`}>Time</label>
            <input id={`t-${booking.booking_id}`} className="input py-2" value={time} required maxLength={40}
              placeholder="e.g. 3pm or afternoon" onChange={(e) => setTime(e.target.value)} />
          </div>
          <button type="button" className="btn-ghost" disabled={busy} onClick={() => setMode(null)}>Back</button>
          <button type="submit" className="btn-primary" disabled={busy}>{busy && <Spinner />} Ask Jarvis to move it</button>
        </form>
      )}

      {mode === 'cancel' && (
        <div className="mt-4 flex flex-col gap-2 border-t border-ink-700/60 pt-4 sm:flex-row sm:items-center">
          <p className="flex-1 text-sm text-ink-200">Jarvis will call {booking.business} to cancel and remove it from your calendar.</p>
          <button type="button" className="btn-ghost" disabled={busy} onClick={() => setMode(null)}>Keep it</button>
          <button type="button" className="btn bg-bad text-white hover:bg-bad/90" disabled={busy}
            onClick={() => run(() => cancelBooking(booking.booking_id))}>{busy && <Spinner />} Cancel booking</button>
        </div>
      )}
      {error && <p role="alert" className="mt-2 text-sm text-bad">{error}</p>}
    </li>
  )
}

export default function UpcomingPanel({ onTaskStarted }) {
  const [items, setItems] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    fetchBookings().then(setItems).catch((err) => { setError(errorMessage(err)); setItems([]) })
  }, [])

  if (items === null) return <div className="h-40 animate-pulse rounded-2xl bg-ink-800/60" />
  if (error) return <p className="text-sm text-bad">{error}</p>
  if (!items.length) {
    return (
      <div className="space-y-6">
        <div className="card flex flex-col items-center gap-2 px-6 py-14 text-center">
          <CalendarDays className="text-ink-500" />
          <p className="font-medium text-ink-200">Nothing booked yet</p>
          <p className="max-w-sm text-sm text-ink-400">
            Appointments and reservations Jarvis books show up here, with a reminder in your calendar the hour before.
          </p>
        </div>
        <CalendarFeed />
      </div>
    )
  }

  const byDay = items.reduce((groups, b) => ({ ...groups, [b.date]: [...(groups[b.date] || []), b] }), {})
  return (
    <div className="space-y-6">
      {Object.entries(byDay).map(([day, list]) => (
        <section key={day} aria-label={dayLabel(day)}>
          <h3 className="mb-2 text-sm font-medium text-ink-300">{dayLabel(day)}</h3>
          <ul className="space-y-2">
            {list.map((b) => <Booking key={b.booking_id} booking={b} onStarted={onTaskStarted} />)}
          </ul>
        </section>
      ))}
      <CalendarFeed />
    </div>
  )
}
