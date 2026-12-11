import { clsx, type ClassValue } from 'clsx'
import { twMerge } from 'tailwind-merge'

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

export function formatDate(dateString: string): string {
  const date = new Date(dateString)
  return date.toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  })
}

export function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

export type ReadinessBand = 'high' | 'medium' | 'low'

/**
 * Which band a readiness score falls in.
 *
 * The backend owns these bands — see `readiness_label` in
 * `backend/app/agents/risk_scoring.py`. **Pass the label it sent whenever you
 * have one.** A packet missing a single critical document scores in the
 * nineties and still cannot be filed, and only the backend can see that; the
 * numeric thresholds here cannot. Deriving the colour from the number alone
 * paints a green 94 next to a label that says the packet is not ready.
 *
 * The numeric fallback exists for the two places that genuinely only have a
 * score — a rescan history row, a score-breakdown total. It is not a default
 * to reach for.
 *
 * These thresholds were 80/60 here, 80/60 in two backend files and 80/55 in
 * PermitBuilder. Four copies, already drifting. Everything reads this now.
 */
export function readinessBand(score: number, label?: string | null): ReadinessBand {
  const l = label?.toLowerCase() ?? ''
  if (l.startsWith('high')) return 'high'
  if (l.startsWith('medium')) return 'medium'
  if (l.startsWith('low')) return 'low'

  if (score >= 90) return 'high'
  if (score >= 70) return 'medium'
  return 'low'
}

const SCORE_TEXT: Record<ReadinessBand, string> = {
  high: 'text-green-600 dark:text-green-400',
  medium: 'text-amber-600 dark:text-amber-400',
  low: 'text-red-600 dark:text-red-400',
}

const SCORE_BG: Record<ReadinessBand, string> = {
  high: 'bg-green-50 dark:bg-green-950/40 border-green-200 dark:border-green-800',
  medium: 'bg-amber-50 dark:bg-amber-950/40 border-amber-200 dark:border-amber-800',
  low: 'bg-red-50 dark:bg-red-950/40 border-red-200 dark:border-red-800',
}

const SCORE_CHIP: Record<ReadinessBand, string> = {
  high: 'bg-green-100 dark:bg-green-950/50 text-green-700 dark:text-green-400',
  medium: 'bg-amber-100 dark:bg-amber-950/50 text-amber-700 dark:text-amber-400',
  low: 'bg-red-100 dark:bg-red-950/50 text-red-700 dark:text-red-400',
}

export function scoreColor(score: number, label?: string | null): string {
  return SCORE_TEXT[readinessBand(score, label)]
}

export function scoreBgColor(score: number, label?: string | null): string {
  return SCORE_BG[readinessBand(score, label)]
}

export function scoreChipColor(score: number, label?: string | null): string {
  return SCORE_CHIP[readinessBand(score, label)]
}
