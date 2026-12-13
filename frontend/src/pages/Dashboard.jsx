import { Brain, History, ListChecks, LogOut, Menu, Phone, Sparkles, X } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { TERMINAL, checkHealth, deleteTask, errorMessage, fetchTasks, pollTask, sendCommand, waitingOnCall } from '../api'
import CommandInput from '../components/CommandInput'
import IntegrationNotice from '../components/IntegrationNotice'
import Logo from '../components/Logo'
import MemoryPanel from '../components/MemoryPanel'
import TaskCard from '../components/TaskCard'
import TaskHistory from '../components/TaskHistory'
import VoicePanel from '../components/VoicePanel'
import useAuthStore from '../store/authStore'

const TABS = [
  { id: 'task', label: 'Task', icon: ListChecks },
  { id: 'voice', label: 'Calls', icon: Phone },
  { id: 'memory', label: 'Memory', icon: Brain },
]

function ApiStatus() {
  const [online, setOnline] = useState(null)
  useEffect(() => {
    const check = () => checkHealth().then((h) => setOnline(h.status === 'ok')).catch(() => setOnline(false))
    check()
    const timer = setInterval(check, 15000)
    return () => clearInterval(timer)
  }, [])
  if (online === null) return null
  return (
    <span className={`hidden items-center gap-1.5 text-xs sm:inline-flex ${online ? 'text-ink-400' : 'text-bad'}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${online ? 'bg-ok' : 'bg-bad'}`} />
      {online ? 'Online' : 'API offline'}
    </span>
  )
}

function EmptyState({ name }) {
  return (
    <div className="flex flex-col items-center px-6 py-16 text-center">
      <span className="grid h-12 w-12 place-items-center rounded-2xl bg-brand/10 text-brand-soft"><Sparkles size={22} /></span>
      <h2 className="mt-5 font-display text-2xl font-bold text-ink-100">
        What can I take off your plate{name ? `, ${name}` : ''}?
      </h2>
      <p className="mt-2 max-w-md text-sm text-ink-400">
        Ask in plain words. Jarvis searches nearby, checks your calendar, calls to book and saves it — and shows every step here.
      </p>
    </div>
  )
}

export default function Dashboard() {
  const navigate = useNavigate()
  const { user, logout, refreshUser } = useAuthStore()
  const [tasks, setTasks] = useState([])
  const [loadingTasks, setLoadingTasks] = useState(true)
  const [active, setActive] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [tab, setTab] = useState('task')
  const [drawer, setDrawer] = useState(false)
  const poll = useRef(null)

  const loadTasks = useCallback(() =>
    fetchTasks().then(setTasks).catch(() => {}).finally(() => setLoadingTasks(false)), [])

  useEffect(() => {
    refreshUser().catch(() => {})
    loadTasks()
    return () => poll.current?.cancel()
  }, [loadTasks, refreshUser])

  /** Keeps `active` in sync with a task until it is finished, including any phone call it waits on. */
  const follow = (taskId) => {
    poll.current?.cancel()
    let steppedDone = false
    poll.current = pollTask(taskId, (task) => {
      setActive(task)
      // Free the command bar once the steps have run; a call may keep going for minutes.
      if (!steppedDone && TERMINAL.includes(task.status)) {
        steppedDone = true
        setBusy(false)
        loadTasks()
      }
    })
    poll.current
      .catch((err) => setError(errorMessage(err, err.message)))
      .finally(() => { setBusy(false); loadTasks() })
  }

  const run = async (text) => {
    setBusy(true)
    setError('')
    setTab('task')
    try {
      const { task_id: id } = await sendCommand(text)
      setActive({ task_id: id, request: text, status: 'queued', steps: [] })
      loadTasks()
      follow(id)
    } catch (err) {
      setError(errorMessage(err))
      setBusy(false)
    }
  }

  const select = (task) => {
    poll.current?.cancel()
    setActive(task)
    setTab('task')
    setDrawer(false)
    if (waitingOnCall(task)) follow(task.task_id)
  }

  const remove = async () => {
    if (!active || !window.confirm('Delete this task from your history?')) return
    try {
      await deleteTask(active.task_id)
      setActive(null)
      loadTasks()
    } catch (err) {
      setError(errorMessage(err))
    }
  }

  const signOut = () => {
    poll.current?.cancel()
    logout()
    navigate('/', { replace: true })
  }

  const firstName = user?.name?.split(' ')[0]

  const sidebar = (
    <>
      <div className="flex items-center justify-between px-4 pb-2 pt-4">
        <span className="flex items-center gap-2 text-xs font-medium uppercase tracking-wider text-ink-500">
          <History size={13} /> History
        </span>
        <button type="button" className="btn-quiet lg:hidden" onClick={() => setDrawer(false)} aria-label="Close history">
          <X size={16} />
        </button>
      </div>
      <div className="flex-1 overflow-y-auto">
        <TaskHistory tasks={tasks} loading={loadingTasks} selectedId={active?.task_id} onSelect={select} />
      </div>
    </>
  )

  return (
    <div className="flex h-screen flex-col overflow-hidden">
      <header className="flex h-16 shrink-0 items-center justify-between gap-4 border-b border-ink-800 px-4 sm:px-6">
        <div className="flex items-center gap-2">
          <button type="button" className="btn-quiet lg:hidden" onClick={() => setDrawer(true)} aria-label="Open history">
            <Menu size={18} />
          </button>
          <Logo to="/dashboard" />
        </div>
        <div className="flex items-center gap-3">
          <ApiStatus />
          {firstName && (
            <span className="hidden items-center gap-2 rounded-full border border-ink-700 py-1 pl-1 pr-3 text-sm text-ink-200 sm:inline-flex">
              <span className="grid h-6 w-6 place-items-center rounded-full bg-brand/20 text-xs font-semibold text-brand-soft">
                {firstName[0].toUpperCase()}
              </span>
              {firstName}
            </span>
          )}
          <button type="button" className="btn-quiet" onClick={signOut} aria-label="Sign out" title="Sign out">
            <LogOut size={16} />
          </button>
        </div>
      </header>

      <div className="flex min-h-0 flex-1">
        <aside className="hidden w-72 shrink-0 flex-col border-r border-ink-800 lg:flex">{sidebar}</aside>
        {drawer && (
          <div className="fixed inset-0 z-40 lg:hidden" role="dialog" aria-modal="true" aria-label="History">
            <div className="absolute inset-0 bg-black/60" onClick={() => setDrawer(false)} />
            <aside className="absolute inset-y-0 left-0 flex w-80 max-w-[85vw] flex-col bg-ink-900">{sidebar}</aside>
          </div>
        )}

        <main className="min-w-0 flex-1 overflow-y-auto">
          <div className="mx-auto max-w-3xl space-y-6 px-4 py-6 sm:px-6 sm:py-8">
            <IntegrationNotice />
            <CommandInput onSubmit={run} busy={busy} />

            <nav className="flex gap-1 border-b border-ink-800" aria-label="Sections">
              {TABS.map(({ id, label, icon: Icon }) => (
                <button key={id} type="button" onClick={() => setTab(id)} aria-current={tab === id ? 'page' : undefined}
                  className={`-mb-px flex items-center gap-2 border-b-2 px-3 py-2.5 text-sm transition-colors
                    ${tab === id ? 'border-brand text-ink-100' : 'border-transparent text-ink-400 hover:text-ink-200'}`}>
                  <Icon size={15} /> {label}
                </button>
              ))}
            </nav>

            {error && (
              <p role="alert" className="rounded-xl border border-bad/30 bg-bad/5 px-4 py-3 text-sm text-ink-200">{error}</p>
            )}

            {tab === 'task' && (active
              ? <TaskCard task={active} onDelete={remove} onOpenVoice={() => setTab('voice')} />
              : <EmptyState name={firstName} />)}
            {tab === 'voice' && <VoicePanel />}
            {tab === 'memory' && <MemoryPanel />}
          </div>
        </main>
      </div>
    </div>
  )
}
