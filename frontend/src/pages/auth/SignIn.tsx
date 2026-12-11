import { useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { motion } from 'framer-motion'
import { authApi } from '../../api/auth'
import { useAuthStore } from '../../store/auth'
import Button from '../../components/ui/Button'
import Input from '../../components/ui/Input'
import { apiErrorMessage } from '../../lib/apiError'

export default function SignIn() {
  const navigate = useNavigate()
  const { setTokens } = useAuthStore()

  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  async function handleSubmit(e: FormEvent) {
    e.preventDefault()
    if (!email || !password) {
      setError('Please fill in all fields.')
      return
    }
    setError('')
    setLoading(true)
    try {
      const tokens = await authApi.signIn(email, password)
      setTokens(tokens.access_token, tokens.refresh_token, tokens.expires_in)
      authApi.getMe().then((u) => useAuthStore.getState().setUser(u)).catch(() => {})
      // Every signed-in account passes through onboarding. The onboarding page
      // immediately sends completed/skipped accounts to the dashboard, while
      // pending accounts see the one-time bonus questions.
      navigate('/onboarding', { replace: true })
    } catch (err: unknown) {
      const msg =
        apiErrorMessage(err, 'Invalid email or password.')
      setError(msg)
    } finally {
      setLoading(false)
    }
  }

  function handleGoogle() {
    sessionStorage.setItem('post_auth_destination', '/onboarding')
    window.location.href = authApi.getGoogleAuthUrl()
  }

  return (
    <div className="min-h-screen bg-gray-50 dark:bg-zinc-950 flex items-center justify-center px-4">
      <motion.div
        initial={{ opacity: 0, y: 16 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.2, ease: 'easeOut' }}
        className="w-full max-w-sm"
      >
        <div className="bg-white dark:bg-zinc-900 rounded-2xl border border-gray-200 dark:border-zinc-800 p-8 shadow-sm">
          <div className="mb-8 text-center">
            <h1 className="text-xl font-semibold tracking-tight text-gray-900 dark:text-gray-50">
              PermitPilot
            </h1>
            <p className="mt-1 text-sm text-gray-500 dark:text-zinc-400">Sign in to your account</p>
          </div>

          <form onSubmit={handleSubmit} className="space-y-4" noValidate>
            <Input
              label="Email"
              type="email"
              placeholder="you@example.com"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              autoComplete="email"
              required
            />
            <div>
              <Input
                label="Password"
                type="password"
                placeholder="Your password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete="current-password"
                required
              />
              <div className="mt-1 text-right">
                <Link
                  to="/auth/forgot-password"
                  className="text-xs text-blue-600 dark:text-blue-400 hover:underline"
                >
                  Forgot password?
                </Link>
              </div>
            </div>

            {error && (
              <p className="text-sm text-red-600 dark:text-red-400">{error}</p>
            )}

            <Button type="submit" className="w-full" loading={loading}>
              Sign in
            </Button>
          </form>

          <div className="relative my-5">
            <div className="absolute inset-0 flex items-center">
              <div className="w-full border-t border-gray-200 dark:border-zinc-800" />
            </div>
            <div className="relative flex justify-center text-xs">
              <span className="px-2 bg-white dark:bg-zinc-900 text-gray-400 dark:text-zinc-500">
                or
              </span>
            </div>
          </div>

          <Button
            type="button"
            variant="secondary"
            className="w-full"
            onClick={handleGoogle}
          >
            <span className="font-bold text-blue-600 dark:text-blue-400 mr-1">G</span>
            Continue with Google
          </Button>

          <p className="mt-6 text-center text-sm text-gray-500 dark:text-zinc-400">
            Don't have an account?{' '}
            <Link
              to="/auth/signup"
              className="text-blue-600 dark:text-blue-400 hover:underline font-medium"
            >
              Sign up
            </Link>
          </p>
        </div>
      </motion.div>
    </div>
  )
}
