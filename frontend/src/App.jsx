import { Suspense, lazy } from 'react'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import useAuthStore, { onboardedKey } from './store/authStore'

// Each page is its own chunk: visitors don't download the dashboard, and the
// dashboard doesn't download the landing page.
const AuthCallback = lazy(() => import('./pages/AuthCallback'))
const AuthPage = lazy(() => import('./pages/AuthPage'))
const Dashboard = lazy(() => import('./pages/Dashboard'))
const HomePage = lazy(() => import('./pages/HomePage'))
const OnboardingPage = lazy(() => import('./pages/OnboardingPage'))

function SignedIn({ children }) {
  const token = useAuthStore((s) => s.token)
  return token ? children : <Navigate to="/login" replace />
}

function SignedOut({ children }) {
  const { token, user } = useAuthStore()
  if (!token) return children
  // Signing up or in lands here too, so new users still get onboarding.
  const onboarded = user?.id && localStorage.getItem(onboardedKey(user.id)) === 'true'
  return <Navigate to={onboarded ? '/dashboard' : '/onboarding'} replace />
}

export default function App() {
  return (
    <BrowserRouter>
      <Suspense fallback={<div className="min-h-screen bg-ink-950" />}>
        <Routes>
          <Route path="/" element={<HomePage />} />
          <Route path="/login" element={<SignedOut><AuthPage mode="login" /></SignedOut>} />
          <Route path="/signup" element={<SignedOut><AuthPage mode="signup" /></SignedOut>} />
          <Route path="/auth/callback" element={<AuthCallback />} />
          <Route path="/onboarding" element={<SignedIn><OnboardingPage /></SignedIn>} />
          <Route path="/dashboard" element={<SignedIn><Dashboard /></SignedIn>} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </Suspense>
    </BrowserRouter>
  )
}
