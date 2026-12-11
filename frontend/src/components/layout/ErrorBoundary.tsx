import { Component, type ErrorInfo, type ReactNode } from 'react'
import { AlertTriangle } from 'lucide-react'

/**
 * Catch a render error so it costs one screen, not the whole app.
 *
 * There was no boundary anywhere. React's behaviour without one is to unmount
 * the entire tree, so any render-time throw left the user on a blank page —
 * no message, no navigation, no way back except reloading and hoping.
 *
 * That was not theoretical. On 2026-09-06, signing up with an email on a
 * reserved TLD returned a 422 whose `detail` is an array of objects; the
 * handler put it straight into a field typed `string`, `<p>{error}</p>` threw
 * "Objects are not valid as a React child", and the signup form went black.
 * `lib/apiError.ts` fixed that specific throw. This fixes the consequence of
 * the next one.
 *
 * A class component on purpose: `componentDidCatch` has no hook equivalent.
 *
 * Deliberately NOT a reset button that clears the error and re-renders. The
 * state that caused the throw is usually still there, so the "retry" throws
 * again and the page flickers between broken and broken. Reload and go home
 * are the two things that actually work.
 */
interface Props {
  children: ReactNode
  /** Shown above the message, to say which part of the app failed. */
  label?: string
}

interface State {
  error: Error | null
}

export default class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null }

  static getDerivedStateFromError(error: Error): State {
    return { error }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    // Keep the component stack — the useful half. Without it a production
    // report is "Objects are not valid as a React child" with no location.
    console.error('[ErrorBoundary]', this.props.label ?? 'app', error, info.componentStack)
  }

  render() {
    if (!this.state.error) return this.props.children

    return (
      <div className="min-h-screen bg-gray-50 dark:bg-zinc-950 flex items-center justify-center px-4">
        <div className="w-full max-w-md rounded-2xl border border-gray-200 bg-white p-8 text-center shadow-sm dark:border-zinc-800 dark:bg-zinc-900">
          <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-xl bg-amber-100 text-amber-700 dark:bg-amber-950/40 dark:text-amber-300">
            <AlertTriangle size={22} />
          </div>
          <h1 className="mt-5 text-lg font-semibold text-gray-900 dark:text-gray-50">
            Something broke on this screen
          </h1>
          <p className="mt-3 text-sm leading-relaxed text-gray-500 dark:text-zinc-400">
            Not your fault, and nothing you were working on was lost — anything
            already submitted is safe on your account.
          </p>
          <div className="mt-6 flex flex-col gap-3">
            <button
              onClick={() => window.location.reload()}
              className="w-full rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 transition-colors"
            >
              Reload the page
            </button>
            <a
              href="/dashboard"
              className="text-sm font-medium text-gray-500 hover:text-gray-800 dark:text-zinc-400 dark:hover:text-zinc-100"
            >
              Go to dashboard
            </a>
          </div>
          <p className="mt-6 text-xs text-gray-400 dark:text-zinc-500">
            If it keeps happening, email support@permitpilot.example and mention
            what you were doing.
          </p>
        </div>
      </div>
    )
  }
}
