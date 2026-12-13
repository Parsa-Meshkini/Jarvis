import { AlertTriangle, Clock, RotateCcw, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { declineTask, errorMessage, sendCommand, waitingOnCall } from '../api'
import ApprovalCard from './ApprovalCard'
import SignalMark from './SignalMark'
import StatusBadge, { Spinner } from './StatusBadge'
import StepRow from './StepRow'

const WORKING = { queued: 'Queued…', planning: 'Planning your request…', executing: 'Working on it…' }

export default function TaskCard({ task, onDelete, onOpenVoice, onDecided, onTaskStarted }) {
  const working = WORKING[task.status]
  const approval = task.status === 'awaiting_approval' && task.steps?.find((s) => s.status === 'awaiting_approval')
  const onCall = !working && waitingOnCall(task)
  const [retrying, setRetrying] = useState(false)
  const [retryError, setRetryError] = useState('')
  const scheduled = task.status === 'scheduled' && task.steps?.find((s) => s.status === 'scheduled')
  const [cancelling, setCancelling] = useState(false)
  const cancelScheduled = async () => {
    setCancelling(true)
    setRetryError('')
    try {
      await declineTask(task.task_id)
      onDecided?.()
    } catch (err) {
      setRetryError(errorMessage(err))
    } finally {
      setCancelling(false)
    }
  }
  const canRetry = onTaskStarted && !working && !onCall && ['failed', 'partial'].includes(task.status)

  const retry = async () => {
    setRetrying(true)
    setRetryError('')
    try {
      const { task_id: id } = await sendCommand(task.request)
      onTaskStarted(id)
    } catch (err) {
      setRetryError(errorMessage(err))
    } finally {
      setRetrying(false)
    }
  }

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

      {scheduled && (
        <div className="mt-5 flex flex-wrap items-center gap-3 rounded-xl bg-brand-cyan/10 px-4 py-3 text-sm text-ink-100">
          <Clock size={16} className="shrink-0 text-brand-cyan" />
          <span className="flex-1">{scheduled.output?.message || 'Jarvis will call during calling hours.'}</span>
          <button type="button" onClick={cancelScheduled} disabled={cancelling} className="btn-ghost px-3 py-1.5 text-sm">
            {cancelling ? <Spinner /> : "Don't call"}
          </button>
          {retryError && <p className="w-full text-xs text-bad">{retryError}</p>}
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

      {canRetry && (
        <div className="mt-4 flex flex-wrap items-center gap-3">
          <button type="button" onClick={retry} disabled={retrying} className="btn-ghost text-sm">
            {retrying ? <Spinner /> : <RotateCcw size={15} />} Try again
          </button>
          <span className="text-xs text-ink-500">Runs the same request again, calls still ask for your OK.</span>
          {retryError && <p className="w-full text-xs text-bad">{retryError}</p>}
        </div>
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
