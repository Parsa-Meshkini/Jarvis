import { Link } from 'react-router-dom'

const SIZES = { sm: 'h-7 w-7', md: 'h-9 w-9', lg: 'h-14 w-14' }

export default function Logo({ size = 'md', withText = true, to = '/' }) {
  const content = (
    <span className="inline-flex items-center gap-2.5">
      <img src="/jarvis-logo.svg" alt="" className={`${SIZES[size]} rounded-xl`} />
      {withText && <span className="font-display text-lg font-bold tracking-tight text-ink-100">Jarvis</span>}
    </span>
  )
  return to ? <Link to={to} aria-label="Jarvis home">{content}</Link> : content
}
