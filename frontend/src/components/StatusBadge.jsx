const STYLES = {
  completed:     ['text-ok', 'bg-ok', 'done'],
  booked:        ['text-ok', 'bg-ok', 'booked'],
  partial:       ['text-warn', 'bg-warn', 'partly done'],
  failed:        ['text-bad', 'bg-bad', 'failed'],
  skipped:       ['text-ink-400', 'bg-ink-500', 'skipped'],
  deferred:      ['text-brand-cyan', 'bg-brand-cyan', 'waiting on call'],
  queued:        ['text-ink-300', 'bg-ink-400', 'queued'],
  planning:      ['text-brand-soft', 'bg-brand', 'planning'],
  executing:     ['text-brand-soft', 'bg-brand', 'working'],
  pending:       ['text-ink-400', 'bg-ink-500', 'pending'],
  calling:       ['text-brand-cyan', 'bg-brand-cyan', 'calling'],
  ringing:       ['text-brand-cyan', 'bg-brand-cyan', 'ringing'],
  'in-progress': ['text-brand-cyan', 'bg-brand-cyan', 'on the call'],
  unavailable:   ['text-warn', 'bg-warn', 'no availability'],
  ended:         ['text-ink-300', 'bg-ink-400', 'ended'],
  'no-answer':   ['text-warn', 'bg-warn', 'no answer'],
  busy:          ['text-warn', 'bg-warn', 'line busy'],
  awaiting_approval: ['text-brand-soft', 'bg-brand', 'needs your OK'],
  scheduled:     ['text-brand-cyan', 'bg-brand-cyan', 'call scheduled'],
  answered:      ['text-ok', 'bg-ok', 'answered'],
  cancelled:     ['text-ink-300', 'bg-ink-400', 'cancelled'],
  stopped:       ['text-ink-300', 'bg-ink-400', 'you hung up'],
  canceled:      ['text-ink-300', 'bg-ink-400', 'cancelled'],
  failed_call:   ['text-bad', 'bg-bad', 'call failed'],
  'in-menu':      ['text-brand-cyan', 'bg-brand-cyan', 'in the menu'],
  'on-hold':      ['text-brand-cyan', 'bg-brand-cyan', 'on hold'],
  'human-check':  ['text-brand-cyan', 'bg-brand-cyan', 'checking'],
  transferring:   ['text-brand-cyan', 'bg-brand-cyan', 'calling you'],
  connected:      ['text-ok', 'bg-ok', 'connected'],
  missed:         ['text-warn', 'bg-warn', 'missed you'],
  'hold-timeout': ['text-warn', 'bg-warn', 'gave up on hold'],
  closed:         ['text-warn', 'bg-warn', 'closed'],
  stuck:          ['text-warn', 'bg-warn', 'stuck in menu'],
  offered:        ['text-ok', 'bg-ok', 'got an offer'],
  'no-offer':     ['text-ink-300', 'bg-ink-400', 'no offer'],
  verification:   ['text-warn', 'bg-warn', 'needs you to verify'],
  screened:      ['text-ok', 'bg-ok', 'message taken'],
  blocked:       ['text-ink-400', 'bg-ink-500', 'blocked'],
  forwarded:     ['text-ok', 'bg-ok', 'put through'],
}

const LIVE = new Set([
  'planning', 'executing', 'calling', 'ringing', 'in-progress', 'queued', 'awaiting_approval',
  'in-menu', 'on-hold', 'human-check', 'transferring', 'connected',
])

export default function StatusBadge({ status }) {
  const [text, dot, label] = STYLES[status] || ['text-ink-300', 'bg-ink-400', status || 'unknown']
  return (
    <span className={`inline-flex items-center gap-1.5 whitespace-nowrap text-xs font-medium ${text}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${dot} ${LIVE.has(status) ? 'animate-pulse' : ''}`} />
      {label}
    </span>
  )
}

export function Spinner({ className = 'h-4 w-4' }) {
  return <span className={`inline-block animate-spin rounded-full border-2 border-current border-t-transparent ${className}`} />
}
