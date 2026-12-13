import { AlertTriangle, Trash2 } from 'lucide-react'
import { waitingOnCall } from '../api'
import ApprovalCard from './ApprovalCard'
import SignalMark from './SignalMark'
import StatusBadge, { Spinner } from './StatusBadge'
import StepRow from './StepRow'

const WORKING = { queued: 'Queued…', planning: 'Planning your request…', executing: 'Working on it…' }

export default function TaskCard({ task, onDelete, onOpenVoice, onDecided, onTaskStarted }) {
  const working = WORKING[task.status]
  const approval = task.status === 'awaiting_approval' && task.steps?.find((s) => s.status === 'awaiting_approval')
  const onCall = !working && waitingOnCall(task)

  return (
    <article className="card animate-fade-up p-5 sm:p-6">
      <header className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <p className="text-xs text-ink-400">
            {task.created_at ? new Date(task.created_at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : 'Just now'}
          </p>
          <h2 className="mt-1 font-display text-xl font-semibold leading-snug text-ink-100">{task.request}</h2>
          {task.goal && task.goal !== task.request && <p className="mt-1 text-sm text-ink-400">{task.goal}</p>}
        </div>
        <div className="flex shrink-0 items-center gap-1">
          <StatusBadge status={onCall ? 'calling' : task.status} />
          {onDelete && !working && !onCall && (
            <button type="button" onClick={onDelete} className="btn-quiet" aria-label="Delete task">
              <Trash2 size={15} />
            </button>
          )}
        </div>
      </header>

      {working && (
        <div className="mt-5 flex items-center gap-3 rounded-xl bg-brand/5 px-4 py-3 text-sm text-brand-soft">
          <Spinner /> {working}
        </div>
      )}

      {approval && (
        <div className="mt-5">
          <ApprovalCard taskId={task.task_id} output={approval.output} onDecided={onDecided} />
        </div>
      )}

      {onCall && (
        <button type="button" onClick={onOpenVoice}
          className="mt-5 flex w-full items-center gap-3 rounded-xl bg-brand-cyan/10 px-4 py-3 text-left text-sm text-ink-100">
          <SignalMark live className="h-5 w-5 text-brand-cyan" />
          <span className="flex-1">Jarvis is on the phone, this updates when the call ends.</span>
          <span className="text-xs text-brand-soft">Listen in →</span>
        </button>
      )}

      {task.error && (
        <div className="mt-5 flex gap-3 rounded-xl border border-bad/30 bg-bad/5 px-4 py-3 text-sm text-ink-200">
          <AlertTriangle size={16} className="mt-0.5 shrink-0 text-bad" />
          {task.error}
        </div>
      )}

      {task.summary && !working && (
        <p className="mt-5 rounded-xl bg-ink-800/60 px-4 py-3 text-sm text-ink-200">{task.summary}</p>
      )}

      {task.steps?.length > 0 && (
        <ol className="mt-5 space-y-2" aria-label="Steps">
          {task.steps.map((step, i) => (
            <StepRow key={`${task.task_id}-${i}`} step={step} index={i} taskId={task.task_id} steps={task.steps}
              onOpenVoice={onOpenVoice} onTaskStarted={onTaskStarted} />
          ))}
        </ol>
      )}
    </article>
  )
}
