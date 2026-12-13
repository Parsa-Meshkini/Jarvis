import { Pencil, Phone, ShieldCheck } from 'lucide-react'
import { useState } from 'react'
import { approveTask, declineTask, errorMessage } from '../api'
import { Spinner } from './StatusBadge'

/** Jarvis never dials a real number without this tap. */
export default function ApprovalCard({ taskId, output, onDecided }) {
  const [busy, setBusy] = useState(null)
  const [error, setError] = useState('')
  const [editing, setEditing] = useState(false)
  const [date, setDate] = useState(output.date || '')
  const [time, setTime] = useState(output.time || '')
  const changes = editing && (date.trim() !== (output.date || '') || time.trim() !== (output.time || ''))
    ? { date: date.trim() || undefined, time: time.trim() || undefined }
    : undefined

  const decide = async (action) => {
    setBusy(action)
    setError('')
    try {
      await (action === 'approve' ? approveTask(taskId, changes) : declineTask(taskId))
      onDecided?.(action)
    } catch (err) {
      setError(errorMessage(err))
      setBusy(null)
    }
  }

  return (
    <section aria-labelledby={`approve-${taskId}`}
      className="rounded-2xl border border-brand/40 bg-brand/5 p-4 sm:p-5">
      <div className="flex items-start gap-3">
        <span className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-brand text-white"><Phone size={18} /></span>
        <div className="min-w-0 flex-1">
          <h3 id={`approve-${taskId}`} className="font-medium text-ink-100">Okay to make this call?</h3>
          <p className="mt-1 text-sm text-ink-200">{output.message}</p>
          <dl className="mt-3 grid gap-1 text-xs text-ink-400 sm:grid-cols-2">
            {output.address && <div><dt className="inline">Where: </dt><dd className="inline text-ink-300">{output.address}</dd></div>}
            {output.dialing && <div><dt className="inline">Dialing: </dt><dd className="inline text-ink-300">{output.dialing}</dd></div>}
            {output.alternatives?.length > 0 && (
              <div className="sm:col-span-2">
                <dt className="inline">If they can't help, Jarvis tries: </dt>
                <dd className="inline text-ink-300">{output.alternatives.join(', ')}</dd>
              </div>
            )}
          </dl>
          {output.editable && !editing && (
            <button type="button" className="btn-quiet mt-2 gap-1.5 px-2 text-xs" onClick={() => setEditing(true)}>
              <Pencil size={13} /> Change day or time
            </button>
          )}
          {editing && (
            <div className="mt-3 grid gap-2 sm:grid-cols-2">
              <label className="text-xs text-ink-400">
                Day
                <input className="input mt-1 py-2 text-sm" value={date} maxLength={40}
                  onChange={(e) => setDate(e.target.value)} placeholder="e.g. Friday or 2026-12-18" />
              </label>
              <label className="text-xs text-ink-400">
                Time
                <input className="input mt-1 py-2 text-sm" value={time} maxLength={40}
                  onChange={(e) => setTime(e.target.value)} placeholder="e.g. 5pm or afternoon" />
              </label>
            </div>
          )}
        </div>
      </div>
      <div className="mt-4 flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
        <button type="button" className="btn-ghost" disabled={!!busy} onClick={() => decide('decline')}>
          {busy === 'decline' && <Spinner />} Don't call
        </button>
        <button type="button" className="btn-primary" disabled={!!busy} onClick={() => decide('approve')}>
          {busy === 'approve' ? <Spinner /> : <ShieldCheck size={16} />} {changes ? 'Call with these changes' : 'Call now'}
        </button>
      </div>
      {error && <p role="alert" className="mt-2 text-sm text-bad">{error}</p>}
    </section>
  )
}
