import { useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { motion } from 'framer-motion'
import { authApi } from '../../api/auth'
import { useAuthStore } from '../../store/auth'
import Button from '../../components/ui/Button'
import Input from '../../components/ui/Input'
import { apiErrorMessage } from '../../lib/apiError'

export default function SignUp() {
  const navigate = useNavigate()
  const { setTokens } = useAuthStore()

  const [name, setName] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [loading, setLoading] = useState(false)
  const [errors, setErrors] = useState<{ name?: string; email?: string; password?: string; form?: string }>({})

  function validate(): boolean {
    const newErrors: typeof errors = {}
    if (!name.trim()) newErrors.name = 'Name is required.'
    if (!email) newErrors.email = 'Email is required.'
    else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) newErrors.email = 'Enter a valid email.'
    if (!password) newErrors.password = 'Password is required.'
    else if (password.length < 10) newErrors.password = 'Password must be at least 10 characters.'
    setErrors(newErrors)
    return Object.keys(newErrors).length === 0
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault()
    if (!validate()) return
    setErrors({})
    setLoading(true)
    try {
      const tokens = await authApi.signUp(email, password, name)
      setTokens(tokens.access_token, tokens.refresh_token, tokens.expires_in)
      authApi.getMe().then((u) => useAuthStore.getState().setUser(u)).catch(() => {})
      navigate('/onboarding', { replace: true })
    } catch (err: unknown) {
      const msg =
        apiErrorMessage(err, 'Something went wrong. Please try again.')
      setErrors({ form: msg })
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
            <p className="mt-1 text-sm text-gray-500 dark:text-zinc-400">Create your account</p>
          </div>

          <form onSubmit={handleSubmit} className="space-y-4" noValidate>
            <Input
              label="Name"
              type="text"
              placeholder="Your full name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              error={errors.name}
              autoComplete="name"
            />
            <Input
              label="Email"
              type="email"
              placeholder="you@example.com"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              error={errors.email}
              autoComplete="email"
            />
            <Input
              label="Password"
              type="password"
              // 10, not 8. The API is `Field(min_length=10)` and this form
              // rejects under 10 too — so the placeholder was inviting a
              // password that the field beneath it refuses, and the first
              // thing a new user saw was their own form contradicting itself.
              placeholder="At least 10 characters"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              error={errors.password}
              autoComplete="new-password"
            />

            {errors.form && (
              <p className="text-sm text-red-600 dark:text-red-400">{errors.form}</p>
            )}

            <Button type="submit" className="w-full" loading={loading}>
              Create account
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
            Already have an account?{' '}
            <Link
              to="/auth/signin"
              className="text-blue-600 dark:text-blue-400 hover:underline font-medium"
            >
              Sign in
            </Link>
          </p>
        </div>
      </motion.div>
    </div>
  )
}
