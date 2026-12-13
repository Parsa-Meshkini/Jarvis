import { useEffect, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { API_BASE, errorMessage, login, register } from '../api'
import Logo from '../components/Logo'
import { Spinner } from '../components/StatusBadge'
import useAuthStore, { onboardedKey } from '../store/authStore'

const OAUTH_ERRORS = {
  access_denied: 'Google sign-in was cancelled.',
  state_mismatch: 'That sign-in link expired. Please try again.',
  missing_token: 'Sign-in did not complete. Please try again.',
  session_failed: 'Sign-in did not complete. Please try again.',
  token_failed: 'Google could not verify the sign-in. Please try again.',
  no_email: 'Your Google account did not share a verified email.',
  google_unreachable: 'Could not reach Google. Check your connection and try again.',
}

function GoogleIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden="true">
      <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z" />
      <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z" />
      <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z" />
      <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z" />
    </svg>
  )
}

export default function AuthPage({ mode }) {
  const isLogin = mode === 'login'
  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const setAuth = useAuthStore((s) => s.setAuth)
  const [form, setForm] = useState({ name: '', email: '', password: '' })
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  // OAuth errors arrive as ?error= (frontend redirects) or #error= (API redirects).
  useEffect(() => {
    const code = params.get('error') || new URLSearchParams(window.location.hash.slice(1)).get('error')
    if (code) {
      setError(OAUTH_ERRORS[code] || 'Sign-in failed. Please try again.')
      setParams({}, { replace: true })
      window.history.replaceState(null, '', window.location.pathname)
    }
  }, [params, setParams])

  useEffect(() => { setError('') }, [mode])

  const set = (key) => (e) => setForm({ ...form, [key]: e.target.value })

  const submit = async (e) => {
    e.preventDefault()
    setBusy(true)
    setError('')
    try {
      const { user, token } = isLogin
        ? await login(form.email, form.password)
        : await register(form.name, form.email, form.password)
      setAuth(user, token)
      const onboarded = localStorage.getItem(onboardedKey(user.id)) === 'true'
      navigate(isLogin && onboarded ? '/dashboard' : '/onboarding', { replace: true })
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="relative grid min-h-screen place-items-center overflow-hidden px-4 py-12">
      <div aria-hidden className="pointer-events-none absolute -top-40 left-1/2 h-[32rem] w-[32rem] -translate-x-1/2 rounded-full bg-brand/20 blur-[120px]" />
      <div className="relative w-full max-w-sm">
        <div className="mb-8 flex justify-center"><Logo /></div>

        <div className="card p-6 sm:p-8">
          <h1 className="font-display text-2xl font-bold text-ink-100">{isLogin ? 'Welcome back' : 'Create your account'}</h1>
          <p className="mt-1 text-sm text-ink-400">
            {isLogin ? 'Sign in to pick up where you left off.' : 'Hand off your errands in under a minute.'}
          </p>

          <a href={`${API_BASE}/auth/google`} className="btn-ghost mt-6 w-full py-3">
            <GoogleIcon /> Continue with Google
          </a>
          <p className="mt-2 text-center text-xs text-ink-500">Google also connects your calendar.</p>

          <div className="my-6 flex items-center gap-3 text-xs text-ink-500">
            <span className="h-px flex-1 bg-ink-700" /> or with email <span className="h-px flex-1 bg-ink-700" />
          </div>

          <form onSubmit={submit} className="space-y-4" noValidate>
            {!isLogin && (
              <div>
                <label htmlFor="name" className="label">Name</label>
                <input id="name" className="input" autoComplete="name" required value={form.name} onChange={set('name')} />
              </div>
            )}
            <div>
              <label htmlFor="email" className="label">Email</label>
              <input id="email" type="email" className="input" autoComplete="email" required
                value={form.email} onChange={set('email')} />
            </div>
            <div>
              <label htmlFor="password" className="label">Password</label>
              <input id="password" type="password" className="input" required minLength={isLogin ? 1 : 8}
                autoComplete={isLogin ? 'current-password' : 'new-password'} value={form.password} onChange={set('password')} />
              {!isLogin && <p className="mt-1.5 text-xs text-ink-500">At least 8 characters.</p>}
            </div>

            {error && <p role="alert" className="rounded-xl border border-bad/30 bg-bad/5 px-3 py-2 text-sm text-ink-200">{error}</p>}

            <button type="submit" className="btn-primary w-full py-3" disabled={busy}>
              {busy && <Spinner />} {isLogin ? 'Sign in' : 'Create account'}
            </button>
          </form>
        </div>

        <p className="mt-6 text-center text-sm text-ink-400">
          {isLogin ? 'New to Jarvis? ' : 'Already have an account? '}
          <Link to={isLogin ? '/signup' : '/login'} className="font-medium text-brand-soft hover:underline">
            {isLogin ? 'Create an account' : 'Sign in'}
          </Link>
        </p>
      </div>
    </main>
  )
}
