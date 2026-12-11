import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { motion } from 'framer-motion'
import { authApi } from '../../api/auth'
import { apiErrorMessage } from '../../lib/apiError'

type Status = 'loading' | 'success' | 'error'

export default function VerifyEmail() {
  const [params] = useSearchParams()
  const token = params.get('token') ?? ''
  const [status, setStatus] = useState<Status>('loading')
  const [errorMsg, setErrorMsg] = useState('')

  useEffect(() => {
    if (!token) {
      setErrorMsg('No verification token found in the link.')
      setStatus('error')
      return
    }
    authApi
      .verifyEmail(token)
      .then(() => setStatus('success'))
      .catch((err: unknown) => {
        const msg =
          apiErrorMessage(err, 'This link is invalid or has expired.')
        setErrorMsg(msg)
        setStatus('error')
      })
  }, [token])

  return (
    <div className="min-h-screen bg-gray-50 dark:bg-zinc-950 flex items-center justify-center px-4">
      <motion.div
        initial={{ opacity: 0, y: 16 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.2, ease: 'easeOut' }}
        className="w-full max-w-sm"
      >
        <div className="bg-white dark:bg-zinc-900 rounded-2xl border border-gray-200 dark:border-zinc-800 p-8 shadow-sm text-center">
          <h1 className="text-xl font-semibold tracking-tight text-gray-900 dark:text-gray-50 mb-2">
            PermitPilot
          </h1>

          {status === 'loading' && (
            <p className="text-sm text-gray-500 dark:text-zinc-400 mt-4">Verifying your email…</p>
          )}

          {status === 'success' && (
            <>
              <p className="mt-4 text-sm text-gray-600 dark:text-zinc-300">
                Your email has been verified.
              </p>
              <Link
                to="/auth/signin?next=onboarding"
                className="mt-6 inline-block text-sm font-medium text-blue-600 dark:text-blue-400 hover:underline"
              >
                Sign in to your account →
              </Link>
            </>
          )}

          {status === 'error' && (
            <>
              <p className="mt-4 text-sm text-red-600 dark:text-red-400">{errorMsg}</p>
              <p className="mt-4 text-sm text-gray-500 dark:text-zinc-400">
                Need a new link?{' '}
                <Link
                  to="/auth/signin"
                  className="text-blue-600 dark:text-blue-400 hover:underline font-medium"
                >
                  Sign in
                </Link>{' '}
                and request another from settings.
              </p>
            </>
          )}
        </div>
      </motion.div>
    </div>
  )
}
