import { MapPin, Store, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { errorMessage, fetchRegulars, forgetRegular } from '../api'
import { Spinner } from './StatusBadge'

function lastVisit(iso) {
  return new Date(`${iso}T12:00:00`).toLocaleDateString([], { month: 'short', day: 'numeric' })
}

function Regular({ regular, onForget }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const forget = async () => {
    setBusy(true)
    setError('')
    try {
      await onForget()
    } catch (err) {
      setError(errorMessage(err))
      setBusy(false)
    }
  }

  return (
    <li className="px-4 py-3.5">
      <div className="flex items-start gap-3">
        <span className="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-brand/10 text-brand-soft"><Store size={16} /></span>
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium text-ink-100">
            <span className="capitalize">{regular.service}</span>
            <span className="text-ink-400">: </span>{regular.business_name}
          </p>
          <p className="text-xs text-ink-400">
            {regular.time ? `Usually ${regular.time}, ` : ''}last booked {lastVisit(regular.last_date)}
            {regular.visits > 1 ? `, ${regular.visits} times` : ''}
          </p>
          {regular.address && (
            <p className="mt-1 flex items-center gap-1 truncate text-xs text-ink-500"><MapPin size={12} /> {regular.address}</p>
          )}
          {error && <p className="mt-1 text-xs text-bad">{error}</p>}
        </div>
        <button type="button" className="btn-quiet shrink-0 hover:text-bad" disabled={busy} onClick={forget}
          aria-label={`Forget ${regular.business_name} for ${regular.service}`} title="Forget this place">
          {busy ? <Spinner /> : <X size={14} />}
        </button>
      </div>
    </li>
  )
}

/** The places Jarvis learned from past bookings. It calls these first next time. */
export default function RegularsList() {
  const [regulars, setRegulars] = useState(null)
  const [error, setError] = useState('')

  const reload = () => fetchRegulars().then(setRegulars).catch((err) => setError(errorMessage(err)))
  useEffect(() => { reload() }, [])

  const forget = async (service) => { await forgetRegular(service); await reload() }

  return (
    <section className="space-y-3">
      <div>
        <p className="text-sm font-medium text-ink-200">Your regulars</p>
        <p className="text-xs text-ink-500">
          Places Jarvis booked for you. It calls these first, and “book my usual haircut” goes straight to them.
        </p>
      </div>
      {error && <p className="text-xs text-bad">{error}</p>}
      {regulars === null && !error && <div className="h-16 animate-pulse rounded-2xl bg-ink-800/60" />}
      {regulars?.length === 0 && (
        <p className="card px-4 py-3.5 text-sm text-ink-500">None yet. After Jarvis books somewhere, it shows up here.</p>
      )}
      {regulars?.length > 0 && (
        <ul className="card divide-y divide-ink-700/60">
          {regulars.map((r) => <Regular key={r.service} regular={r} onForget={() => forget(r.service)} />)}
        </ul>
      )}
    </section>
  )
}
