import { Search, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { fetchTasks } from '../api'
import StatusBadge, { Spinner } from './StatusBadge'

const PAGE = 30

function when(iso) {
  const date = new Date(iso)
  return date.toDateString() === new Date().toDateString()
    ? date.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
    : date.toLocaleDateString([], { month: 'short', day: 'numeric' })
}

function TaskList({ tasks, selectedId, onSelect }) {
  return (
    <ul className="space-y-1 p-2">
      {tasks.map((task) => (
        <li key={task.task_id}>
          <button type="button" onClick={() => onSelect(task)} aria-current={task.task_id === selectedId || undefined}
            className={`w-full rounded-xl px-3 py-2.5 text-left transition-colors
              ${task.task_id === selectedId ? 'bg-ink-800' : 'hover:bg-ink-850'}`}>
            <p className="truncate text-sm text-ink-100">{task.request}</p>
            <div className="mt-1 flex items-center justify-between">
              <StatusBadge status={task.status} />
              <span className="text-xs text-ink-500">{when(task.created_at)}</span>
            </div>
          </button>
        </li>
      ))}
    </ul>
  )
}

/** Recent tasks (kept fresh by the dashboard), plus search and older pages loaded here. */
export default function TaskHistory({ tasks, loading, selectedId, onSelect }) {
  const [query, setQuery] = useState('')
  const [results, setResults] = useState(null)
  const [older, setOlder] = useState([])
  const [more, setMore] = useState(true)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    const q = query.trim()
    if (!q) { setResults(null); return undefined }
    let alive = true
    const timer = setTimeout(() => {
      setBusy(true)
      fetchTasks({ q, limit: PAGE })
        .then((found) => alive && setResults(found))
        .catch(() => alive && setResults([]))
        .finally(() => alive && setBusy(false))
    }, 250)
    return () => { alive = false; clearTimeout(timer) }
  }, [query])

  const shown = [...tasks, ...older.filter((t) => !tasks.some((r) => r.task_id === t.task_id))]
  const loadOlder = async () => {
    setBusy(true)
    try {
      const page = await fetchTasks({ limit: PAGE, before: shown[shown.length - 1].created_at })
      setOlder((prev) => [...prev, ...page])
      setMore(page.length === PAGE)
    } catch {
      setMore(false)
    } finally {
      setBusy(false)
    }
  }

  if (loading) {
    return (
      <div className="space-y-2 p-3">
        {[0, 1, 2].map((i) => <div key={i} className="h-14 animate-pulse rounded-xl bg-ink-800/60" />)}
      </div>
    )
  }
  if (!tasks.length) {
    return <p className="px-4 py-8 text-center text-sm text-ink-500">Your tasks will show up here.</p>
  }
  return (
    <div>
      <div className="relative px-3 pt-1">
        <Search size={14} className="pointer-events-none absolute left-6 top-1/2 mt-0.5 -translate-y-1/2 text-ink-500" />
        <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} maxLength={100}
          placeholder="Search your requests" aria-label="Search your requests"
          className="input py-2 pl-9 pr-8 text-sm" />
        {query && (
          <button type="button" onClick={() => setQuery('')} aria-label="Clear search"
            className="absolute right-5 top-1/2 mt-0.5 -translate-y-1/2 text-ink-500 hover:text-ink-200">
            <X size={14} />
          </button>
        )}
      </div>

      {results ? (
        results.length
          ? <TaskList tasks={results} selectedId={selectedId} onSelect={onSelect} />
          : <p className="px-4 py-6 text-center text-sm text-ink-500">{busy ? 'Searching…' : 'Nothing matches that.'}</p>
      ) : (
        <>
          <TaskList tasks={shown} selectedId={selectedId} onSelect={onSelect} />
          {more && tasks.length >= PAGE && (
            <div className="px-3 pb-3">
              <button type="button" onClick={loadOlder} disabled={busy} className="btn-quiet w-full text-sm">
                {busy ? <Spinner /> : 'Show older'}
              </button>
            </div>
          )}
        </>
      )}
    </div>
  )
}
