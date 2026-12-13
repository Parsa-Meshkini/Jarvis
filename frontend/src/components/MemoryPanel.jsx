import { Check, Pencil, Plus, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { deleteMemory, errorMessage, fetchMemory, saveMemory } from '../api'
import AccountData from './AccountData'
import BriefingSettings from './BriefingSettings'
import RegularsList from './RegularsList'
import { Spinner } from './StatusBadge'

export const FIELDS = [
  { key: 'name', label: 'Name', hint: 'Used when Jarvis books for you', placeholder: 'Ada' },
  { key: 'location', label: 'Location', hint: 'Where to search for places', placeholder: 'Toronto, ON' },
  { key: 'preferred_time', label: 'Preferred time', hint: 'morning, afternoon or evening', placeholder: 'afternoon' },
  { key: 'phone', label: 'Phone', hint: 'Given to businesses for the booking', placeholder: '+1 416 555 0123' },
  { key: 'preferred_service', label: 'Usual service', hint: 'e.g. a skin fade, a cleaning', placeholder: '' },
  { key: 'notes', label: 'Notes', hint: 'Anything else Jarvis should know', placeholder: '' },
]

function Row({ field, value, onSave, onDelete }) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(value || '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => { setDraft(value || '') }, [value])

  const run = async (action) => {
    setBusy(true)
    setError('')
    try {
      await action()
      setEditing(false)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <li className="px-4 py-3.5">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
        <div className="sm:w-48 sm:shrink-0">
          <p className="text-sm font-medium text-ink-100">{field.label}</p>
          {field.hint && <p className="text-xs text-ink-500">{field.hint}</p>}
        </div>
        {editing ? (
          <form className="flex flex-1 items-center gap-2" onSubmit={(e) => { e.preventDefault(); run(() => onSave(draft)) }}>
            <input autoFocus className="input py-2" value={draft} placeholder={field.placeholder} maxLength={500}
              onChange={(e) => setDraft(e.target.value)} aria-label={field.label} />
            <button type="submit" className="btn-primary px-3" disabled={busy || !draft.trim()} aria-label="Save">
              {busy ? <Spinner /> : <Check size={16} />}
            </button>
            <button type="button" className="btn-quiet" onClick={() => { setEditing(false); setDraft(value || '') }} aria-label="Cancel">
              <X size={16} />
            </button>
          </form>
        ) : (
          <div className="flex flex-1 items-center justify-between gap-2">
            <p className={`text-sm ${value ? 'text-ink-200' : 'text-ink-500'}`}>{value || 'Not set'}</p>
            <div className="flex items-center">
              <button type="button" className="btn-quiet" onClick={() => setEditing(true)} aria-label={`Edit ${field.label}`}>
                <Pencil size={14} />
              </button>
              {value && (
                <button type="button" className="btn-quiet hover:text-bad" disabled={busy}
                  onClick={() => run(onDelete)} aria-label={`Clear ${field.label}`}>
                  <X size={14} />
                </button>
              )}
            </div>
          </div>
        )}
      </div>
      {error && <p className="mt-1 text-xs text-bad">{error}</p>}
    </li>
  )
}

export default function MemoryPanel() {
  const [prefs, setPrefs] = useState(null)
  const [customKey, setCustomKey] = useState('')
  const [customValue, setCustomValue] = useState('')
  const [error, setError] = useState('')

  const reload = () => fetchMemory().then((d) => setPrefs(d.preferences)).catch((err) => setError(errorMessage(err)))
  useEffect(() => { reload() }, [])

  const save = async (key, value) => { await saveMemory(key, value); await reload() }
  const remove = async (key) => { await deleteMemory(key); await reload() }

  if (prefs === null) {
    return error ? <p className="text-sm text-bad">{error}</p> : <div className="h-64 animate-pulse rounded-2xl bg-ink-800/60" />
  }

  const known = new Set(FIELDS.map((f) => f.key))
  // briefing_* keys are the briefing call's settings, shown in their own card below.
  const custom = Object.entries(prefs).filter(([key]) => !known.has(key) && !key.startsWith('briefing_'))

  const addCustom = async (e) => {
    e.preventDefault()
    setError('')
    try {
      await save(customKey, customValue)
      setCustomKey('')
      setCustomValue('')
    } catch (err) {
      setError(errorMessage(err))
    }
  }

  return (
    <div className="space-y-6">
      <p className="text-sm text-ink-400">Jarvis uses these in every request, so you don’t have to repeat yourself.</p>
      <ul className="card divide-y divide-ink-700/60">
        {FIELDS.map((field) => (
          <Row key={field.key} field={field} value={prefs[field.key]}
            onSave={(v) => save(field.key, v)} onDelete={() => remove(field.key)} />
        ))}
        {custom.map(([key, value]) => (
          <Row key={key} field={{ key, label: key.charAt(0).toUpperCase() + key.slice(1).replace(/_/g, ' ') }} value={value}
            onSave={(v) => save(key, v)} onDelete={() => remove(key)} />
        ))}
      </ul>

      <form onSubmit={addCustom} className="card space-y-3 p-4">
        <p className="text-sm font-medium text-ink-200">Add something else</p>
        <div className="flex flex-col gap-2 sm:flex-row">
          <input className="input sm:w-48" placeholder="e.g. dentist" value={customKey} maxLength={50}
            onChange={(e) => setCustomKey(e.target.value)} aria-label="Preference name" />
          <input className="input" placeholder="e.g. Dr. Chen at Bloor Dental" value={customValue} maxLength={500}
            onChange={(e) => setCustomValue(e.target.value)} aria-label="Preference value" />
          <button type="submit" className="btn-ghost shrink-0" disabled={!customKey.trim() || !customValue.trim()}>
            <Plus size={16} /> Add
          </button>
        </div>
        {error && <p className="text-xs text-bad">{error}</p>}
      </form>

      <RegularsList />
      <BriefingSettings phoneVersion={prefs.phone || ''} />
      <AccountData />
    </div>
  )
}
