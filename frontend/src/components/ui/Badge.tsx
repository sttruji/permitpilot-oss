import { cn } from '../../lib/utils'
import type { ReviewStatus, Severity } from '../../types'

interface BadgeProps {
  className?: string
  children: React.ReactNode
  /** Hover text. A badge is often the shortest label on screen and the one
   *  most in need of a sentence behind it. */
  title?: string
}

export function Badge({ className, children, title }: BadgeProps) {
  return (
    <span
      title={title}
      className={cn(
        'inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium',
        className,
      )}
    >
      {children}
    </span>
  )
}

/**
 * "Beta", on the permit builder, everywhere the builder is named.
 *
 * One component rather than a repeated span so the wording and the colour
 * cannot drift between the navbar, the start screen and the project header —
 * a badge that says Beta in one place and BETA in another reads as two
 * different claims about the same feature.
 *
 * `title` carries what Beta actually means here, which is not "unfinished":
 * the builder is open in a limited set of cities, and its output is a
 * pre-check rather than a filing.
 *
 * It deliberately does NOT name the cities. This badge renders in the navbar,
 * the start screen and the project header, none of which hold the city list —
 * so naming them here is a claim the component cannot check, and it was
 * already wrong: the tooltip said "Austin and New York City" while the
 * dropdown one line below it offered three. The start screen derives that
 * sentence from the options array; a leaf component should not repeat it from
 * memory.
 */
export function BetaBadge({ className }: { className?: string }) {
  return (
    <Badge
      className={cn(
        'shrink-0 px-1.5 py-0 text-[10px] font-semibold uppercase tracking-wide',
        'bg-blue-50 text-blue-700 ring-1 ring-inset ring-blue-200',
        'dark:bg-blue-950/60 dark:text-blue-300 dark:ring-blue-900',
        className,
      )}
      title="In beta — open in selected cities while we widen coverage. Its output is a pre-check, not a filing."
    >
      Beta
    </Badge>
  )
}

export function StatusBadge({ status }: { status: ReviewStatus }) {
  const config: Record<ReviewStatus, { label: string; className: string; pulse?: boolean }> = {
    pending_payment: {
      label: 'Pending Payment',
      className: 'bg-gray-100 text-gray-600 dark:bg-zinc-800 dark:text-zinc-300',
    },
    queued: {
      label: 'Queued',
      className: 'bg-blue-50 text-blue-700 dark:bg-blue-950/60 dark:text-blue-300',
      pulse: true,
    },
    processing: {
      label: 'Processing',
      className: 'bg-blue-50 text-blue-700 dark:bg-blue-950/60 dark:text-blue-300',
      pulse: true,
    },
    completed: {
      label: 'Completed',
      className: 'bg-green-50 text-green-700 dark:bg-green-950/60 dark:text-green-300',
    },
    failed: {
      label: 'Failed',
      className: 'bg-red-50 text-red-700 dark:bg-red-950/60 dark:text-red-300',
    },
  }

  const { label, className, pulse } = config[status]

  return (
    <Badge className={className}>
      {pulse && (
        <span className="relative flex h-1.5 w-1.5">
          <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-current opacity-75" />
          <span className="relative inline-flex rounded-full h-1.5 w-1.5 bg-current" />
        </span>
      )}
      {label}
    </Badge>
  )
}

export function SeverityBadge({ severity }: { severity: Severity }) {
  const config: Record<Severity, { label: string; className: string }> = {
    critical: {
      label: 'Critical',
      className: 'bg-red-50 text-red-700 dark:bg-red-950/60 dark:text-red-300',
    },
    high: {
      label: 'High',
      className: 'bg-orange-50 text-orange-700 dark:bg-orange-950/60 dark:text-orange-300',
    },
    medium: {
      label: 'Medium',
      className: 'bg-amber-50 text-amber-700 dark:bg-amber-950/60 dark:text-amber-300',
    },
    low: {
      label: 'Low',
      className: 'bg-blue-50 text-blue-700 dark:bg-blue-950/60 dark:text-blue-300',
    },
  }

  const { label, className } = config[severity]
  return <Badge className={className}>{label}</Badge>
}

export function FindingStatusBadge({ status }: { status: string }) {
  const config: Record<string, { label: string; className: string }> = {
    missing: {
      label: 'Missing',
      className: 'bg-red-50 text-red-700 dark:bg-red-950/60 dark:text-red-300',
    },
    present: {
      label: 'Present',
      className: 'bg-green-50 text-green-700 dark:bg-green-950/60 dark:text-green-300',
    },
    ambiguous: {
      label: 'Ambiguous',
      className: 'bg-amber-50 text-amber-700 dark:bg-amber-950/60 dark:text-amber-300',
    },
    inconsistent: {
      label: 'Inconsistent',
      className: 'bg-orange-50 text-orange-700 dark:bg-orange-950/60 dark:text-orange-300',
    },
  }

  const cfg = config[status] ?? { label: status, className: 'bg-gray-100 text-gray-600 dark:bg-zinc-800 dark:text-zinc-300' }
  return <Badge className={cfg.className}>{cfg.label}</Badge>
}
