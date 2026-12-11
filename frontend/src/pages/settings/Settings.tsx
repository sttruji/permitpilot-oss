import { useState, useEffect, type FormEvent } from 'react'
import { useNavigate, useSearchParams, Link } from 'react-router-dom'
import { Sun, Moon, Monitor } from 'lucide-react'
import { useQueryClient, useQuery } from '@tanstack/react-query'
import { authApi } from '../../api/auth'
import { jurisdictionsApi } from '../../api/jurisdictions'
import { subscriptionsApi } from '../../api/subscriptions'
import type { Jurisdiction } from '../../types'
import { useAuthStore } from '../../store/auth'
import { useTheme, type Theme } from '../../hooks/useTheme'
import PageWrapper from '../../components/layout/PageWrapper'
import Button from '../../components/ui/Button'
import Input from '../../components/ui/Input'
import { cn } from '../../lib/utils'
import { apiErrorMessage } from '../../lib/apiError'

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="space-y-4">
      <h2 className="text-sm font-semibold text-gray-900 dark:text-gray-50 uppercase tracking-wide">
        {title}
      </h2>
      <div>{children}</div>
    </div>
  )
}

function Divider() {
  return <div className="border-t border-gray-100 dark:border-zinc-800 my-8" />
}

export default function Settings() {
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()
  const queryClient = useQueryClient()
  const user = useAuthStore((s) => s.user)
  const setUser = useAuthStore((s) => s.setUser)
  const signOut = useAuthStore((s) => s.signOut)
  const refreshToken = useAuthStore((s) => s.refreshToken)
  const { theme, setTheme } = useTheme()

  const [subSuccess, setSubSuccess] = useState(searchParams.get('subscription') === 'success')
  const [portalLoading, setPortalLoading] = useState(false)

  const { data: subscription } = useQuery({
    queryKey: ['subscription-status'],
    queryFn: subscriptionsApi.getStatus,
  })

  useEffect(() => {
    if (subSuccess) {
      const timer = setTimeout(() => {
        setSubSuccess(false)
        const next = new URLSearchParams(searchParams)
        next.delete('subscription')
        setSearchParams(next, { replace: true })
      }, 5000)
      return () => clearTimeout(timer)
    }
  }, [subSuccess, searchParams, setSearchParams])

  async function handleOpenPortal() {
    setPortalLoading(true)
    try {
      const { url } = await subscriptionsApi.openPortal()
      window.location.href = url
    } catch {
      setPortalLoading(false)
    }
  }

  useEffect(() => {
    if (!user) {
      authApi.getMe().then(setUser).catch(() => {})
    }
  }, [user, setUser])

  // Profile
  const [name, setName] = useState(user?.name ?? '')
  const [defaultJurisdiction, setDefaultJurisdiction] = useState(
    user?.default_jurisdiction ?? '',
  )
  const [jurisdictions, setJurisdictions] = useState<Jurisdiction[]>([])
  const [profileLoading, setProfileLoading] = useState(false)
  const [profileSuccess, setProfileSuccess] = useState(false)
  const [profileError, setProfileError] = useState('')

  useEffect(() => {
    jurisdictionsApi.list().then(setJurisdictions).catch(() => setJurisdictions([]))
  }, [])

  // Keep the select in sync once the user object arrives from /auth/me.
  useEffect(() => {
    setDefaultJurisdiction(user?.default_jurisdiction ?? '')
  }, [user?.default_jurisdiction])

  // Password
  const [currentPassword, setCurrentPassword] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [passwordLoading, setPasswordLoading] = useState(false)
  const [passwordSuccess, setPasswordSuccess] = useState(false)
  const [passwordErrors, setPasswordErrors] = useState<{
    current?: string; new?: string; confirm?: string; form?: string
  }>({})

  // Delete
  const [showDeleteConfirm, setShowDeleteConfirm] = useState(false)
  const [deleteLoading, setDeleteLoading] = useState(false)
  const [deleteError, setDeleteError] = useState('')

  async function handleSaveProfile(e: FormEvent) {
    e.preventDefault()
    if (!name.trim()) {
      setProfileError('Name is required.')
      return
    }
    setProfileError('')
    setProfileSuccess(false)
    setProfileLoading(true)
    try {
      const updated = await authApi.updateProfile({
        name: name.trim(),
        // '' clears the saved preference, which is a meaningful choice — it
        // forces an explicit pick on the next review rather than defaulting.
        defaultJurisdiction,
      })
      setUser(updated)
      setProfileSuccess(true)
      setTimeout(() => setProfileSuccess(false), 3000)
    } catch {
      setProfileError('Failed to update profile.')
    } finally {
      setProfileLoading(false)
    }
  }

  async function handleChangePassword(e: FormEvent) {
    e.preventDefault()
    const errors: typeof passwordErrors = {}
    if (!currentPassword) errors.current = 'Required.'
    if (!newPassword) errors.new = 'Required.'
    else if (newPassword.length < 8) errors.new = 'Must be at least 8 characters.'
    if (!confirmPassword) errors.confirm = 'Required.'
    else if (newPassword !== confirmPassword) errors.confirm = 'Passwords do not match.'
    setPasswordErrors(errors)
    if (Object.keys(errors).length > 0) return

    setPasswordSuccess(false)
    setPasswordLoading(true)
    try {
      await authApi.changePassword(currentPassword, newPassword)
      setPasswordSuccess(true)
      setCurrentPassword('')
      setNewPassword('')
      setConfirmPassword('')
      setTimeout(() => setPasswordSuccess(false), 3000)
    } catch (err: unknown) {
      const msg =
        apiErrorMessage(err, 'Failed to change password.')
      setPasswordErrors({ form: msg })
    } finally {
      setPasswordLoading(false)
    }
  }

  async function handleDeleteAccount() {
    setDeleteError('')
    setDeleteLoading(true)
    try {
      await authApi.deleteAccount()
      signOut()
      navigate('/auth/signin', { replace: true })
    } catch {
      setDeleteError('Failed to delete account. Please try again.')
      setDeleteLoading(false)
    }
  }

  async function handleSignOut() {
    try {
      if (refreshToken) await authApi.signOut(refreshToken)
    } catch {
      // ignore
    }
    signOut()
    queryClient.clear()
    navigate('/', { replace: true })
  }

  const themeOptions: { value: Theme; label: string; icon: React.ReactNode }[] = [
    { value: 'light', label: 'Light', icon: <Sun size={15} /> },
    { value: 'dark', label: 'Dark', icon: <Moon size={15} /> },
    { value: 'system', label: 'System', icon: <Monitor size={15} /> },
  ]

  return (
    <PageWrapper>
      <div className="max-w-lg mx-auto px-4 sm:px-6 py-8">
        <h1 className="text-xl font-semibold text-gray-900 dark:text-gray-50 mb-8">Settings</h1>

        {/* Signed-in profile card */}
        {user && (
          <div className="flex items-center gap-3 mb-8 px-4 py-3 rounded-xl bg-gray-50 dark:bg-zinc-800/60 border border-gray-100 dark:border-zinc-800">
            <div className="w-9 h-9 rounded-full bg-blue-600 flex items-center justify-center text-white text-sm font-semibold shrink-0">
              {(user.name ?? user.email).charAt(0).toUpperCase()}
            </div>
            <div className="min-w-0">
              {user.name && (
                <p className="text-sm font-medium text-gray-900 dark:text-gray-50 truncate">{user.name}</p>
              )}
              <p className="text-xs text-gray-500 dark:text-zinc-400 truncate">{user.email}</p>
            </div>
            {user.google_linked && (
              <span className="ml-auto shrink-0 text-xs font-medium px-2 py-0.5 rounded-full bg-blue-50 dark:bg-blue-950/40 text-blue-600 dark:text-blue-400">
                Google
              </span>
            )}
          </div>
        )}

        <Section title="Account">
          <form onSubmit={handleSaveProfile} className="space-y-4">
            <Input
              label="Name"
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              error={profileError}
              autoComplete="name"
            />
            <Input
              label="Email"
              type="email"
              value={user?.email ?? ''}
              readOnly
              className="bg-gray-50 dark:bg-zinc-800 cursor-not-allowed"
              hint="Email cannot be changed."
            />
            <div>
              <label
                htmlFor="default-jurisdiction"
                className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1.5"
              >
                Default jurisdiction
              </label>
              <select
                id="default-jurisdiction"
                value={defaultJurisdiction}
                onChange={(e) => setDefaultJurisdiction(e.target.value)}
                className="h-9 w-full rounded-lg border border-gray-200 dark:border-zinc-700 bg-white dark:bg-zinc-900 px-3 text-sm text-gray-900 dark:text-gray-50 focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent hover:border-gray-300 dark:hover:border-zinc-600"
              >
                <option value="">No default — ask me each time</option>
                {jurisdictions.map((j) => (
                  <option key={j.slug} value={j.slug}>{j.display_name}</option>
                ))}
              </select>
              <p className="text-xs text-gray-400 dark:text-zinc-500 mt-1">
                Pre-selected when you start a new scan. You can still change it per
                review — this only saves you the click.
              </p>
            </div>
            <div className="flex items-center gap-3">
              <Button type="submit" variant="primary" size="sm" loading={profileLoading}>
                Save changes
              </Button>
              {profileSuccess && (
                <p className="text-sm text-green-600 dark:text-green-400">Saved.</p>
              )}
            </div>
          </form>
        </Section>

        <Divider />

        {subSuccess && (
          <div className="mb-6 px-4 py-3 rounded-xl bg-green-50 dark:bg-green-950/30 border border-green-200 dark:border-green-900">
            <p className="text-sm text-green-700 dark:text-green-400 font-medium">Subscription activated!</p>
          </div>
        )}

        <Section title="Subscription">
          {!subscription || subscription.tier === null ? (
            <div>
              <p className="text-sm text-gray-500 dark:text-zinc-400 mb-4">No active subscription.</p>
              <Link to="/pricing">
                <Button variant="secondary" size="sm">View plans</Button>
              </Link>
            </div>
          ) : (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center gap-3">
                <p className="text-sm font-medium text-gray-900 dark:text-gray-50">{subscription.tier}</p>
                <span
                  className={cn(
                    'text-xs font-medium px-2 py-0.5 rounded-full',
                    subscription.status === 'active'
                      ? 'bg-green-100 dark:bg-green-950/40 text-green-700 dark:text-green-400'
                      : 'bg-yellow-100 dark:bg-yellow-950/40 text-yellow-700 dark:text-yellow-400',
                  )}
                >
                  {subscription.status === 'active' ? 'Active' : 'Past Due'}
                </span>
              </div>
              <p className="text-sm text-gray-500 dark:text-zinc-400">
                {subscription.scans_remaining} scans remaining this period
              </p>
              {subscription.period_end && (
                <p className="text-xs text-gray-400 dark:text-zinc-500">
                  Renews {new Date(subscription.period_end).toLocaleDateString('en-US', { month: 'long', day: 'numeric', year: 'numeric' })}
                </p>
              )}
              <Button variant="secondary" size="sm" loading={portalLoading} onClick={handleOpenPortal}>
                Manage subscription
              </Button>
            </div>
          )}
        </Section>

        <Divider />

        <Section title="Security">
          <form onSubmit={handleChangePassword} className="space-y-4">
            <Input
              label="Current Password"
              type="password"
              value={currentPassword}
              onChange={(e) => setCurrentPassword(e.target.value)}
              error={passwordErrors.current}
              autoComplete="current-password"
            />
            <Input
              label="New Password"
              type="password"
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              error={passwordErrors.new}
              autoComplete="new-password"
            />
            <Input
              label="Confirm New Password"
              type="password"
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              error={passwordErrors.confirm}
              autoComplete="new-password"
            />
            {passwordErrors.form && (
              <p className="text-sm text-red-600 dark:text-red-400">{passwordErrors.form}</p>
            )}
            <div className="flex items-center gap-3">
              <Button type="submit" variant="secondary" size="sm" loading={passwordLoading}>
                Change password
              </Button>
              {passwordSuccess && (
                <p className="text-sm text-green-600 dark:text-green-400">Password updated.</p>
              )}
            </div>
          </form>
        </Section>

        <Divider />

        <Section title="Appearance">
          <div className="flex gap-2">
            {themeOptions.map((opt) => (
              <button
                key={opt.value}
                onClick={() => setTheme(opt.value)}
                className={cn(
                  'flex-1 flex flex-col items-center gap-2 py-3 px-2 rounded-xl border text-sm font-medium transition-all duration-100',
                  theme === opt.value
                    ? 'border-blue-500 bg-blue-50 dark:bg-blue-950/40 text-blue-700 dark:text-blue-300'
                    : 'border-gray-200 dark:border-zinc-700 text-gray-600 dark:text-zinc-400 hover:border-gray-300 dark:hover:border-zinc-600 hover:bg-gray-50 dark:hover:bg-zinc-800',
                )}
              >
                {opt.icon}
                <span className="text-xs">{opt.label}</span>
              </button>
            ))}
          </div>
        </Section>

        <Divider />

        <Section title="Session">
          <Button variant="secondary" size="sm" onClick={handleSignOut}>
            Sign out
          </Button>
        </Section>

        <Divider />

        <Section title="Danger Zone">
          {!showDeleteConfirm ? (
            <div>
              <p className="text-sm text-gray-500 dark:text-zinc-400 mb-4">
                Permanently delete your account and all associated data. This action cannot be undone.
              </p>
              <Button
                variant="danger"
                size="sm"
                onClick={() => setShowDeleteConfirm(true)}
              >
                Delete account
              </Button>
            </div>
          ) : (
            <div className="rounded-xl border border-red-200 dark:border-red-900 bg-red-50 dark:bg-red-950/30 p-4 space-y-3">
              <p className="text-sm font-medium text-red-700 dark:text-red-300">
                Are you sure? This cannot be undone.
              </p>
              {deleteError && (
                <p className="text-xs text-red-600 dark:text-red-400">{deleteError}</p>
              )}
              <div className="flex gap-2">
                <Button
                  variant="danger"
                  size="sm"
                  loading={deleteLoading}
                  onClick={handleDeleteAccount}
                >
                  Yes, delete my account
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => { setShowDeleteConfirm(false); setDeleteError('') }}
                >
                  Cancel
                </Button>
              </div>
            </div>
          )}
        </Section>
      </div>
    </PageWrapper>
  )
}
