import { ArrowRight, Brain, CalendarCheck, Check, History, MapPin, Phone, Sparkles } from 'lucide-react'
import { Suspense, lazy, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import Logo from '../components/Logo'
import useAuthStore from '../store/authStore'

// three.js only loads on this page, after the text has rendered.
const JarvisOrb = lazy(() => import('../components/JarvisOrb'))
const ScrollStory = lazy(() => import('../components/ScrollStory'))

const DEMO_REQUEST = 'Book me a haircut tomorrow afternoon'
const DEMO_STEPS = [
  { icon: MapPin, tool: 'search_places', text: 'Throne Barbershop · ★ 4.8' },
  { icon: CalendarCheck, tool: 'check_calendar', text: 'Free 12:00–17:00' },
  { icon: Phone, tool: 'call_business', text: 'Booked for 2pm' },
  { icon: CalendarCheck, tool: 'add_to_calendar', text: 'Added to Google Calendar' },
]

const FEATURES = [
  { icon: Sparkles, title: 'Plans for you', text: 'Turns one sentence into concrete steps — what to search, when you’re free, who to call.' },
  { icon: MapPin, title: 'Finds real places', text: 'Searches Google Maps near you and picks the best-rated option, phone number included.' },
  { icon: Phone, title: 'Makes the call', text: 'Phones the business, handles the back-and-forth, and you can read along live.' },
  { icon: CalendarCheck, title: 'Respects your calendar', text: 'Checks your Google Calendar first and adds the booking once it’s confirmed.' },
  { icon: Brain, title: 'Remembers you', text: 'Your name, area and preferred times are used in every request.' },
  { icon: History, title: 'Shows its work', text: 'Every task keeps a step-by-step record of what Jarvis did and found.' },
]

function Demo() {
  const [typed, setTyped] = useState(0)
  const [shown, setShown] = useState(0)

  useEffect(() => {
    if (typed < DEMO_REQUEST.length) {
      const t = setTimeout(() => setTyped(typed + 1), 38)
      return () => clearTimeout(t)
    }
    if (shown <= DEMO_STEPS.length) {
      const t = setTimeout(() => setShown(shown + 1), shown === 0 ? 450 : 650)
      return () => clearTimeout(t)
    }
  }, [typed, shown])

  return (
    <div className="card relative mx-auto w-full max-w-lg p-5 text-left font-mono text-[13px] shadow-2xl shadow-brand/10 sm:p-6">
      <div className="mb-4 flex gap-1.5" aria-hidden>
        <span className="h-2.5 w-2.5 rounded-full bg-ink-600" />
        <span className="h-2.5 w-2.5 rounded-full bg-ink-600" />
        <span className="h-2.5 w-2.5 rounded-full bg-ink-600" />
      </div>
      <p className="text-ink-100">
        <span className="text-brand-soft">›</span> {DEMO_REQUEST.slice(0, typed)}
        {typed < DEMO_REQUEST.length && <span className="ml-0.5 inline-block h-4 w-[2px] translate-y-0.5 animate-pulse bg-brand" />}
      </p>
      <ul className="mt-4 space-y-2.5" aria-hidden>
        {DEMO_STEPS.slice(0, shown).map(({ icon: Icon, tool, text }) => (
          <li key={tool} className="flex animate-fade-up items-center gap-3">
            <span className="grid h-6 w-6 shrink-0 place-items-center rounded-md bg-ink-800 text-ink-300"><Icon size={13} /></span>
            <span className="hidden text-ink-400 sm:inline">{tool}</span>
            <span className="ml-auto truncate text-ink-200">{text}</span>
          </li>
        ))}
      </ul>
      {shown > DEMO_STEPS.length && (
        <p className="mt-4 flex animate-fade-up items-center gap-2 rounded-lg bg-ok/10 px-3 py-2 text-ok">
          <Check size={14} /> Haircut at Throne Barbershop, tomorrow 2pm
        </p>
      )}
    </div>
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

      <header className="relative mx-auto max-w-6xl px-4 pb-20 pt-6 sm:px-6 lg:pt-10">
        <div className="grid items-center gap-4 lg:grid-cols-[1.05fr_1fr] lg:gap-6">
          {/* The 3D entrance: above the headline on phones, beside it on desktop */}
          <div className="relative mx-auto aspect-square w-full max-w-[15rem] sm:max-w-[22rem] lg:order-2 lg:max-w-[30rem]">
            <div aria-hidden className="absolute inset-[18%] rounded-full bg-brand/25 blur-[80px]" />
            <Suspense fallback={null}>
              <JarvisOrb className="absolute inset-0" />
            </Suspense>
          </div>
          <div className="text-center lg:order-1 lg:text-left">
            <p className="chip animate-fade-up">
              <span className="h-1.5 w-1.5 rounded-full bg-ok" /> Your errands, handled from one sentence
            </p>
            <h1 className="mt-6 animate-fade-up font-display text-4xl font-extrabold leading-[1.05] tracking-tight text-ink-100 sm:text-6xl lg:text-5xl xl:text-[3.4rem]">
              The assistant that <span className="text-gradient">picks up the phone</span> for you
            </h1>
            <p className="mx-auto mt-6 max-w-xl animate-fade-up text-lg text-ink-300 lg:mx-0">
              Tell Jarvis what you need. It finds the right place, checks your calendar, calls to book, and saves it — while you get on with your day.
            </p>
            <div className="mt-9 flex animate-fade-up flex-wrap justify-center gap-3 lg:justify-start">
              <Link to={cta} className="btn-primary px-6 py-3 text-[15px]">
                {signedIn ? 'Open dashboard' : 'Try Jarvis'} <ArrowRight size={16} />
              </Link>
              {!signedIn && <Link to="/login" className="btn-ghost px-6 py-3 text-[15px]">I have an account</Link>}
            </div>
          </div>
        </div>
        <div className="mt-14 animate-fade-up"><Demo /></div>
      </header>

      <Suspense fallback={<div className="h-[100dvh]" />}>
        <ScrollStory />
      </Suspense>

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

      <footer className="border-t border-ink-800">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-6 text-xs text-ink-500 sm:px-6">
          <Logo size="sm" />
          <p>FastAPI · OpenAI · Google Maps · Google Calendar · Twilio · ElevenLabs</p>
        </div>
      </footer>
    </div>
  )
}
