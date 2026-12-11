import { BrowserRouter, Routes, Route, Navigate, useLocation, Link } from 'react-router-dom'
import { AnimatePresence } from 'framer-motion'
import { useEffect } from 'react'
import { useAuthStore } from './store/auth'
import { captureAttribution } from './lib/attribution'
import AuthGuard from './components/layout/AuthGuard'
import ErrorBoundary from './components/layout/ErrorBoundary'
import Navbar from './components/layout/Navbar'
import SignIn from './pages/auth/SignIn'
import SignUp from './pages/auth/SignUp'
import Callback from './pages/auth/Callback'
import Dashboard from './pages/dashboard/Dashboard'
import NewReview from './pages/review/NewReview'
import ReviewDetail from './pages/review/ReviewDetail'
import Settings from './pages/settings/Settings'
import Pricing from './pages/pricing/Pricing'
import VerifyEmail from './pages/auth/VerifyEmail'
import ForgotPassword from './pages/auth/ForgotPassword'
import ResetPassword from './pages/auth/ResetPassword'
import PrivacyPolicy from './pages/legal/PrivacyPolicy'
import Terms from './pages/legal/Terms'
import Onboarding from './pages/onboarding/Onboarding'
// Experimental — renders an "unavailable" notice unless the backend runs with
// ENABLE_PERMIT_BUILDER=true, so the route is harmless if it ever ships.
import PermitBuilder from './pages/builder/PermitBuilder'

function RootRoute() {
  const token = useAuthStore((s) => s.accessToken)
  if (token) return <Navigate to="/dashboard" replace />
  return (
    <main className="mx-auto max-w-lg px-6 py-20">
      <h1 className="text-3xl font-semibold">PermitPilot</h1>
      <p className="mt-3 text-sm text-gray-600 dark:text-zinc-400">
        Prepare and review residential permit packets.
      </p>
      <div className="mt-6 flex gap-4">
        <Link className="text-blue-600 underline" to="/auth/signin">Sign in</Link>
        <Link className="text-blue-600 underline" to="/auth/signup">Create an account</Link>
      </div>
    </main>
  )
}

function AttributionCapture() {
  const location = useLocation()
  useEffect(() => {
    captureAttribution(location.search, location.pathname)
  }, [location.search, location.pathname])
  return null
}

export default function App() {
  const initTheme = useEffect(() => {
    // Theme is applied by the inline script in index.html on first load.
    // This just ensures the store is synced.
    const stored = localStorage.getItem('theme')
    if (!stored) localStorage.setItem('theme', 'system')
  }, [])
  void initTheme

  return (
    <BrowserRouter>
      <AttributionCapture />
      {/* Inside BrowserRouter so the fallback's "Go to dashboard" is a real
          link, and around Routes rather than around each page: a throw in any
          screen should cost that screen, and the boundary needs to sit above
          whatever unmounted. Without one, React tears down the entire tree and
          the user gets a blank page — which is exactly what the 2026-09-06
          signup 422 did. */}
      <ErrorBoundary>
      <AnimatePresence mode="wait">
        <Routes>
          <Route path="/" element={<RootRoute />} />

          {/* Public auth routes */}
          <Route path="/auth/signin" element={<SignIn />} />
          <Route path="/auth/signup" element={<SignUp />} />
          <Route path="/auth/callback" element={<Callback />} />
          <Route path="/verify" element={<VerifyEmail />} />
          <Route path="/auth/forgot-password" element={<ForgotPassword />} />
          <Route path="/auth/reset-password" element={<ResetPassword />} />

          {/* Protected routes */}
          <Route
            path="/dashboard"
            element={
              <AuthGuard>
                <>
                  <Navbar />
                  <Dashboard />
                </>
              </AuthGuard>
            }
          />
          <Route
            path="/onboarding"
            element={
              <AuthGuard>
                <Onboarding />
              </AuthGuard>
            }
          />
          <Route
            path="/review/new"
            element={
              <AuthGuard>
                <>
                  <Navbar />
                  <NewReview />
                </>
              </AuthGuard>
            }
          />
          <Route
            path="/review/:id"
            element={
              <AuthGuard>
                <>
                  <Navbar />
                  <ReviewDetail />
                </>
              </AuthGuard>
            }
          />
          <Route
            path="/settings"
            element={
              <AuthGuard>
                <>
                  <Navbar />
                  <Settings />
                </>
              </AuthGuard>
            }
          />

          <Route
            path="/pricing"
            element={
              <>
                <Navbar />
                <Pricing />
              </>
            }
          />

          <Route path="/privacy" element={<PrivacyPolicy />} />
          <Route path="/terms" element={<Terms />} />

          <Route path="/builder" element={<PermitBuilder />} />

          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </AnimatePresence>
      </ErrorBoundary>
    </BrowserRouter>
  )
}
