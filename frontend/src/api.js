import axios from 'axios'

/** Backend origin. Set VITE_API_URL when the API is not on localhost:8000. */
export const API_BASE = import.meta.env.VITE_API_URL || 'http://localhost:8000'

const api = axios.create({ baseURL: API_BASE, headers: { 'Content-Type': 'application/json' } })

let onUnauthorized = () => {}
export const setUnauthorizedHandler = (fn) => { onUnauthorized = fn }

api.interceptors.request.use((config) => {
  const token = localStorage.getItem('jarvis_token')
  if (token) config.headers.Authorization = `Bearer ${token}`
  return config
})

api.interceptors.response.use(
  (res) => res,
  (err) => {
    const isAuthCall = err.config?.url?.startsWith('/auth/login') || err.config?.url?.startsWith('/auth/register')
    if (err.response?.status === 401 && !isAuthCall) onUnauthorized()
    return Promise.reject(err)
  },
)

/** Human-readable message from an API error (FastAPI detail strings or validation lists). */
export function errorMessage(err, fallback = 'Something went wrong') {
  const detail = err?.response?.data?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail) && detail[0]?.msg) return detail[0].msg.replace(/^Value error, /, '')
  if (err?.code === 'ERR_NETWORK') return 'Cannot reach the Jarvis API, is it running?'
  return fallback
}

const data = (promise) => promise.then((res) => res.data)

export const register = (name, email, password) => data(api.post('/auth/register', { name, email, password }))
export const login = (email, password) => data(api.post('/auth/login', { email, password }))
export const fetchMe = () => data(api.get('/auth/me'))
export const exportData = () => data(api.get('/auth/me/export'))
export const deleteAccount = (confirmEmail) => data(api.delete('/auth/me', { data: { confirm_email: confirmEmail } }))

export const checkHealth = () => data(api.get('/health'))
export const fetchIntegrations = () => data(api.get('/integrations'))

export const sendCommand = (userInput) => data(api.post('/command', { user_input: userInput }))
export const fetchTasks = (params = {}) => data(api.get('/tasks', { params }))
export const fetchTask = (taskId) => data(api.get(`/tasks/${taskId}`))
export const deleteTask = (taskId) => data(api.delete(`/tasks/${taskId}`))

export const fetchMemory = () => data(api.get('/memory'))
export const saveMemory = (key, value) => data(api.post('/memory', { key, value }))
export const deleteMemory = (key) => data(api.delete(`/memory/${encodeURIComponent(key)}`))

export const approveTask = (taskId, changes) => data(api.post(`/tasks/${taskId}/approve`, changes))
export const declineTask = (taskId) => data(api.post(`/tasks/${taskId}/decline`))

export const bookQuote = (taskId, index, date, time) =>
  data(api.post(`/tasks/${taskId}/quotes/${index}/book`, { date, time }))

export const fetchVoices = () => data(api.get('/voices'))
export const chooseVoice = (voiceId) => data(api.put('/voices/selected', { voice_id: voiceId }))

export const fetchBookings = () => data(api.get('/bookings'))
export const cancelBooking = (bookingId) => data(api.post(`/bookings/${bookingId}/cancel`))
export const rescheduleBooking = (bookingId, date, time) =>
  data(api.post(`/bookings/${bookingId}/reschedule`, { date, time }))

export const fetchCalendarFeed = () => data(api.get('/bookings/calendar-feed'))
export const resetCalendarFeed = () => data(api.post('/bookings/calendar-feed/reset'))

export const saveBookingNotes = (bookingId, notes) => data(api.put(`/bookings/${bookingId}/notes`, { notes }))
export const startRepeating = (bookingId, everyWeeks) =>
  data(api.post(`/bookings/${bookingId}/repeat`, { every_weeks: everyWeeks }))
export const stopRepeating = (bookingId) => data(api.post(`/bookings/${bookingId}/stop-repeating`))
export const fetchRegulars = () => data(api.get('/regulars'))
export const forgetRegular = (service) => data(api.delete(`/regulars/${encodeURIComponent(service)}`))

export const fetchCalls = () => data(api.get('/voice/calls'))
export const fetchActiveCalls = () => data(api.get('/voice/active'))
export const fetchCall = (callId) => data(api.get(`/voice/calls/${callId}`))
export const hangUpCall = (callId) => data(api.post(`/voice/calls/${callId}/hangup`))

export const fetchScreening = () => data(api.get('/screening'))
export const saveScreenRule = (phone, action, label) => data(api.post('/screening/rules', { phone, action, label }))
export const deleteScreenRule = (ruleId) => data(api.delete(`/screening/rules/${ruleId}`))
export const fetchBriefing = () => data(api.get('/briefing'))
export const saveBriefing = (enabled, time) => data(api.put('/briefing', { enabled, time }))
export const previewBriefing = () => data(api.get('/briefing/preview'))

// "awaiting_approval" ends a poll too: nothing happens until the user decides.
export const TERMINAL = ['completed', 'partial', 'failed', 'awaiting_approval', 'scheduled']

/** A task can be "completed" while a step still waits on a live phone call. */
export const waitingOnCall = (task) =>
  task?.steps?.some((s) => s.status === 'deferred' || (s.status === 'completed' && s.output?.status === 'calling'))

/** Polls a task until it finishes (including any call it is waiting on), calling onUpdate with each snapshot. */
export function pollTask(taskId, onUpdate, { intervalMs = 1500, timeoutMs = 10 * 60_000 } = {}) {
  const started = Date.now()
  let timer
  let stopped = false
  const promise = new Promise((resolve, reject) => {
    const tick = async () => {
      if (stopped) return
      try {
        const task = await fetchTask(taskId)
        onUpdate(task)
        if (TERMINAL.includes(task.status) && !waitingOnCall(task)) return resolve(task)
        if (Date.now() - started > timeoutMs) return reject(new Error('Jarvis is taking too long, check back in History.'))
        timer = setTimeout(tick, intervalMs)
      } catch (err) {
        reject(err)
      }
    }
    tick()
  })
  promise.cancel = () => { stopped = true; clearTimeout(timer) }
  return promise
}
