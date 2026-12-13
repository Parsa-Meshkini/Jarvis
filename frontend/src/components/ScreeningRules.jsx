import { Ban, PhoneForwarded, Plus, ShieldCheck, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { deleteScreenRule, errorMessage, fetchScreening, saveScreenRule } from '../api'
import { Spinner } from './StatusBadge'

const pretty = (digits) =>
  digits?.length === 10 ? `(${digits.slice(0, 3)}) ${digits.slice(3, 6)}-${digits.slice(6)}` : digits

/** The allow and block list for screened calls. `version` changes when a rule is saved elsewhere. */
export default function ScreeningRules({ version = 0 }) {
  const [info, setInfo] = useState(null)
  const [phone, setPhone] = useState('')
  const [label, setLabel] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const reload = () => fetchScreening().then(setInfo).catch((err) => setError(errorMessage(err)))
  useEffect(() => { reload() }, [version])

  const run = async (action) => {
    setBusy(true)
    setError('')
    try {
      await action()
      await reload()
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const add = (action) => run(async () => {
    await saveScreenRule(phone, action, label || undefined)
    setPhone('')
    setLabel('')
  })

  if (!info) return error ? <p className="text-sm text-bad">{error}</p> : null
  if (!info.enabled) return null

  return (
    <section aria-labelledby="screening" className="card space-y-4 p-4">
      <div className="flex items-start gap-3">
        <ShieldCheck size={18} className="mt-0.5 shrink-0 text-brand-soft" />
        <div>
          <h2 id="screening" className="text-sm font-medium text-ink-100">Call screening</h2>
          <p className="text-xs text-ink-400">
            {info.owner
              ? `When someone else calls ${info.number || 'your Jarvis number'}, Jarvis answers, asks who it is and takes a message. Numbers you allow are put through to your phone, blocked numbers are rejected.`
              : 'Screened calls go to the account that owns the Jarvis number, not this one.'}
          </p>
        </div>
      </div>

      {info.rules.length > 0 && (
        <ul className="divide-y divide-ink-700/60 rounded-xl border border-ink-700/60">
          {info.rules.map((rule) => (
            <li key={rule.rule_id} className="flex items-center gap-3 px-3 py-2 text-sm">
              {rule.action === 'allow'
                ? <PhoneForwarded size={14} className="shrink-0 text-ok" aria-label="Allowed" />
                : <Ban size={14} className="shrink-0 text-bad" aria-label="Blocked" />}
              <span className="min-w-0 flex-1 truncate text-ink-200">
                {rule.label ? `${rule.label} · ` : ''}<span className="font-mono text-xs">{pretty(rule.phone)}</span>
              </span>
              <span className="text-xs text-ink-400">{rule.action === 'allow' ? 'put through' : 'blocked'}</span>
              <button type="button" className="btn-quiet" disabled={busy} onClick={() => run(() => deleteScreenRule(rule.rule_id))}
                aria-label={`Remove ${rule.label || pretty(rule.phone)}`}>
                <X size={14} />
              </button>
            </li>
          ))}
        </ul>
      )}

      <form className="flex flex-col gap-2 sm:flex-row" onSubmit={(e) => { e.preventDefault(); add('allow') }}>
        <input className="input sm:w-44" placeholder="+1 416 555 0123" value={phone} maxLength={30}
          onChange={(e) => setPhone(e.target.value)} aria-label="Phone number" inputMode="tel" />
        <input className="input" placeholder="Who is it? (optional)" value={label} maxLength={100}
          onChange={(e) => setLabel(e.target.value)} aria-label="Label" />
        <div className="flex shrink-0 gap-2">
          <button type="submit" className="btn-ghost" disabled={busy || phone.trim().length < 7}>
            {busy ? <Spinner /> : <Plus size={16} />} Allow
          </button>
          <button type="button" className="btn-ghost hover:text-bad" disabled={busy || phone.trim().length < 7}
            onClick={() => add('block')}>
            <Ban size={16} /> Block
          </button>
        </div>
      </form>
      {error && <p className="text-xs text-bad">{error}</p>}
    </section>
  )
}
