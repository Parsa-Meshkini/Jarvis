import { ArrowUp, Mic, Square } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Spinner } from './StatusBadge'

// The browser's own speech recognition — free, no API key. Absent in Firefox.
const Recognition = typeof window !== 'undefined' && (window.SpeechRecognition || window.webkitSpeechRecognition)

export default function CommandInput({ onSubmit, busy }) {
  const [value, setValue] = useState('')
  const [listening, setListening] = useState(false)
  const ref = useRef(null)
  const recognizer = useRef(null)

  const listen = () => {
    const rec = new Recognition()
    rec.lang = navigator.language || 'en-US'
    rec.interimResults = true
    rec.onresult = (e) => setValue(Array.from(e.results).map((r) => r[0].transcript).join(''))
    rec.onend = () => { setListening(false); ref.current?.focus() }
    rec.onerror = () => setListening(false)
    recognizer.current = rec
    setValue('')
    setListening(true)
    rec.start()
  }
  const stopListening = () => recognizer.current?.stop()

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
          placeholder={listening ? 'Listening…' : 'Ask Jarvis to find, book, ask or cancel something…'}
          className="min-w-0 flex-1 bg-transparent py-2 text-[15px] text-ink-100 placeholder:text-ink-500 focus:outline-none disabled:opacity-60"
        />
        <kbd className="hidden rounded-md border border-ink-700 px-1.5 py-0.5 font-mono text-xs text-ink-500 sm:block">/</kbd>
        {Recognition && (
          <button type="button" onClick={listening ? stopListening : listen} disabled={busy}
            aria-label={listening ? 'Stop listening' : 'Speak a command'} aria-pressed={listening}
            className={`grid h-10 w-10 shrink-0 place-items-center rounded-xl transition-colors
              ${listening ? 'bg-bad/15 text-bad' : 'text-ink-400 hover:bg-ink-800 hover:text-ink-100'}`}>
            {listening ? <Square size={14} fill="currentColor" /> : <Mic size={18} />}
          </button>
        )}
        <button type="submit" disabled={busy || !value.trim()} aria-label="Run command"
          className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-brand text-white transition-colors hover:bg-brand/90 disabled:bg-ink-700 disabled:text-ink-400">
          {busy ? <Spinner /> : <ArrowUp size={18} />}
        </button>
      </form>
    </div>
  )
}
