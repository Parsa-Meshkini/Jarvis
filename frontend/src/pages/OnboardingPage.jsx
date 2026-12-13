import { ArrowRight, Clock, MapPin, Phone, User } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { errorMessage, saveMemory } from '../api'
import Logo from '../components/Logo'
import { Spinner } from '../components/StatusBadge'
import useAuthStore, { onboardedKey } from '../store/authStore'

const STEPS = [
  { key: 'name', icon: User, question: 'What should Jarvis call you?', hint: 'Used when booking on your behalf.', placeholder: 'Your first name' },
  { key: 'location', icon: MapPin, question: 'Where are you based?', hint: 'Jarvis searches for places near here.', placeholder: 'e.g. Toronto, ON' },
  { key: 'preferred_time', icon: Clock, question: 'When do appointments suit you?', hint: 'Jarvis aims for this window unless you say otherwise.', choices: ['morning', 'afternoon', 'evening'] },
  { key: 'phone', icon: Phone, question: 'Your phone number?', hint: 'Given to businesses for the booking. Optional.', placeholder: '+1 416 555 0123', type: 'tel', optional: true },
]

export default function OnboardingPage() {
  const navigate = useNavigate()
  const user = useAuthStore((s) => s.user)
  const [index, setIndex] = useState(0)
  const [answers, setAnswers] = useState({ name: user?.name?.split(' ')[0] || '' })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const input = useRef(null)
  const step = STEPS[index]
  const Icon = step.icon
  const value = answers[step.key] || ''

  useEffect(() => { input.current?.focus() }, [index])

  const finish = async (final) => {
    setBusy(true)
    setError('')
    try {
      for (const [key, v] of Object.entries(final)) {
        if (v?.trim()) await saveMemory(key, v.trim())
      }
      if (user?.id) localStorage.setItem(onboardedKey(user.id), 'true')
      navigate('/dashboard', { replace: true })
    } catch (err) {
      setError(errorMessage(err, 'Could not save your answers'))
      setBusy(false)
    }
  }

  const next = (override) => {
    const final = override !== undefined ? { ...answers, [step.key]: override } : answers
    setAnswers(final)
    if (index < STEPS.length - 1) setIndex(index + 1)
    else finish(final)
  }

  return (
    <main className="relative grid min-h-screen place-items-center overflow-hidden px-4 py-12">
      <div aria-hidden className="pointer-events-none absolute -bottom-40 left-1/2 h-[30rem] w-[30rem] -translate-x-1/2 rounded-full bg-brand-cyan/10 blur-[120px]" />
      <div className="relative w-full max-w-md">
        <div className="mb-8 flex items-center justify-between">
          <Logo to={null} />
          <span className="text-xs text-ink-400">{index + 1} of {STEPS.length}</span>
        </div>
        <div className="mb-8 h-1 overflow-hidden rounded-full bg-ink-800" role="progressbar"
          aria-valuemin={1} aria-valuemax={STEPS.length} aria-valuenow={index + 1}>
          <div className="h-full rounded-full bg-brand-gradient transition-all duration-500"
            style={{ width: `${((index + 1) / STEPS.length) * 100}%` }} />
        </div>

        <section key={step.key} className="card animate-fade-up p-6 sm:p-8">
          <span className="grid h-11 w-11 place-items-center rounded-xl bg-brand/10 text-brand-soft"><Icon size={20} /></span>
          <h1 className="mt-5 font-display text-2xl font-bold text-ink-100">{step.question}</h1>
          <p className="mt-1 text-sm text-ink-400">{step.hint}</p>

          {step.choices ? (
            <div className="mt-6 grid grid-cols-3 gap-2">
              {step.choices.map((choice) => (
                <button key={choice} type="button" onClick={() => next(choice)} disabled={busy}
                  className={`rounded-xl border px-3 py-3 text-sm capitalize transition-colors
                    ${value === choice ? 'border-brand bg-brand/10 text-ink-100' : 'border-ink-700 text-ink-300 hover:border-ink-500'}`}>
                  {choice}
                </button>
              ))}
            </div>
          ) : (
            <form className="mt-6 space-y-3" onSubmit={(e) => { e.preventDefault(); if (value.trim() || step.optional) next() }}>
              <label htmlFor={step.key} className="sr-only">{step.question}</label>
              <input id={step.key} ref={input} type={step.type || 'text'} className="input py-3.5 text-base" maxLength={500}
                placeholder={step.placeholder} value={value}
                onChange={(e) => setAnswers({ ...answers, [step.key]: e.target.value })} />
              <button type="submit" className="btn-primary w-full py-3" disabled={busy || (!value.trim() && !step.optional)}>
                {busy ? <Spinner /> : <>{index === STEPS.length - 1 ? 'Finish' : 'Continue'} <ArrowRight size={16} /></>}
              </button>
            </form>
          )}

          {error && <p role="alert" className="mt-3 text-sm text-bad">{error}</p>}

          <div className="mt-5 flex justify-between text-sm">
            <button type="button" className="text-ink-500 hover:text-ink-200 disabled:invisible" disabled={index === 0}
              onClick={() => setIndex(index - 1)}>Back</button>
            <button type="button" className="text-ink-500 hover:text-ink-200" onClick={() => next('')}>Skip</button>
          </div>
        </section>
      </div>
    </main>
  )
}
