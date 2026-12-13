import StatusBadge from './StatusBadge'

function when(iso) {
  const date = new Date(iso)
  return date.toDateString() === new Date().toDateString()
    ? date.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
    : date.toLocaleDateString([], { month: 'short', day: 'numeric' })
}

export default function TaskHistory({ tasks, loading, selectedId, onSelect }) {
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
    <ul className="space-y-1 p-2">
      {tasks.map((task) => (
        <li key={task.task_id}>
          <button type="button" onClick={() => onSelect(task)} aria-current={task.task_id === selectedId || undefined}
            className={`w-full rounded-xl px-3 py-2.5 text-left transition-colors
              ${task.task_id === selectedId ? 'bg-ink-800' : 'hover:bg-ink-850'}`}>
            <p className="truncate text-sm text-ink-100">{task.request}</p>
            <div className="mt-1 flex items-center justify-between">
              <StatusBadge status={task.status} />
              <span className="text-[11px] text-ink-500">{when(task.created_at)}</span>
            </div>
          </button>
        </li>
      ))}
    </ul>
  )
}
