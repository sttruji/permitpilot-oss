import { useEffect, useState } from 'react'
import { MailCheck } from 'lucide-react'
import { authApi } from '../../api/auth'
import { useAuthStore } from '../../store/auth'

export default function VerificationBanner() {
  const user = useAuthStore((s) => s.user)
  const [sent, setSent] = useState(false)
  const [loading, setLoading] = useState(false)
  const [cooldown, setCooldown] = useState(false)

  // Re-read the account on mount, because verification almost never happens in
  // this tab. The link goes to an inbox — often on a phone — so the store here
  // still says unverified long after the account is not, and the banner sat on
  // a dashboard that was already listing a completed scan, telling the user to
  // do a thing they had just done. Cheap: one GET on a page that already loads
  // several, and only while the cached answer is "unverified".
  useEffect(() => {
    if (!user || user.is_verified) return
    let cancelled = false
    authApi
      .getMe()
      .then((fresh) => {
        if (!cancelled && fresh?.is_verified) useAuthStore.getState().setUser(fresh)
      })
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [user])

  if (!user || user.is_verified) return null

  async function handleResend() {
    if (cooldown || loading) return
    setLoading(true)
    try {
      await authApi.resendVerification()
      setSent(true)
      setCooldown(true)
      setTimeout(() => setCooldown(false), 60_000)
    } catch {
      // silent — backend enforces cooldown too
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="bg-amber-50 dark:bg-amber-950/30 border-b border-amber-200 dark:border-amber-800/50 px-4 py-3">
      <div className="max-w-5xl mx-auto flex items-center gap-3">
        <MailCheck size={16} className="text-amber-600 dark:text-amber-400 shrink-0" />
        <p className="text-sm text-amber-800 dark:text-amber-300 flex-1">
          {sent
            ? 'Verification email sent — check your inbox.'
            : 'Verify your email to run scans. Check your inbox or'}
          {!sent && (
            <>
              {' '}
              <button
                onClick={handleResend}
                disabled={loading || cooldown}
                className="font-medium underline underline-offset-2 disabled:opacity-50 hover:no-underline transition-all"
              >
                {loading ? 'Sending…' : 'resend the link'}
              </button>
              .
            </>
          )}
        </p>
      </div>
    </div>
  )
}
