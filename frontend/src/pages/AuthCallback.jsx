import { useEffect, useRef } from 'react'
import { useNavigate } from 'react-router-dom'
import { Spinner } from '../components/StatusBadge'
import useAuthStore, { onboardedKey } from '../store/authStore'

/** Google sign-in lands here with the session token in the URL fragment. */
export default function AuthCallback() {
  const navigate = useNavigate()
  const { setAuth, refreshUser } = useAuthStore()
  const done = useRef(false)

  useEffect(() => {
    if (done.current) return
    done.current = true

    const params = new URLSearchParams(window.location.hash.slice(1))
    window.history.replaceState(null, '', window.location.pathname) // drop the token from the address bar
    const token = params.get('token')
    if (!token) {
      navigate('/login?error=missing_token', { replace: true })
      return
    }

    setAuth(null, token)
    refreshUser()
      .then((user) => {
        const isNew = params.get('new') === '1'
        const onboarded = localStorage.getItem(onboardedKey(user.id)) === 'true'
        navigate(isNew || !onboarded ? '/onboarding' : '/dashboard', { replace: true })
      })
      .catch(() => navigate('/login?error=session_failed', { replace: true }))
  }, [navigate, setAuth, refreshUser])

  return (
    <main className="grid min-h-screen place-items-center">
      <p className="flex items-center gap-3 text-sm text-ink-400"><Spinner /> Signing you in…</p>
    </main>
  )
}
