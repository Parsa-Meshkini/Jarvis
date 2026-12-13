import { Bell, BellOff, Brain, CalendarDays, History, LogOut, Phone, Sparkles, X } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  TERMINAL, checkHealth, deleteTask, errorMessage, fetchBookings, fetchCalls, fetchTask, fetchTasks, pollTask,
  sendCommand, waitingOnCall,
} from '../api'
import CommandInput from '../components/CommandInput'
import IntegrationNotice from '../components/IntegrationNotice'
import LiveCallStrip from '../components/LiveCallStrip'
import Logo from '../components/Logo'
import MemoryPanel from '../components/MemoryPanel'
import StatusBadge from '../components/StatusBadge'
import TaskCard from '../components/TaskCard'
import TaskHistory from '../components/TaskHistory'
import UpcomingPanel from '../components/UpcomingPanel'
import VoicePanel from '../components/VoicePanel'
import VoicePicker from '../components/VoicePicker'
import { enableNotifications, notificationsOn, notificationsSupported, notify } from '../lib/notify'
import useAuthStore from '../store/authStore'

const SECTIONS = [
  { id: 'assistant', label: 'Assistant', icon: Sparkles },
  { id: 'upcoming', label: 'Upcoming', icon: CalendarDays },
  { id: 'calls', label: 'Calls', icon: Phone },
  { id: 'memory', label: 'Memory', icon: Brain },
]

const TITLES = { upcoming: 'Upcoming', calls: 'Calls', memory: 'What Jarvis knows about you' }

function greeting() {
  const hour = new Date().getHours()
  // Before 5am is still "last night" to most people.
  if (hour < 5) return 'Good evening'
  return hour < 12 ? 'Good morning' : hour < 18 ? 'Good afternoon' : 'Good evening'
}

function ApiStatus() {
  const [online, setOnline] = useState(null)
  const [worker, setWorker] = useState(null)
  useEffect(() => {
    const check = () => checkHealth()
      .then((h) => { setOnline(h.status === 'ok'); setWorker(h.worker ?? null) })
      .catch(() => setOnline(false))
    check()
    const timer = setInterval(check, 15000)
    return () => clearInterval(timer)
  }, [])
  if (online === false) {
    return (
      <p role="status" className="rounded-xl border border-bad/30 bg-bad/5 px-4 py-2 text-sm text-ink-200">
        Can't reach the Jarvis server, check that it's running.
      </p>
    )
  }
  if (worker !== false) return null
  return (
    <p role="status" className="rounded-xl border border-warn/30 bg-warn/5 px-4 py-2 text-sm text-ink-200">
      The background worker isn't running. Requests still work, but morning briefings and repeat bookings are
      paused until it's back (<code className="text-xs">docker compose up -d worker</code>).
    </p>
  )
}

function NotifyToggle() {
  const [on, setOn] = useState(notificationsOn())
  if (!notificationsSupported()) return null
  return (
    <button type="button" className="btn-quiet w-full justify-start gap-3 px-3"
      onClick={async () => setOn(on || await enableNotifications())} aria-pressed={on}>
      {on ? <Bell size={16} /> : <BellOff size={16} />}
      <span className="text-sm">{on ? 'Notifications on' : 'Notify me when calls finish'}</span>
    </button>
  )
}

const IMPORTANT_CALLS = ['appointment', 'delivery', 'personal']

/** Notifies about screened calls worth a look (not spam), once Jarvis has the message. */
function useScreenedCallAlerts() {
  useEffect(() => {
    let seen = null
    const check = async () => {
      if (!notificationsOn()) return
      try {
        const { calls } = await fetchCalls()
        const done = calls.filter((c) => c.purpose === 'screen' && !c.active)
        if (seen) {
          done.filter((c) => !seen.has(c.call_id) && IMPORTANT_CALLS.includes(c.category)).forEach((c) =>
            notify(`Call from ${c.caller_name || c.caller || 'someone'}`, c.summary || c.reason || c.message || ''))
        }
        seen = new Set(done.map((c) => c.call_id))
      } catch { /* try again next time */ }
    }
    check()
    const timer = setInterval(check, 20000)
    return () => clearInterval(timer)
  }, [])
}

function EmptyState({ name, onTry }) {
  const examples = [
    ['Book', 'Book me a haircut tomorrow afternoon'],
    ['Reserve', 'Table for 4 Friday at 7pm, somewhere Italian'],
    ['Compare', 'Get me quotes for an oil change nearby'],
    ['Change', 'Move my haircut to next Saturday morning'],
  ]
  return (
    <div className="pt-2">
      <p className="text-sm text-ink-400">Try one of these, or say it your own way{name ? `, ${name}` : ''}.</p>
      <ul className="mt-3 grid gap-2 sm:grid-cols-2">
        {examples.map(([verb, text]) => (
          <li key={verb}>
            <button type="button" onClick={() => onTry(text)}
              className="card w-full p-4 text-left transition-colors hover:border-brand/40">
              <span className="text-xs font-medium uppercase tracking-wide text-brand-soft">{verb}</span>
              <span className="mt-1 block text-sm text-ink-200">{text}</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}

export default function Dashboard() {
  const navigate = useNavigate()
  const { user, logout, refreshUser } = useAuthStore()
  const [section, setSection] = useState('assistant')
  const [tasks, setTasks] = useState([])
  const [loadingTasks, setLoadingTasks] = useState(true)
  const [upcomingCount, setUpcomingCount] = useState(0)
  const [active, setActive] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [drawer, setDrawer] = useState(false)
  const poll = useRef(null)
  const mainRef = useRef(null)
  useScreenedCallAlerts()

  const loadTasks = useCallback(() => fetchTasks().then(setTasks).catch(() => {}).finally(() => setLoadingTasks(false)), [])
  const loadBookings = useCallback(() => fetchBookings().then((b) => setUpcomingCount(b.length)).catch(() => {}), [])

  useEffect(() => {
    refreshUser().catch(() => {})
    loadTasks()
    loadBookings()
    return () => poll.current?.cancel()
  }, [loadTasks, loadBookings, refreshUser])

  const go = (id) => {
    setSection(id)
    setDrawer(false)
    mainRef.current?.scrollTo({ top: 0 })
  }

  /** Keeps `active` in sync with a task until it is finished, including any phone call it waits on. */
  const follow = (taskId) => {
    poll.current?.cancel()
    let stepsDone = false
    poll.current = pollTask(taskId, (task) => {
      setActive(task)
      if (!stepsDone && TERMINAL.includes(task.status)) {
        stepsDone = true
        setBusy(false)
        loadTasks()
        if (task.status === 'awaiting_approval') notify('Jarvis needs your OK', task.request)
      }
    })
    poll.current
      .then((task) => {
        if (task.status !== 'awaiting_approval') notify('Jarvis finished', task.summary || task.request)
      })
      .catch((err) => setError(errorMessage(err, err.message)))
      .finally(() => { setBusy(false); loadTasks(); loadBookings() })
  }

  const run = async (text) => {
    setBusy(true)
    setError('')
    go('assistant')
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

  const open = async (taskOrId) => {
    poll.current?.cancel()
    go('assistant')
    const task = typeof taskOrId === 'string' ? await fetchTask(taskOrId).catch(() => null) : taskOrId
    if (!task) return
    setActive(task)
    if (!TERMINAL.includes(task.status) || waitingOnCall(task)) follow(task.task_id)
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
  const pending = tasks.filter((t) => t.status === 'awaiting_approval' && t.task_id !== active?.task_id)

  const recent = (
    <div className="min-h-0 flex-1 overflow-y-auto">
      <p className="flex items-center gap-2 px-4 pb-1 pt-4 text-xs font-medium text-ink-400">
        <History size={13} /> Recent
      </p>
      <TaskHistory tasks={tasks} loading={loadingTasks} selectedId={active?.task_id} onSelect={open} />
    </div>
  )

  const navButton = ({ id, label, icon: Icon }) => (
    <button key={id} type="button" onClick={() => go(id)} aria-current={section === id ? 'page' : undefined}
      className={`flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-sm transition-colors
        ${section === id ? 'bg-ink-800 font-medium text-ink-100' : 'text-ink-300 hover:bg-ink-850 hover:text-ink-100'}`}>
      <Icon size={18} className={section === id ? 'text-brand-soft' : ''} />
      <span className="flex-1 text-left">{label}</span>
      {id === 'upcoming' && upcomingCount > 0 && (
        <span className="rounded-full bg-ink-700 px-2 py-0.5 text-xs text-ink-200">{upcomingCount}</span>
      )}
    </button>
  )

  return (
    <div className="flex h-[100dvh] overflow-hidden">
      {/* Desktop sidebar: sections, with recent tasks under Assistant */}
      <aside className="hidden w-72 shrink-0 flex-col border-r border-ink-800 bg-ink-900/50 lg:flex">
        <div className="px-5 py-5"><Logo to="/dashboard" /></div>
        <nav className="space-y-1 px-3" aria-label="Sections">{SECTIONS.map(navButton)}</nav>
        {section === 'assistant' ? recent : <div className="flex-1" />}
        <div className="space-y-1 border-t border-ink-800 p-3">
          <NotifyToggle />
          <div className="flex items-center gap-3 rounded-xl px-3 py-2">
            <span className="grid h-8 w-8 place-items-center rounded-full bg-brand/15 text-sm font-semibold text-brand-soft">
              {(firstName || '?')[0].toUpperCase()}
            </span>
            <span className="min-w-0 flex-1">
              <span className="block truncate text-sm text-ink-100">{user?.name}</span>
              <span className="block truncate text-xs text-ink-400">{user?.email}</span>
            </span>
            <button type="button" className="btn-quiet" onClick={signOut} aria-label="Sign out" title="Sign out">
              <LogOut size={16} />
            </button>
          </div>
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        {/* Mobile top bar */}
        <header className="flex h-14 shrink-0 items-center justify-between border-b border-ink-800 px-4 lg:hidden">
          <Logo to="/dashboard" />
          <div className="flex items-center">
            {section === 'assistant' && (
              <button type="button" className="btn-quiet" onClick={() => setDrawer(true)} aria-label="Recent tasks">
                <History size={18} />
              </button>
            )}
            <button type="button" className="btn-quiet" onClick={signOut} aria-label="Sign out"><LogOut size={18} /></button>
          </div>
        </header>

        <main ref={mainRef} className="min-h-0 flex-1 overflow-y-auto pb-24 lg:pb-0">
          <div className="mx-auto max-w-3xl space-y-5 px-4 py-6 sm:px-6 sm:py-8">
            <ApiStatus />
            <LiveCallStrip onOpen={() => go('calls')} />

            {section === 'assistant' ? (
              <>
                <h1 className="font-display text-2xl font-bold text-ink-100 sm:text-3xl">
                  {greeting()}{firstName ? `, ${firstName}` : ''}
                </h1>
                <IntegrationNotice />
                <CommandInput onSubmit={run} busy={busy} />
                {error && <p role="alert" className="rounded-xl border border-bad/30 bg-bad/5 px-4 py-3 text-sm text-ink-200">{error}</p>}

                {pending.length > 0 && (
                  <section aria-labelledby="pending" className="space-y-2">
                    <h2 id="pending" className="text-sm font-medium text-ink-300">Needs your OK</h2>
                    {pending.map((t) => (
                      <button key={t.task_id} type="button" onClick={() => open(t)}
                        className="card flex w-full items-center justify-between gap-3 px-4 py-3 text-left hover:border-brand/40">
                        <span className="truncate text-sm text-ink-100">{t.request}</span>
                        <StatusBadge status={t.status} />
                      </button>
                    ))}
                  </section>
                )}

                {active
                  ? <TaskCard task={active} onDelete={remove} onOpenVoice={() => go('calls')}
                      onDecided={() => follow(active.task_id)} onTaskStarted={(id) => { open(id); loadTasks() }} />
                  : <EmptyState name={firstName} onTry={run} />}
              </>
            ) : (
              <>
                <h1 className="font-display text-2xl font-bold text-ink-100 sm:text-3xl">{TITLES[section]}</h1>
                {section === 'upcoming' && <UpcomingPanel onTaskStarted={(id) => { open(id); loadTasks() }} />}
                {section === 'calls' && <><VoicePicker /><VoicePanel /></>}
                {section === 'memory' && <MemoryPanel />}
              </>
            )}
          </div>
        </main>

        {/* Mobile tab bar: always visible, navigation only */}
        <nav aria-label="Sections"
          className="fixed inset-x-0 bottom-0 z-30 grid grid-cols-4 border-t border-ink-800 bg-ink-900/95 pb-[env(safe-area-inset-bottom)] backdrop-blur lg:hidden">
          {SECTIONS.map(({ id, label, icon: Icon }) => (
            <button key={id} type="button" onClick={() => go(id)} aria-current={section === id ? 'page' : undefined}
              className={`relative flex min-h-14 flex-col items-center justify-center gap-0.5 text-xs
                ${section === id ? 'text-brand-soft' : 'text-ink-400'}`}>
              <Icon size={20} />
              {label}
              {id === 'upcoming' && upcomingCount > 0 && (
                <span className="absolute right-[calc(50%-20px)] top-2 h-2 w-2 rounded-full bg-brand" aria-label={`${upcomingCount} upcoming`} />
              )}
            </button>
          ))}
        </nav>
      </div>

      {drawer && (
        <div className="fixed inset-0 z-40 lg:hidden" role="dialog" aria-modal="true" aria-label="Recent tasks">
          <div className="absolute inset-0 bg-black/50" onClick={() => setDrawer(false)} />
          <aside className="absolute inset-y-0 left-0 flex w-80 max-w-[85vw] flex-col bg-ink-900">
            <div className="flex justify-end p-2">
              <button type="button" className="btn-quiet" onClick={() => setDrawer(false)} aria-label="Close"><X size={18} /></button>
            </div>
            {recent}
            <div className="border-t border-ink-800 p-3"><NotifyToggle /></div>
          </aside>
        </div>
      )}
    </div>
  )
}
