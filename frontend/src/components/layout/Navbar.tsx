import { Link, useNavigate } from 'react-router-dom'
import {
  Sun,
  Moon,
  Monitor,
  Settings,
  Plus,
  ChevronDown,
  ScanLine,
  Wand2,
} from 'lucide-react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useAuthStore } from '../../store/auth'
import { authApi } from '../../api/auth'
import { builderApi } from '../../api/builder'
import { useTheme, type Theme } from '../../hooks/useTheme'
import Button from '../ui/Button'
import { BetaBadge } from '../ui/Badge'
import { useState, useRef, useEffect } from 'react'
import { cn } from '../../lib/utils'

function ThemeButton({ theme, setTheme }: { theme: Theme; setTheme: (t: Theme) => void }) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)

  useEffect(() => {
    function handleClick(e: MouseEvent) {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', handleClick)
    return () => document.removeEventListener('mousedown', handleClick)
  }, [])

  const icon =
    theme === 'dark' ? <Moon size={15} /> : theme === 'light' ? <Sun size={15} /> : <Monitor size={15} />

  return (
    <div ref={ref} className="relative">
      <button
        onClick={() => setOpen((o) => !o)}
        className="flex items-center justify-center w-8 h-8 rounded-lg text-gray-500 dark:text-zinc-400 hover:bg-gray-100 dark:hover:bg-zinc-800 transition-colors duration-100"
        aria-label="Toggle theme"
      >
        {icon}
      </button>
      {open && (
        <div className="absolute right-0 top-full mt-1 w-36 bg-white dark:bg-zinc-900 border border-gray-200 dark:border-zinc-700 rounded-lg shadow-lg overflow-hidden z-50">
          {(['light', 'dark', 'system'] as Theme[]).map((t) => (
            <button
              key={t}
              onClick={() => { setTheme(t); setOpen(false) }}
              className={cn(
                'w-full flex items-center gap-2.5 px-3 py-2 text-sm text-left transition-colors duration-75',
                theme === t
                  ? 'bg-gray-50 dark:bg-zinc-800 text-gray-900 dark:text-gray-50 font-medium'
                  : 'text-gray-700 dark:text-zinc-300 hover:bg-gray-50 dark:hover:bg-zinc-800',
              )}
            >
              {t === 'light' && <Sun size={14} />}
              {t === 'dark' && <Moon size={14} />}
              {t === 'system' && <Monitor size={14} />}
              {t.charAt(0).toUpperCase() + t.slice(1)}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

/**
 * The global "start something" control.
 *
 * It was a single "New Review" button — the only site-wide call to action, and
 * review-only, which said the product is a scanner and the builder is a side
 * door. Now it offers both. The builder half is feature-gated on
 * `/builder/options`, the same probe the dashboard uses and under the same
 * query key, so a backend without ENABLE_PERMIT_BUILDER pays for one request
 * and shows one item.
 *
 * With one item it stays a plain button rather than collapsing to a menu with
 * a single entry, so nothing about the scanner-only deployment gets worse.
 */
function NewMenu() {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  const user = useAuthStore((s) => s.user)

  const { data: builderOptions } = useQuery({
    queryKey: ['builder-options'],
    queryFn: () => builderApi.options(),
    retry: false,
    staleTime: 5 * 60 * 1000,
  })
  const builderAvailable = Boolean(builderOptions && builderOptions.length > 0)

  useEffect(() => {
    function handleClick(e: MouseEvent) {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', handleClick)
    return () => document.removeEventListener('mousedown', handleClick)
  }, [])

  if (!builderAvailable) {
    return (
      <Link to="/review/new">
        <Button size="sm" variant="primary" className="hidden sm:inline-flex gap-1.5">
          <Plus size={14} />
          New review
        </Button>
        <Button size="sm" variant="primary" className="sm:hidden w-8 h-8 p-0">
          <Plus size={14} />
        </Button>
      </Link>
    )
  }

  const newProjectTarget = user?.default_jurisdiction
    ? `/builder?jurisdiction=${encodeURIComponent(user.default_jurisdiction)}`
    : '/builder'

  return (
    <div ref={ref} className="relative">
      <Button
        size="sm"
        variant="primary"
        onClick={() => setOpen((o) => !o)}
        className="gap-1.5"
        aria-haspopup="menu"
        aria-expanded={open}
      >
        <Plus size={14} />
        <span className="hidden sm:inline">New</span>
        <ChevronDown size={13} className="hidden sm:inline -mr-0.5 opacity-80" />
      </Button>
      {open && (
        <div className="absolute right-0 top-full mt-1 w-56 bg-white dark:bg-zinc-900 border border-gray-200 dark:border-zinc-700 rounded-lg shadow-lg overflow-hidden z-50">
          <Link
            to={newProjectTarget}
            onClick={() => setOpen(false)}
            className="flex items-start gap-2.5 px-3 py-2.5 hover:bg-gray-50 dark:hover:bg-zinc-800 transition-colors duration-75"
          >
            <Wand2 size={14} className="mt-0.5 shrink-0 text-blue-600 dark:text-blue-400" />
            <span>
              <span className="flex items-center gap-1.5 text-sm text-gray-900 dark:text-gray-50">
                Permit project
                <BetaBadge />
              </span>
              <span className="block text-[11px] text-gray-500 dark:text-zinc-400">
                Build a packet from scratch
              </span>
            </span>
          </Link>
          <Link
            to="/review/new"
            onClick={() => setOpen(false)}
            className="flex items-start gap-2.5 px-3 py-2.5 border-t border-gray-100 dark:border-zinc-800 hover:bg-gray-50 dark:hover:bg-zinc-800 transition-colors duration-75"
          >
            <ScanLine size={14} className="mt-0.5 shrink-0 text-blue-600 dark:text-blue-400" />
            <span>
              <span className="block text-sm text-gray-900 dark:text-gray-50">Review</span>
              <span className="block text-[11px] text-gray-500 dark:text-zinc-400">
                Check a packet you already have
              </span>
            </span>
          </Link>
        </div>
      )}
    </div>
  )
}

function UserAvatar() {
  const user = useAuthStore((s) => s.user)
  const signOut = useAuthStore((s) => s.signOut)
  const refreshToken = useAuthStore((s) => s.refreshToken)
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)

  useEffect(() => {
    function handleClick(e: MouseEvent) {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', handleClick)
    return () => document.removeEventListener('mousedown', handleClick)
  }, [])

  const initials = user?.name
    ? user.name.split(' ').map((p) => p[0]).join('').slice(0, 2).toUpperCase()
    : user?.email?.[0].toUpperCase() ?? '?'

  async function handleSignOut() {
    try {
      if (refreshToken) await authApi.signOut(refreshToken)
    } catch {
      // ignore
    }
    signOut()
    queryClient.clear()
    // Deliberate sign-out returns to the marketing landing page. Only an
    // expired/rejected session (handled in api/client.ts) drops you on signin.
    navigate('/', { replace: true })
  }

  return (
    <div ref={ref} className="relative">
      <button
        onClick={() => setOpen((o) => !o)}
        className="w-8 h-8 rounded-full bg-blue-600 text-white text-xs font-semibold flex items-center justify-center hover:bg-blue-700 transition-colors duration-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500 focus-visible:ring-offset-2"
        aria-label="User menu"
      >
        {initials}
      </button>
      {open && (
        <div className="absolute right-0 top-full mt-1 w-48 bg-white dark:bg-zinc-900 border border-gray-200 dark:border-zinc-700 rounded-lg shadow-lg overflow-hidden z-50">
          {user && (
            <div className="px-3 py-2.5 border-b border-gray-100 dark:border-zinc-800">
              <p className="text-sm font-medium text-gray-900 dark:text-gray-50 truncate">{user.name || 'User'}</p>
              <p className="text-xs text-gray-500 dark:text-zinc-400 truncate">{user.email}</p>
            </div>
          )}
          <Link
            to="/settings"
            onClick={() => setOpen(false)}
            className="flex items-center gap-2 px-3 py-2 text-sm text-gray-700 dark:text-zinc-300 hover:bg-gray-50 dark:hover:bg-zinc-800 transition-colors duration-75"
          >
            <Settings size={14} />
            Settings
          </Link>
          <button
            onClick={handleSignOut}
            className="w-full flex items-center gap-2 px-3 py-2 text-sm text-red-600 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-950/30 transition-colors duration-75"
          >
            Sign out
          </button>
        </div>
      )}
    </div>
  )
}

export default function Navbar() {
  const { theme, setTheme } = useTheme()

  return (
    <header className="sticky top-0 z-40 bg-white/80 dark:bg-zinc-950/80 backdrop-blur-md border-b border-gray-200 dark:border-zinc-800">
      <div className="max-w-5xl mx-auto px-4 sm:px-6 h-14 flex items-center justify-between gap-4">
        <Link
          to="/dashboard"
          className="font-semibold tracking-tight text-gray-900 dark:text-gray-50 hover:text-blue-600 dark:hover:text-blue-400 transition-colors duration-100"
        >
          PermitPilot
        </Link>

        <div className="flex items-center gap-2">
          <Link
            to="/pricing"
            className="hidden sm:inline-flex items-center h-8 px-3 text-xs font-medium text-gray-600 dark:text-zinc-400 hover:text-gray-900 dark:hover:text-gray-50 transition-colors duration-100"
          >
            Pricing
          </Link>
          <NewMenu />
          <ThemeButton theme={theme} setTheme={setTheme} />
          <UserAvatar />
        </div>
      </div>
    </header>
  )
}
