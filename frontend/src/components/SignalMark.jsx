/** The logo's dot and "calling out" arcs. Animated while a call is live. */
export default function SignalMark({ live = false, className = 'h-6 w-6' }) {
  const arc = live ? 'animate-signal' : ''
  return (
    <svg viewBox="96 20 96 96" className={className} aria-hidden="true">
      <circle cx="120" cy="72" r="17" fill="currentColor" />
      <path d="M140.6 47.5 A32 32 0 0 1 147.7 88" fill="none" stroke="currentColor" strokeWidth="13"
        strokeLinecap="round" className={arc} />
      <path d="M156 29.1 A56 56 0 0 1 168.5 100" fill="none" stroke="currentColor" strokeWidth="13"
        strokeLinecap="round" className={arc} style={live ? { animationDelay: '0.25s' } : { opacity: 0.6 }} />
    </svg>
  )
}
