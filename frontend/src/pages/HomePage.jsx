import { ArrowRight, Brain, CalendarCheck, Check, History, MapPin, Phone, Sparkles } from 'lucide-react'
import { Suspense, lazy, useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import Logo from '../components/Logo'
import useAuthStore from '../store/authStore'

// three.js only loads on this page, after the text has rendered.
const JarvisOrb = lazy(() => import('../components/JarvisOrb'))
const ScrollStory = lazy(() => import('../components/ScrollStory'))

const SCENARIOS = [
  { id: 'book', label: 'Book', request: 'Book me a haircut tomorrow afternoon', steps: [
    [MapPin, 'search_places', 'Throne Barbershop · ★ 4.8'], [CalendarCheck, 'check_calendar', 'Free 12:00–17:00'],
    [Phone, 'call_business', '“Perfect, you’re booked for 3pm”'], [CalendarCheck, 'add_to_calendar', 'Reminder 1h before']],
    done: 'Haircut at Throne Barbershop, tomorrow 3pm' },
  { id: 'reserve', label: 'Reserve', request: 'Table for 4 Friday at 7pm, somewhere Italian', steps: [
    [MapPin, 'search_places', 'Cabotto’s · ★ 4.7'], [CalendarCheck, 'check_calendar', 'Free 19:00–20:00'],
    [Phone, 'call_business', '“A table for four at 7, you’re all set”'], [CalendarCheck, 'add_to_calendar', 'Friday 7pm']],
    done: 'Table for 4 at Cabotto’s, Friday 7pm' },
  { id: 'quotes', label: 'Compare quotes', request: 'Get me quotes for an oil change nearby', steps: [
    [MapPin, 'search_places', '3 different shops'], [Phone, 'call · Mr. Lube', '$79 · tomorrow 9am'],
    [Phone, 'call · Great Canadian', '$65 · today 4pm'], [Phone, 'call · Jiffy', 'no answer, moved on']],
    done: 'Cheapest: Great Canadian, $65, tap to book' },
  { id: 'ask', label: 'Ask', request: 'Call the pharmacy and ask if they’re open Sunday', steps: [
    [MapPin, 'search_places', 'Shoppers Drug Mart · 0.4 km'], [Phone, 'ask_business', '“Yes, 10 to 6 on Sundays”']],
    done: 'Open Sunday, 10am–6pm' },
  { id: 'reschedule', label: 'Reschedule', request: 'Move my haircut to next Saturday morning', steps: [
    [Phone, 'reschedule_booking', '“Saturday at 10 works”'], [CalendarCheck, 'calendar', 'Event moved to Sat 10am']],
    done: 'Haircut moved to Saturday, 10am' },
]

const FEATURES = [
  { icon: Sparkles, title: 'Plans for you', text: 'Turns one sentence into concrete steps, what to search, when you’re free, who to call.' },
  { icon: MapPin, title: 'Finds real places', text: 'Searches Google Maps near you and picks the best-rated option, phone number included.' },
  { icon: Phone, title: 'Makes the call', text: 'Phones the business, handles the back-and-forth, and you can read along live.' },
  { icon: CalendarCheck, title: 'Respects your calendar', text: 'Checks your Google Calendar first and adds the booking once it’s confirmed.' },
  { icon: Brain, title: 'Remembers you', text: 'Your name, area and preferred times are used in every request.' },
  { icon: History, title: 'Shows its work', text: 'Every task keeps a step-by-step record of what Jarvis did and found.' },
]

/** Types one example out and plays its steps. Remounted per example (keyed), so each starts clean. */
function Terminal({ scenario, playing, onDone }) {
  const [typed, setTyped] = useState(0)
  const [shown, setShown] = useState(0)
  useEffect(() => {
    if (!playing) return undefined // paused while the section is off screen
    if (typed < scenario.request.length) {
      const t = setTimeout(() => setTyped(typed + 1), 32)
      return () => clearTimeout(t)
    }
    if (shown <= scenario.steps.length) {
      const t = setTimeout(() => setShown(shown + 1), shown === 0 ? 400 : 600)
      return () => clearTimeout(t)
    }
    const t = setTimeout(onDone, 2600) // linger on the result, then move to the next example
    return () => clearTimeout(t)
  }, [typed, shown, scenario, playing, onDone])

  return (
    <div className="card w-full p-5 text-left font-mono text-[13px] shadow-2xl shadow-brand/10 sm:p-6" aria-live="polite">
      <p className="text-ink-100">
        <span className="text-brand-soft">›</span> {scenario.request.slice(0, typed)}
        {typed < scenario.request.length && <span className="ml-0.5 inline-block h-4 w-[2px] translate-y-0.5 animate-pulse bg-brand" />}
      </p>
      <ul className="mt-4 min-h-[9.5rem] space-y-2.5">
        {scenario.steps.slice(0, shown).map(([Icon, tool, text]) => (
          <li key={tool} className="flex animate-fade-up items-center gap-3">
            <span className="grid h-6 w-6 shrink-0 place-items-center rounded-md bg-ink-800 text-ink-300"><Icon size={13} /></span>
            <span className="hidden text-ink-400 sm:inline">{tool}</span>
            <span className="ml-auto truncate text-ink-200">{text}</span>
          </li>
        ))}
      </ul>
      <p className={`mt-4 flex items-center gap-2 rounded-lg bg-ok/10 px-3 py-2 text-ok transition-opacity ${shown > scenario.steps.length ? 'opacity-100' : 'opacity-0'}`}>
        <Check size={14} /> {scenario.done}
      </p>
    </div>
  )
}

export function Showcase() {
  const [index, setIndex] = useState(0)
  const [visible, setVisible] = useState(false)
  const section = useRef(null)
  const next = useCallback(() => setIndex((i) => (i + 1) % SCENARIOS.length), [])

  // Only play while on screen: otherwise the examples run on during the long scroll
  // story above, and the first one you see is already Reserve or later.
  useEffect(() => {
    if (!section.current || typeof IntersectionObserver === 'undefined') {
      setVisible(true)
      return undefined
    }
    const observer = new IntersectionObserver(([entry]) => setVisible(entry.isIntersecting), { threshold: 0.35 })
    observer.observe(section.current)
    return () => observer.disconnect()
  }, [])

  return (
    <section ref={section} className="relative mx-auto max-w-4xl px-4 py-24 sm:px-6" aria-labelledby="showcase">
      <h2 id="showcase" className="text-center font-display text-3xl font-bold text-ink-100 sm:text-4xl">One sentence. Any errand.</h2>
      <p className="mx-auto mt-3 max-w-xl text-center text-ink-300">Jarvis books, reserves, compares, asks and reschedules, here’s what each looks like.</p>
      <div role="tablist" aria-label="Examples" className="mt-8 flex flex-wrap justify-center gap-2">
        {SCENARIOS.map((s, i) => (
          <button key={s.id} type="button" role="tab" aria-selected={i === index} onClick={() => setIndex(i)}
            className={`rounded-full border px-4 py-2 text-sm transition-colors ${i === index
              ? 'border-brand bg-brand/10 text-ink-100' : 'border-ink-700 text-ink-300 hover:border-ink-500'}`}>
            {s.label}
          </button>
        ))}
      </div>
      <div className="mx-auto mt-6 max-w-2xl" role="tabpanel"><Terminal key={SCENARIOS[index].id} scenario={SCENARIOS[index]} playing={visible} onDone={next} /></div>
    </section>
  )
}

export default function HomePage() {
  const signedIn = useAuthStore((s) => Boolean(s.token))
  const cta = signedIn ? '/dashboard' : '/signup'

  return (
    <div className="relative overflow-x-clip">
      <div aria-hidden className="pointer-events-none absolute -top-48 left-1/2 h-[40rem] w-[60rem] -translate-x-1/2 rounded-full bg-brand/15 blur-[140px]" />

      <nav className="relative mx-auto flex max-w-6xl items-center justify-between px-4 py-5 sm:px-6">
        <Logo />
        <div className="flex items-center gap-2">
          {signedIn ? (
            <Link to="/dashboard" className="btn-primary">Open dashboard <ArrowRight size={16} /></Link>
          ) : (
            <>
              <Link to="/login" className="btn-quiet px-4 py-2.5 text-sm">Sign in</Link>
              <Link to="/signup" className="btn-primary">Get started</Link>
            </>
          )}
        </div>
      </nav>

      <main>
        <header className="relative mx-auto flex min-h-[calc(100dvh-5rem)] max-w-6xl flex-col justify-center px-4 pb-10 pt-2 sm:px-6 lg:pt-6">
          <div className="grid items-center gap-2 sm:gap-4 lg:grid-cols-[1.05fr_1fr] lg:gap-8">
            {/* The 3D entrance: above the headline on phones, beside it on desktop */}
            <div className="relative mx-auto aspect-square w-full max-w-[11rem] sm:max-w-[16rem] lg:order-2 lg:max-w-[28rem] xl:max-w-[30rem]">
              <div aria-hidden className="absolute inset-[18%] rounded-full bg-brand/25 blur-[80px]" />
              <Suspense fallback={null}>
                <JarvisOrb className="absolute inset-0" />
              </Suspense>
            </div>
            <div className="text-center lg:order-1 lg:text-left">
              <p className="chip animate-fade-up text-xs sm:text-sm">
                <span className="h-1.5 w-1.5 rounded-full bg-ok" /> Your errands, handled from one sentence
              </p>
              <h1 className="mt-5 animate-fade-up font-display text-[2.1rem] font-extrabold leading-[1.05] tracking-tight text-ink-100 sm:mt-6 sm:text-5xl xl:text-[3.4rem]">
                The assistant that <span className="text-gradient">picks up the phone</span> for you
              </h1>
              <p className="mx-auto mt-5 max-w-xl animate-fade-up text-base text-ink-300 sm:mt-6 sm:text-lg lg:mx-0">
                Tell Jarvis what you need. It finds the right place, checks your calendar, calls to book, and saves it, while you get on with your day.
              </p>
              <div className="mt-7 flex animate-fade-up flex-wrap justify-center gap-3 sm:mt-9 lg:justify-start">
                <Link to={cta} className="btn-primary px-6 py-3 text-[15px]">
                  {signedIn ? 'Open dashboard' : 'Try Jarvis'} <ArrowRight size={16} />
                </Link>
                {!signedIn && <Link to="/login" className="btn-ghost px-6 py-3 text-[15px]">I have an account</Link>}
              </div>
              <ul className="mt-6 flex animate-fade-up flex-wrap justify-center gap-2 sm:mt-8 lg:justify-start" aria-label="What Jarvis does">
                {SCENARIOS.map((s) => <li key={s.id} className="chip">{s.label}</li>)}
              </ul>
            </div>
          </div>
        </header>

        <Suspense fallback={<div className="h-[100dvh]" />}>
          <ScrollStory />
        </Suspense>

        <Showcase />

        <section className="relative mx-auto max-w-6xl px-4 pb-24 sm:px-6" aria-labelledby="features">
          <h2 id="features" className="text-center font-display text-3xl font-bold text-ink-100">What Jarvis does</h2>
          <div className="mt-10 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {FEATURES.map(({ icon: Icon, title, text }) => (
              <div key={title} className="card p-6 transition-colors hover:border-ink-600">
                <span className="grid h-10 w-10 place-items-center rounded-xl bg-brand/10 text-brand-soft"><Icon size={18} /></span>
                <h3 className="mt-4 font-display text-lg font-semibold text-ink-100">{title}</h3>
                <p className="mt-2 text-sm leading-relaxed text-ink-400">{text}</p>
              </div>
            ))}
          </div>
        </section>

        <section className="relative mx-auto mb-20 max-w-6xl px-4 sm:px-6">
          <div className="card overflow-hidden bg-gradient-to-br from-brand/15 via-ink-900 to-brand-cyan/10 px-6 py-14 text-center">
            <h2 className="font-display text-3xl font-bold text-ink-100 sm:text-4xl">Stop sitting on hold.</h2>
            <p className="mx-auto mt-3 max-w-md text-ink-300">Setup takes a minute. Tell Jarvis your area and preferred times and it does the rest.</p>
            <Link to={cta} className="btn-primary mt-8 px-6 py-3 text-[15px]">
              {signedIn ? 'Open dashboard' : 'Create your account'} <ArrowRight size={16} />
            </Link>
          </div>
        </section>
      </main>

      <footer className="border-t border-ink-800">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-6 text-xs text-ink-500 sm:px-6">
          <Logo size="sm" />
          <p>FastAPI · OpenAI · Google Maps · Google Calendar · Twilio · ElevenLabs</p>
        </div>
      </footer>
    </div>
  )
}
