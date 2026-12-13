import { ArrowUp } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Spinner } from './StatusBadge'

const SUGGESTIONS = [
  'Book me a haircut tomorrow afternoon',
  'Find a quiet coffee shop near me',
  'Am I free Friday evening?',
]

export default function CommandInput({ onSubmit, busy }) {
  const [value, setValue] = useState('')
  const ref = useRef(null)

  // "/" focuses the command bar from anywhere on the page.
  useEffect(() => {
    const focus = (e) => {
      const tag = document.activeElement?.tagName
      if (e.key === '/' && tag !== 'INPUT' && tag !== 'TEXTAREA') {
        e.preventDefault()
        ref.current?.focus()
      }
    }
    window.addEventListener('keydown', focus)
    return () => window.removeEventListener('keydown', focus)
  }, [])

  const submit = (text) => {
    const trimmed = text.trim()
    if (!trimmed || busy) return
    onSubmit(trimmed)
    setValue('')
  }

  return (
    <div>
      <form onSubmit={(e) => { e.preventDefault(); submit(value) }}
        className={`flex items-center gap-2 rounded-2xl border bg-ink-900 p-2 pl-4 transition-colors
          ${busy ? 'border-brand/50' : 'border-ink-700 focus-within:border-brand/70'}`}>
        <label htmlFor="command" className="sr-only">Ask Jarvis</label>
        <input
          id="command"
          ref={ref}
          value={value}
          onChange={(e) => setValue(e.target.value)}
          maxLength={1000}
          disabled={busy}
          autoComplete="off"
          placeholder="Ask Jarvis to find, check or book something…"
          className="min-w-0 flex-1 bg-transparent py-2 text-[15px] text-ink-100 placeholder:text-ink-500 focus:outline-none disabled:opacity-60"
        />
        <kbd className="hidden rounded-md border border-ink-700 px-1.5 py-0.5 font-mono text-[11px] text-ink-500 sm:block">/</kbd>
        <button type="submit" disabled={busy || !value.trim()} aria-label="Run command"
          className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-brand text-white transition-colors hover:bg-brand-soft disabled:bg-ink-700 disabled:text-ink-400">
          {busy ? <Spinner /> : <ArrowUp size={18} />}
        </button>
      </form>
      <div className="mt-3 flex flex-wrap gap-2">
        {SUGGESTIONS.map((s) => (
          <button key={s} type="button" disabled={busy} onClick={() => submit(s)}
            className="chip transition-colors hover:border-brand/50 hover:text-ink-100 disabled:opacity-40">
            {s}
          </button>
        ))}
      </div>
    </div>
  )
}
