import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import AuthCallback from './pages/AuthCallback'
import AuthPage from './pages/AuthPage'
import Dashboard from './pages/Dashboard'
import HomePage from './pages/HomePage'
import OnboardingPage from './pages/OnboardingPage'
import useAuthStore, { onboardedKey } from './store/authStore'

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
      <Routes>
        <Route path="/" element={<HomePage />} />
        <Route path="/login" element={<SignedOut><AuthPage mode="login" /></SignedOut>} />
        <Route path="/signup" element={<SignedOut><AuthPage mode="signup" /></SignedOut>} />
        <Route path="/auth/callback" element={<AuthCallback />} />
        <Route path="/onboarding" element={<SignedIn><OnboardingPage /></SignedIn>} />
        <Route path="/dashboard" element={<SignedIn><Dashboard /></SignedIn>} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </BrowserRouter>
  )
}
