import { Download, ShieldCheck, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { deleteAccount, errorMessage, exportData } from '../api'
import useAuthStore from '../store/authStore'
import { Spinner } from './StatusBadge'

/** Download everything Jarvis keeps about you, or delete the account and all of it. */
export default function AccountData() {
  const { user, logout } = useAuthStore()
  const [confirming, setConfirming] = useState(false)
  const [typed, setTyped] = useState('')
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')

  const download = async () => {
    setBusy('export')
    setError('')
    try {
      const data = await exportData()
      const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }))
      const link = Object.assign(document.createElement('a'), { href: url, download: 'jarvis-data.json' })
      link.click()
      URL.revokeObjectURL(url)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy('')
    }
  }

  const remove = async (e) => {
    e.preventDefault()
    setBusy('delete')
    setError('')
    try {
      await deleteAccount(typed)
      logout()
    } catch (err) {
      setError(errorMessage(err))
      setBusy('')
    }
  }

  const matches = typed.trim().toLowerCase() === (user?.email || '').toLowerCase()

  return (
    <section aria-labelledby="your-data" className="card space-y-4 p-4">
      <div className="flex items-start gap-3">
        <ShieldCheck size={18} className="mt-0.5 shrink-0 text-brand-soft" />
        <div>
          <h2 id="your-data" className="text-sm font-medium text-ink-100">Your data</h2>
          <p className="text-xs text-ink-400">
            Download everything Jarvis keeps about you: requests, bookings, call transcripts, memory and screening rules.
            Deleting your account removes all of it and disconnects Google. Events already in your calendar stay there.
          </p>
        </div>
      </div>

      <div className="flex flex-wrap gap-2">
        <button type="button" className="btn-ghost text-sm" onClick={download} disabled={!!busy}>
          {busy === 'export' ? <Spinner /> : <Download size={15} />} Download my data
        </button>
        {!confirming && (
          <button type="button" className="btn-ghost text-sm text-bad hover:text-bad" onClick={() => setConfirming(true)}>
            <Trash2 size={15} /> Delete my account
          </button>
        )}
      </div>

      {confirming && (
        <form onSubmit={remove} className="space-y-2 rounded-lg border border-bad/40 p-3">
          <label htmlFor="confirm-email" className="block text-sm text-ink-200">
            This can't be undone. Type <span className="font-medium text-ink-100">{user?.email}</span> to confirm.
          </label>
          <div className="flex flex-col gap-2 sm:flex-row">
            <input id="confirm-email" className="input" autoComplete="off" value={typed}
              onChange={(e) => setTyped(e.target.value)} />
            <button type="submit" className="btn shrink-0 bg-bad text-white disabled:opacity-50"
              disabled={!matches || !!busy}>
              {busy === 'delete' ? <Spinner /> : 'Delete everything'}
            </button>
            <button type="button" className="btn-quiet shrink-0 text-sm"
              onClick={() => { setConfirming(false); setTyped('') }}>Cancel</button>
          </div>
        </form>
      )}

      {error && <p className="text-xs text-bad">{error}</p>}
    </section>
  )
}
