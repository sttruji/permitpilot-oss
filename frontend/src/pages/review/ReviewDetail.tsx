import { useState, useEffect, useRef } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { motion, AnimatePresence } from 'framer-motion'
import { ArrowLeft, AlertTriangle, CheckCircle, XCircle, FileText, CreditCard, Download, UploadCloud, X, ChevronDown, ChevronUp, MessageSquare } from 'lucide-react'
import { reviewsApi } from '../../api/reviews'
import { paymentsApi } from '../../api/payments'
import { outcomesApi } from '../../api/outcomes'
import { jurisdictionsApi, formatPrice } from '../../api/jurisdictions'
import PageWrapper from '../../components/layout/PageWrapper'
import ScoreDisplay from '../../components/ui/ScoreDisplay'
import FindingRow from '../../components/ui/FindingRow'
import { StatusBadge } from '../../components/ui/Badge'
import Spinner from '../../components/ui/Spinner'
import Button from '../../components/ui/Button'
import Modal from '../../components/ui/Modal'
import { formatDate, scoreBgColor, scoreChipColor, scoreColor } from '../../lib/utils'
import type { CityResult, OutcomeRequest, Report, ReviewStatus, ScanHistoryEntry, ScanHistoryEntryWithReport } from '../../types'

const TABS = ['Overview', 'Findings', 'Documents', 'Packet Details'] as const
const DEEP_TABS = ['Overview', 'Findings', 'Documents', 'Policy', 'Packet Details'] as const
type Tab = 'Overview' | 'Findings' | 'Documents' | 'Policy' | 'Packet Details'

const PROCESSING_STEPS = ['Ingesting', 'Classifying', 'Validating', 'Generating Report']

function PaymentView({ reviewId, cancelled }: { reviewId: string; cancelled: boolean }) {
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  async function handlePay() {
    setLoading(true)
    setError('')
    try {
      const { checkout_url } = await paymentsApi.createCheckoutSession(reviewId)
      window.location.href = checkout_url
    } catch {
      setError('Could not start checkout. Please try again.')
      setLoading(false)
    }
  }

  return (
    <div className="flex flex-col items-center justify-center py-20 text-center">
      <div className="w-14 h-14 rounded-full bg-blue-50 dark:bg-blue-950/40 flex items-center justify-center mb-4">
        <CreditCard size={24} className="text-blue-600 dark:text-blue-400" />
      </div>
      <h2 className="text-base font-medium text-gray-900 dark:text-gray-50 mb-1">
        {cancelled ? 'Payment cancelled' : 'Payment required'}
      </h2>
      <p className="text-sm text-gray-500 dark:text-zinc-400 mb-6 max-w-xs">
        {cancelled
          ? 'Your review is saved. Complete payment when you\'re ready to run the analysis.'
          : 'Complete payment to start your permit packet review.'}
      </p>
      <Button onClick={handlePay} loading={loading} size="md">
        Complete Payment
      </Button>
      {error && <p className="mt-3 text-sm text-red-600 dark:text-red-400">{error}</p>}
    </div>
  )
}

function ProcessingView({ status }: { status: ReviewStatus }) {
  const stepIndex =
    status === 'queued' ? 0 : status === 'processing' ? 2 : 3

  return (
    <div className="flex flex-col items-center justify-center py-20 text-center">
      <div className="relative mb-6">
        <div className="w-14 h-14 rounded-full border-2 border-blue-100 dark:border-blue-900 flex items-center justify-center">
          <Spinner size={24} className="text-blue-600 dark:text-blue-400" />
        </div>
      </div>
      <h2 className="text-base font-medium text-gray-900 dark:text-gray-50 mb-1">
        Analyzing your permit packet...
      </h2>
      <p className="text-sm text-gray-500 dark:text-zinc-400 mb-8">
        This usually takes 1–3 minutes.
      </p>

      <div className="flex items-center gap-0 sm:gap-2">
        {PROCESSING_STEPS.map((step, i) => (
          <div key={step} className="flex items-center">
            <div className="flex flex-col items-center gap-1.5">
              <div
                className={[
                  'w-7 h-7 rounded-full flex items-center justify-center text-xs font-semibold transition-all duration-300',
                  i <= stepIndex
                    ? 'bg-blue-600 text-white'
                    : 'bg-gray-100 dark:bg-zinc-800 text-gray-400 dark:text-zinc-500',
                ].join(' ')}
              >
                {i < stepIndex ? (
                  <CheckCircle size={14} />
                ) : i === stepIndex ? (
                  <span className="animate-pulse">·</span>
                ) : (
                  i + 1
                )}
              </div>
              <span
                className={[
                  'text-xs hidden sm:block',
                  i <= stepIndex
                    ? 'text-gray-700 dark:text-zinc-300 font-medium'
                    : 'text-gray-400 dark:text-zinc-500',
                ].join(' ')}
              >
                {step}
              </span>
            </div>
            {i < PROCESSING_STEPS.length - 1 && (
              <div
                className={[
                  'h-0.5 w-8 sm:w-12 mx-1 sm:mx-2 mb-5 transition-all duration-300',
                  i < stepIndex
                    ? 'bg-blue-600'
                    : 'bg-gray-200 dark:bg-zinc-800',
                ].join(' ')}
              />
            )}
          </div>
        ))}
      </div>
    </div>
  )
}

function HistoricalReportModal({
  reviewId,
  entry,
  onClose,
}: {
  reviewId: string
  entry: ScanHistoryEntry
  onClose: () => void
}) {
  const { data, isLoading } = useQuery({
    queryKey: ['historical-report', reviewId, entry.scan_number],
    queryFn: () => reviewsApi.getHistoricalReport(reviewId, entry.scan_number),
    staleTime: Infinity,
  })

  const report = (data as ScanHistoryEntryWithReport | undefined)?.report

  return (
    <Modal
      onClose={onClose}
      labelledBy="historical-report-title"
      overlayClassName="items-start p-4 sm:p-8 overflow-y-auto bg-black/60"
      className="max-w-3xl my-auto shadow-2xl dark:bg-zinc-900"
    >
      <>
        <div className="flex items-center justify-between px-6 pt-5 pb-4 border-b border-gray-100 dark:border-zinc-800">
          <div>
            <h2
              id="historical-report-title"
              className="text-base font-semibold text-gray-900 dark:text-gray-50"
            >
              Scan #{entry.scan_number} Report
            </h2>
            <p className="text-xs text-gray-500 dark:text-zinc-400 mt-0.5">
              {formatDate(entry.completed_at)}
            </p>
          </div>
          <button
            onClick={onClose}
            className="w-8 h-8 flex items-center justify-center rounded-md hover:bg-gray-100 dark:hover:bg-zinc-800 transition-colors"
          >
            <X size={16} className="text-gray-500 dark:text-zinc-400" />
          </button>
        </div>
        <div className="px-6 py-5">
          {isLoading && (
            <div className="flex items-center justify-center py-16">
              <Spinner size={24} className="text-blue-600" />
            </div>
          )}
          {!isLoading && !report && (
            <p className="text-sm text-gray-500 dark:text-zinc-400 text-center py-10">
              Report data not available for this scan.
            </p>
          )}
          {!isLoading && report && <ReportViewer report={report} isDeep={!!report.policy_citations?.length} />}
        </div>
      </>
    </Modal>
  )
}

function ScanHistoryPanel({ reviewId }: { reviewId: string }) {
  const [expanded, setExpanded] = useState(true)
  const [activeEntry, setActiveEntry] = useState<ScanHistoryEntry | null>(null)

  const { data: history } = useQuery({
    queryKey: ['scan-history', reviewId],
    queryFn: () => reviewsApi.getHistory(reviewId),
    staleTime: 30_000,
  })

  if (!history || history.length === 0) return null

  return (
    <>
      {activeEntry && (
        <HistoricalReportModal
          reviewId={reviewId}
          entry={activeEntry}
          onClose={() => setActiveEntry(null)}
        />
      )}

      <div className="mt-8 pt-6 border-t border-gray-100 dark:border-zinc-800">
        <button
          onClick={() => setExpanded((v) => !v)}
          className="flex items-center gap-2 w-full text-left group"
        >
          <span className="text-sm font-semibold text-gray-900 dark:text-gray-50">
            Scan History
          </span>
          <span className="text-xs text-gray-400 dark:text-zinc-500 bg-gray-100 dark:bg-zinc-800 rounded-full px-1.5 py-0.5 tabular-nums">
            {history.length}
          </span>
          <span className="ml-auto text-gray-400 dark:text-zinc-500 group-hover:text-gray-600 dark:group-hover:text-zinc-300 transition-colors">
            {expanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
          </span>
        </button>

        {expanded && (
          <div className="mt-3 space-y-2">
            {[...history].reverse().map((entry) => (
              <div
                key={entry.scan_number}
                className="flex items-center gap-3 rounded-lg border border-gray-100 dark:border-zinc-800 bg-gray-50 dark:bg-zinc-800/40 px-4 py-3"
              >
                <div className="shrink-0">
                  <span className="text-xs font-semibold text-gray-500 dark:text-zinc-400">
                    #{entry.scan_number}
                  </span>
                </div>

                <div className="flex-1 min-w-0">
                  <p className="text-xs text-gray-500 dark:text-zinc-400">
                    {formatDate(entry.completed_at)}
                  </p>
                  {entry.correction_risk && (
                    <p className="text-xs text-gray-400 dark:text-zinc-500 mt-0.5">
                      {entry.correction_risk} risk · {entry.error_count} error{entry.error_count !== 1 ? 's' : ''}
                    </p>
                  )}
                </div>

                {entry.readiness_score !== null && (
                  <div
                    className={[
                      'shrink-0 w-10 h-10 rounded-full flex items-center justify-center text-sm font-bold tabular-nums',
                      scoreChipColor(entry.readiness_score, entry.readiness_label),
                    ].join(' ')}
                  >
                    {entry.readiness_score}
                  </div>
                )}

                <button
                  onClick={() => setActiveEntry(entry)}
                  className="shrink-0 text-xs text-blue-600 dark:text-blue-400 hover:underline font-medium"
                >
                  View
                </button>
              </div>
            ))}
          </div>
        )}
      </div>
    </>
  )
}

/**
 * The scan price for one review's city.
 *
 * A rescan charges the jurisdiction's rate, so the panel has to quote the
 * jurisdiction's rate. Austin is $5 / $7.50 against the $10 / $17.50 the panel
 * used to print for everybody. Returns the static San José string until the
 * catalogue loads, which is what the panel displayed unconditionally before.
 */
function useScanPrice(
  jurisdiction: string | null | undefined,
  scanType: 'light' | 'deep',
): string {
  const [cents, setCents] = useState<{ light: number; deep: number } | null>(null)

  useEffect(() => {
    if (!jurisdiction) return
    let cancelled = false
    jurisdictionsApi
      .list()
      .then((list) => {
        if (cancelled) return
        const match = list.find((j) => j.slug === jurisdiction)
        if (match) {
          setCents({ light: match.light_scan_cents, deep: match.deep_scan_cents })
        }
      })
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [jurisdiction])

  if (!cents) return scanType === 'deep' ? '$17.50' : '$10'
  return formatPrice(scanType === 'deep' ? cents.deep : cents.light)
}

function RescanPanel({
  reviewId,
  rescanCount,
  scanType,
  jurisdiction,
}: {
  reviewId: string
  rescanCount: number
  scanType: 'light' | 'deep'
  jurisdiction?: string | null
}) {
  const [files, setFiles] = useState<File[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const queryClient = useQueryClient()
  const fileInputRef = useRef<HTMLInputElement>(null)

  const isFree = rescanCount === 0
  // Follows the review's own city. This was `scanType === 'deep' ? '$17.50' :
  // '$10'` — San José's rate, shown to every city, on a button that charges
  // money. An Austin rescan is $5 / $7.50, so the panel quoted double what it
  // took. The static values remain only as the pre-load fallback.
  const price = useScanPrice(jurisdiction, scanType)

  function handleFileChange(e: React.ChangeEvent<HTMLInputElement>) {
    setFiles(Array.from(e.target.files ?? []))
    setError('')
  }

  async function handleSubmit() {
    if (files.length === 0) {
      setError('Please select at least one updated file.')
      return
    }
    setLoading(true)
    setError('')
    try {
      const result = await reviewsApi.rescanReview(reviewId, files)
      if (result.checkout_url) {
        // Navigating away — leave the button busy so it cannot be pressed
        // again during the redirect.
        window.location.href = result.checkout_url
        return
      }
      queryClient.invalidateQueries({ queryKey: ['review', reviewId] })
      queryClient.invalidateQueries({ queryKey: ['report', reviewId] })
      // Only the failure path cleared this, so a successful re-scan left the
      // control reading "Submitting..." for good — a tester watched the scan
      // reach Completed and Scan History appear beside a button still claiming
      // to be working. Clearing the files too, because they have been spent
      // and leaving them selected invites the same scan a second time.
      setFiles([])
      setLoading(false)
    } catch {
      setError('Re-scan request failed. Please try again.')
      setLoading(false)
    }
  }

  return (
    <div className="mt-8 pt-6 border-t border-gray-100 dark:border-zinc-800">
      <h3 className="text-sm font-semibold text-gray-900 dark:text-gray-50 mb-1">
        Re-scan with Corrections
      </h3>
      <p className="text-sm text-gray-500 dark:text-zinc-400 mb-4">
        {isFree
          ? 'One free re-scan is included with your review. Upload your corrected documents below.'
          : `Additional re-scans are ${price}. Upload corrected documents and complete payment to re-analyze.`}
      </p>

      <input
        ref={fileInputRef}
        type="file"
        accept=".pdf"
        multiple
        className="hidden"
        onChange={handleFileChange}
      />

      <button
        type="button"
        onClick={() => fileInputRef.current?.click()}
        className="w-full border-2 border-dashed border-gray-200 dark:border-zinc-700 rounded-lg px-4 py-6 text-center hover:border-blue-400 dark:hover:border-blue-600 transition-colors duration-150 cursor-pointer"
      >
        <UploadCloud size={20} className="mx-auto mb-2 text-gray-400 dark:text-zinc-500" />
        {files.length > 0 ? (
          <>
            <p className="text-sm font-medium text-gray-700 dark:text-zinc-300">
              {files.length} file{files.length > 1 ? 's' : ''} selected
            </p>
            <p className="text-xs text-gray-400 dark:text-zinc-500 mt-0.5 truncate px-4">
              {files.map((f) => f.name).join(', ')}
            </p>
          </>
        ) : (
          <p className="text-sm text-gray-500 dark:text-zinc-400">
            Click to select corrected PDF files
          </p>
        )}
      </button>

      {error && <p className="mt-2 text-sm text-red-600 dark:text-red-400">{error}</p>}

      <div className="mt-3">
        <Button
          onClick={handleSubmit}
          loading={loading}
          size="sm"
          disabled={files.length === 0 || loading}
        >
          {loading ? 'Submitting...' : isFree ? 'Re-scan (Free)' : `Re-scan — ${price}`}
        </Button>
      </div>
    </div>
  )
}

function FailedView({
  reviewId,
  rescanCount,
  scanType,
  jurisdiction,
}: {
  reviewId: string
  rescanCount: number
  scanType: 'light' | 'deep'
  jurisdiction?: string | null
}) {
  return (
    <div>
      <div className="flex flex-col items-center justify-center py-16 text-center">
        <div className="w-14 h-14 rounded-full bg-red-50 dark:bg-red-950/40 flex items-center justify-center mb-4">
          <XCircle size={24} className="text-red-500 dark:text-red-400" />
        </div>
        <h2 className="text-base font-medium text-gray-900 dark:text-gray-50 mb-1">
          Review failed
        </h2>
        <p className="text-sm text-gray-500 dark:text-zinc-400 mb-4">
          We ran into an issue processing your permit packet.
        </p>
        <p className="text-sm text-gray-500 dark:text-zinc-400">
          Please{' '}
          <a
            href="mailto:support@permitpilot.example"
            className="text-blue-600 dark:text-blue-400 hover:underline"
          >
            contact support
          </a>{' '}
          if this persists.
        </p>
      </div>
      <RescanPanel reviewId={reviewId} rescanCount={rescanCount} scanType={scanType} jurisdiction={jurisdiction} />
    </div>
  )
}

function TabBar({ active, onChange, tabs }: { active: Tab; onChange: (t: Tab) => void; tabs: readonly Tab[] }) {
  return (
    <div className="flex gap-1 border-b border-gray-200 dark:border-zinc-800 mb-6 overflow-x-auto">
      {tabs.map((tab) => (
        <button
          key={tab}
          onClick={() => onChange(tab)}
          className={[
            'relative px-3 py-2.5 text-sm font-medium whitespace-nowrap transition-colors duration-100 focus-visible:outline-none',
            active === tab
              ? 'text-blue-600 dark:text-blue-400'
              : 'text-gray-500 dark:text-zinc-400 hover:text-gray-700 dark:hover:text-zinc-200',
          ].join(' ')}
        >
          {tab}
          {active === tab && (
            <motion.div
              layoutId="tab-indicator"
              className="absolute bottom-0 left-0 right-0 h-0.5 bg-blue-600 dark:bg-blue-400 rounded-full"
              transition={{ type: 'spring', stiffness: 400, damping: 35 }}
            />
          )}
        </button>
      ))}
    </div>
  )
}

function OverviewTab({ report }: { report: Report }) {
  return (
    <div className="space-y-6">
      <div>
        <h3 className="text-sm font-medium text-gray-900 dark:text-gray-50 mb-2">Executive Summary</h3>
        <MarkdownSummary text={report.executive_summary} />
      </div>

      <div>
        <h3 className="text-sm font-medium text-gray-900 dark:text-gray-50 mb-3">Score Breakdown</h3>
        <div className="space-y-2">
          <div className="flex items-center justify-between text-sm py-2 border-b border-gray-100 dark:border-zinc-800">
            <span className="text-gray-600 dark:text-zinc-400">Starting score</span>
            <span className="font-medium text-gray-900 dark:text-gray-50">
              {report.score_breakdown.starting_score}
            </span>
          </div>
          {report.score_breakdown.deductions.map((d, i) => (
            <div
              key={i}
              className="flex items-start justify-between text-sm py-2 border-b border-gray-100 dark:border-zinc-800 last:border-0"
            >
              <div className="flex items-center gap-2 min-w-0">
                <AlertTriangle
                  size={13}
                  className={
                    d.severity === 'critical'
                      ? 'text-red-500 shrink-0'
                      : d.severity === 'high'
                      ? 'text-orange-500 shrink-0'
                      : 'text-amber-500 shrink-0'
                  }
                />
                <div className="min-w-0">
                  <span className="text-gray-600 dark:text-zinc-400 block truncate">{d.finding_title}</span>
                  <span className="text-xs text-gray-400 dark:text-zinc-500">{d.agent}</span>
                </div>
              </div>
              <span className="font-medium text-red-600 dark:text-red-400 ml-4 shrink-0 tabular-nums">
                {d.weighted_deduction.toFixed(1)}
              </span>
            </div>
          ))}
          <div className="flex items-center justify-between text-sm pt-2">
            <span className="font-semibold text-gray-900 dark:text-gray-50">Final score</span>
            <span className={`font-bold tabular-nums ${scoreColor(report.score_breakdown.final_score, report.scores.readiness_label)}`}>
              {report.score_breakdown.final_score}
            </span>
          </div>
        </div>
      </div>
    </div>
  )
}

function MarkdownSummary({ text }: { text: string }) {
  return (
    <div className="text-sm text-gray-600 dark:text-zinc-400 leading-relaxed space-y-2">
      {text.split('\n').map((raw, index) => {
        const heading = raw.match(/^#{1,6}\s+(.+)$/)
        const line = heading ? heading[1] : raw
        if (!line.trim()) return null
        const parts = line.split(/(\*\*[^*]+\*\*)/g)
        const content = parts.map((part, partIndex) =>
          part.startsWith('**') && part.endsWith('**') ? (
            <strong key={partIndex} className="font-semibold text-gray-800 dark:text-zinc-200">
              {part.slice(2, -2)}
            </strong>
          ) : (
            part
          ),
        )
        return heading ? (
          <h4 key={index} className="font-semibold text-gray-900 dark:text-gray-100">
            {content}
          </h4>
        ) : (
          <p key={index}>{content}</p>
        )
      })}
    </div>
  )
}

function FindingsTab({ report }: { report: Report }) {
  const hasBlockers = report.submission_blockers.length > 0
  const hasHigh = report.high_risk_issues.length > 0
  const hasMedium = report.medium_risk_issues.length > 0

  if (!hasBlockers && !hasHigh && !hasMedium) {
    return (
      <div className="flex flex-col items-center py-12 text-center">
        <CheckCircle size={32} className="text-green-500 mb-3" />
        <p className="text-sm font-medium text-gray-900 dark:text-gray-50">No major issues found</p>
        <p className="text-xs text-gray-500 dark:text-zinc-400 mt-1">
          Your permit packet looks clean.
        </p>
      </div>
    )
  }

  return (
    <div className="space-y-6">
      {hasBlockers && (
        <section>
          <h3 className="text-sm font-semibold text-red-600 dark:text-red-400 mb-3 flex items-center gap-2">
            <XCircle size={15} />
            Submission Blockers ({report.submission_blockers.length})
          </h3>
          <div className="space-y-2">
            {report.submission_blockers.map((f, i) => (
              <FindingRow key={i} finding={f} />
            ))}
          </div>
        </section>
      )}

      {hasHigh && (
        <section>
          <h3 className="text-sm font-semibold text-orange-600 dark:text-orange-400 mb-3 flex items-center gap-2">
            <AlertTriangle size={15} />
            High Risk Issues ({report.high_risk_issues.length})
          </h3>
          <div className="space-y-2">
            {report.high_risk_issues.map((f, i) => (
              <FindingRow key={i} finding={f} />
            ))}
          </div>
        </section>
      )}

      {hasMedium && (
        <section>
          <h3 className="text-sm font-semibold text-amber-600 dark:text-amber-400 mb-3 flex items-center gap-2">
            <AlertTriangle size={15} />
            Medium Risk Issues ({report.medium_risk_issues.length})
          </h3>
          <div className="space-y-2">
            {report.medium_risk_issues.map((f, i) => (
              <FindingRow key={i} finding={f} />
            ))}
          </div>
        </section>
      )}
    </div>
  )
}

function DocumentsTab({ report }: { report: Report }) {
  return (
    <div className="space-y-6">
      {report.detected_documents.length > 0 && (
        <section>
          <h3 className="text-sm font-medium text-gray-900 dark:text-gray-50 mb-3">
            Detected Documents ({report.detected_documents.length})
          </h3>
          <div className="space-y-2">
            {report.detected_documents.map((f, i) => (
              <FindingRow key={i} finding={f} />
            ))}
          </div>
        </section>
      )}

      {report.missing_documents.length > 0 && (
        <section>
          <h3 className="text-sm font-medium text-gray-900 dark:text-gray-50 mb-3">
            Missing Documents ({report.missing_documents.length})
          </h3>
          <div className="space-y-2">
            {report.missing_documents.map((f, i) => (
              <FindingRow key={i} finding={f} />
            ))}
          </div>
        </section>
      )}

      {report.detected_documents.length === 0 && report.missing_documents.length === 0 && (
        <p className="text-sm text-gray-500 dark:text-zinc-400 text-center py-10">
          No document findings available.
        </p>
      )}
    </div>
  )
}

function PolicyTab({ report }: { report: Report }) {
  const citations = report.policy_citations ?? []
  if (citations.length === 0) {
    return (
      <p className="text-sm text-gray-500 dark:text-zinc-400 text-center py-10">
        No policy citations available for this scan.
      </p>
    )
  }
  return (
    <div className="space-y-4">
      <p className="text-xs text-gray-500 dark:text-zinc-400">
        Relevant policy excerpts retrieved for this permit type and city.
      </p>
      {citations.map((c, i) => (
        <div
          key={i}
          className="rounded-lg border border-gray-100 dark:border-zinc-800 bg-gray-50 dark:bg-zinc-800/50 px-4 py-3"
        >
          <p className="text-sm font-medium text-gray-900 dark:text-gray-50 mb-1">
            {c.title.replace(/^Policy:\s*/i, '')}
          </p>
          <p className="text-sm text-gray-600 dark:text-zinc-400 leading-relaxed">{c.description}</p>
          {c.evidence && (
            <p className="text-xs text-gray-400 dark:text-zinc-500 mt-2 truncate">{c.evidence}</p>
          )}
        </div>
      ))}
    </div>
  )
}

function PacketDetailsTab({ report }: { report: Report }) {
  const { packet_summary } = report

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-4">
        {[
          { label: 'Files Uploaded', value: packet_summary.files_uploaded },
          { label: 'Total Pages', value: packet_summary.total_pages },
          { label: 'OCR Pages', value: packet_summary.ocr_pages },
          { label: 'Sheet Types', value: packet_summary.sheet_types_found.length },
        ].map((item) => (
          <div
            key={item.label}
            className="bg-gray-50 dark:bg-zinc-800 rounded-lg px-4 py-3 text-center"
          >
            <p className="text-2xl font-bold text-gray-900 dark:text-gray-50 tabular-nums">
              {item.value}
            </p>
            <p className="text-xs text-gray-500 dark:text-zinc-400 mt-0.5">{item.label}</p>
          </div>
        ))}
      </div>

      {packet_summary.sheet_types_found.length > 0 && (
        <div>
          <h3 className="text-sm font-medium text-gray-900 dark:text-gray-50 mb-2">Sheet Types Found</h3>
          <div className="flex flex-wrap gap-2">
            {packet_summary.sheet_types_found.map((t) => (
              <span
                key={t}
                className="px-2.5 py-1 rounded-full bg-gray-100 dark:bg-zinc-800 text-xs text-gray-700 dark:text-zinc-300 font-medium"
              >
                {t}
              </span>
            ))}
          </div>
        </div>
      )}

      {packet_summary.forms_detected.length > 0 && (
        <div>
          <h3 className="text-sm font-medium text-gray-900 dark:text-gray-50 mb-2">Forms Detected</h3>
          <div className="flex flex-wrap gap-2">
            {packet_summary.forms_detected.map((f) => (
              <span
                key={f}
                className="px-2.5 py-1 rounded-full bg-blue-50 dark:bg-blue-950/60 text-xs text-blue-700 dark:text-blue-300 font-medium"
              >
                {f}
              </span>
            ))}
          </div>
        </div>
      )}

      {Object.keys(report.field_summary).length > 0 && (
        <div>
          <h3 className="text-sm font-medium text-gray-900 dark:text-gray-50 mb-3">Field Summary</h3>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-gray-100 dark:border-zinc-800">
                  <th className="text-left py-2 text-xs text-gray-500 dark:text-zinc-400 font-medium pr-4">Field</th>
                  <th className="text-center py-2 text-xs text-gray-500 dark:text-zinc-400 font-medium px-4">Found</th>
                  <th className="text-center py-2 text-xs text-gray-500 dark:text-zinc-400 font-medium px-4">Consistent</th>
                  <th className="text-right py-2 text-xs text-gray-500 dark:text-zinc-400 font-medium pl-4">Occurrences</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(report.field_summary).map(([field, data]) => (
                  <tr key={field} className="border-b border-gray-50 dark:border-zinc-800/50 last:border-0">
                    <td className="py-2 pr-4 text-gray-700 dark:text-zinc-300 font-medium">{field}</td>
                    <td className="py-2 px-4 text-center">
                      {data.found ? (
                        <CheckCircle size={14} className="text-green-500 mx-auto" />
                      ) : (
                        <XCircle size={14} className="text-red-500 mx-auto" />
                      )}
                    </td>
                    <td className="py-2 px-4 text-center">
                      {data.consistent ? (
                        <CheckCircle size={14} className="text-green-500 mx-auto" />
                      ) : (
                        <XCircle size={14} className="text-red-400 mx-auto" />
                      )}
                    </td>
                    <td className="py-2 pl-4 text-right text-gray-600 dark:text-zinc-400 tabular-nums">
                      {data.occurrence_count}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}

function ReportViewer({ report, isDeep }: { report: Report; isDeep: boolean }) {
  const tabs = isDeep ? DEEP_TABS : TABS
  const [activeTab, setActiveTab] = useState<Tab>('Overview')
  const { scores } = report

  return (
    <div className="space-y-6">
      <div
        className={[
          'rounded-xl border p-6',
          scoreBgColor(scores.readiness_score, scores.readiness_label),
        ].join(' ')}
      >
        <div className="flex flex-col sm:flex-row items-start sm:items-center gap-6">
          <ScoreDisplay score={scores.readiness_score} label={scores.readiness_label} size="lg" />
          <div className="flex-1 grid grid-cols-2 gap-4">
            <div>
              <p className="text-xs font-medium text-gray-500 dark:text-zinc-400 uppercase tracking-wide mb-0.5">
                Correction Risk
              </p>
              <p className="text-sm font-semibold text-gray-900 dark:text-gray-50">
                {scores.correction_risk}
              </p>
            </div>
            <div>
              <p className="text-xs font-medium text-gray-500 dark:text-zinc-400 uppercase tracking-wide mb-0.5">
                Confidence
              </p>
              <p className="text-sm font-semibold text-gray-900 dark:text-gray-50">
                {scores.confidence}
              </p>
            </div>
            <div>
              <p className="text-xs font-medium text-gray-500 dark:text-zinc-400 uppercase tracking-wide mb-0.5">
                Blockers
              </p>
              <p className="text-sm font-semibold text-red-600 dark:text-red-400">
                {report.score_breakdown.blockers_count}
              </p>
            </div>
            <div>
              <p className="text-xs font-medium text-gray-500 dark:text-zinc-400 uppercase tracking-wide mb-0.5">
                High Risk
              </p>
              <p className="text-sm font-semibold text-orange-600 dark:text-orange-400">
                {report.score_breakdown.high_count}
              </p>
            </div>
          </div>
        </div>
      </div>

      <TabBar active={activeTab} onChange={setActiveTab} tabs={tabs} />

      <AnimatePresence mode="wait">
        <motion.div
          key={activeTab}
          initial={{ opacity: 0, y: 6 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -4 }}
          transition={{ duration: 0.15 }}
        >
          {activeTab === 'Overview' && <OverviewTab report={report} />}
          {activeTab === 'Findings' && <FindingsTab report={report} />}
          {activeTab === 'Documents' && <DocumentsTab report={report} />}
          {activeTab === 'Policy' && <PolicyTab report={report} />}
          {activeTab === 'Packet Details' && <PacketDetailsTab report={report} />}
        </motion.div>
      </AnimatePresence>
    </div>
  )
}

function OutcomeModal({
  reviewId,
  cityLabel,
  onClose,
  onSubmitted,
}: {
  reviewId: string
  /** Resolved server-side. Defaulted only so a legacy report still renders. */
  cityLabel: string
  onClose: () => void
  onSubmitted: () => void
}) {
  const [step, setStep] = useState<1 | 2 | 3 | 4>(1)
  const [submittedToCity, setSubmittedToCity] = useState<boolean | null>(null)
  const [cityResult, setCityResult] = useState<CityResult | null>(null)
  const [submittedAt, setSubmittedAt] = useState('')
  const [issuedAt, setIssuedAt] = useState('')
  const [correctionCycles, setCorrectionCycles] = useState<string>('')
  const [notes, setNotes] = useState('')
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState('')
  // Step 4 correction letter upload
  const [letterFile, setLetterFile] = useState<File | null>(null)
  const [uploading, setUploading] = useState(false)
  const [letterSaved, setLetterSaved] = useState(false)
  const letterInputRef = useRef<HTMLInputElement>(null)

  async function handleSave() {
    setSaving(true)
    setSaveError('')
    try {
      const payload: OutcomeRequest = {
        submitted_to_city: submittedToCity ?? false,
        city_result: cityResult ?? undefined,
        correction_cycles: correctionCycles ? parseInt(correctionCycles, 10) : undefined,
        submitted_at: submittedAt || undefined,
        issued_at: issuedAt || undefined,
        notes: notes || undefined,
      }
      await outcomesApi.submitOutcome(reviewId, payload)
      onSubmitted()
      setStep(4)
    } catch {
      setSaveError('Failed to save outcome. Please try again.')
    } finally {
      setSaving(false)
    }
  }

  async function handleSaveNotYet() {
    setSaving(true)
    setSaveError('')
    try {
      const payload: OutcomeRequest = {
        submitted_to_city: false,
        notes: notes || undefined,
      }
      await outcomesApi.submitOutcome(reviewId, payload)
      onSubmitted()
      onClose()
    } catch {
      setSaveError('Failed to save. Please try again.')
    } finally {
      setSaving(false)
    }
  }

  async function handleUploadLetter() {
    if (!letterFile) return
    setUploading(true)
    try {
      await outcomesApi.uploadCorrectionLetter(reviewId, letterFile)
      setLetterSaved(true)
    } catch {
      // silent — user can retry
    } finally {
      setUploading(false)
    }
  }

  return (
    <Modal
      onClose={onClose}
      labelledBy="outcome-dialog-title"
      overlayClassName="overflow-y-auto bg-black/60 backdrop-blur-sm"
      className="max-w-md shadow-2xl dark:bg-zinc-900"
    >
      <>
        {/* Header */}
        <div className="flex items-center justify-between px-6 pt-5 pb-4 border-b border-gray-100 dark:border-zinc-800">
          <h2
            id="outcome-dialog-title"
            className="text-base font-semibold text-gray-900 dark:text-gray-50"
          >
            {step === 1 && 'Record Outcome'}
            {step === 2 && 'What was the result?'}
            {step === 3 && 'A few more details'}
            {step === 4 && 'Outcome recorded'}
          </h2>
          <button
            onClick={onClose}
            className="w-8 h-8 flex items-center justify-center rounded-md hover:bg-gray-100 dark:hover:bg-zinc-800 transition-colors"
          >
            <X size={16} className="text-gray-500 dark:text-zinc-400" />
          </button>
        </div>

        <div className="px-6 py-5">
          {/* Step 1 — Did you submit? */}
          {step === 1 && (
            <div className="space-y-4">
              <p className="text-sm text-gray-600 dark:text-zinc-400">
                Did you submit this permit packet to {cityLabel}?
              </p>
              <div className="grid grid-cols-2 gap-3">
                <button
                  onClick={() => {
                    setSubmittedToCity(true)
                    setStep(2)
                  }}
                  className="rounded-lg border-2 border-gray-200 dark:border-zinc-700 hover:border-blue-500 dark:hover:border-blue-400 px-4 py-5 text-center transition-colors"
                >
                  <span className="text-2xl mb-2 block">Yes</span>
                  <span className="text-sm text-gray-600 dark:text-zinc-400">I submitted</span>
                </button>
                <button
                  onClick={() => setSubmittedToCity(false)}
                  className={[
                    'rounded-lg border-2 px-4 py-5 text-center transition-colors',
                    submittedToCity === false
                      ? 'border-blue-500 dark:border-blue-400 bg-blue-50 dark:bg-blue-950/30'
                      : 'border-gray-200 dark:border-zinc-700 hover:border-blue-500 dark:hover:border-blue-400',
                  ].join(' ')}
                >
                  <span className="text-2xl mb-2 block">Not yet</span>
                  <span className="text-sm text-gray-600 dark:text-zinc-400">Still preparing</span>
                </button>
              </div>

              {submittedToCity === false && (
                <div className="space-y-3 pt-2">
                  <textarea
                    value={notes}
                    onChange={(e) => setNotes(e.target.value)}
                    maxLength={2000}
                    placeholder="Any notes? (optional)"
                    rows={3}
                    className="w-full rounded-lg border border-gray-200 dark:border-zinc-700 bg-white dark:bg-zinc-800 text-sm text-gray-900 dark:text-gray-50 px-3 py-2 placeholder:text-gray-400 dark:placeholder:text-zinc-500 focus:outline-none focus:ring-2 focus:ring-blue-500 resize-none"
                  />
                  {saveError && <p className="text-sm text-red-600 dark:text-red-400">{saveError}</p>}
                  <Button onClick={handleSaveNotYet} loading={saving} size="sm">
                    Save
                  </Button>
                </div>
              )}
            </div>
          )}

          {/* Step 2 — City result */}
          {step === 2 && (
            <div className="space-y-4">
              <div className="grid grid-cols-2 gap-3">
                {(
                  [
                    { value: 'accepted' as CityResult, label: 'Accepted for review', icon: '✓', color: 'green' },
                    { value: 'corrections_required' as CityResult, label: 'Corrections required', icon: '✗', color: 'red' },
                    { value: 'pending' as CityResult, label: 'Still pending', icon: '⏳', color: 'gray' },
                    { value: 'rejected' as CityResult, label: 'Rejected', icon: '✗', color: 'red' },
                  ] as const
                ).map((opt) => (
                  <button
                    key={opt.value}
                    onClick={() => {
                      setCityResult(opt.value)
                      setStep(3)
                    }}
                    className={[
                      'rounded-lg border-2 px-3 py-4 text-left transition-colors',
                      opt.color === 'green'
                        ? 'border-gray-200 dark:border-zinc-700 hover:border-green-500 dark:hover:border-green-400'
                        : opt.color === 'red'
                        ? 'border-gray-200 dark:border-zinc-700 hover:border-red-500 dark:hover:border-red-400'
                        : 'border-gray-200 dark:border-zinc-700 hover:border-gray-400 dark:hover:border-zinc-500',
                    ].join(' ')}
                  >
                    <span className="text-xl mb-1 block">{opt.icon}</span>
                    <span className="text-sm font-medium text-gray-900 dark:text-gray-50">{opt.label}</span>
                  </button>
                ))}
              </div>
              <button
                onClick={() => setStep(1)}
                className="text-sm text-blue-600 dark:text-blue-400 hover:underline"
              >
                Back
              </button>
            </div>
          )}

          {/* Step 3 — Details */}
          {step === 3 && (
            <div className="space-y-4">
              <div>
                <label className="block text-xs font-medium text-gray-700 dark:text-zinc-300 mb-1">
                  When did you submit?
                </label>
                <input
                  type="date"
                  value={submittedAt}
                  onChange={(e) => setSubmittedAt(e.target.value)}
                  className="w-full rounded-lg border border-gray-200 dark:border-zinc-700 bg-white dark:bg-zinc-800 text-sm text-gray-900 dark:text-gray-50 px-3 py-2 focus:outline-none focus:ring-2 focus:ring-blue-500"
                />
              </div>

              {cityResult === 'accepted' && (
                <div>
                  <label className="block text-xs font-medium text-gray-700 dark:text-zinc-300 mb-1">
                    When was the permit issued? (optional)
                  </label>
                  <input
                    type="date"
                    value={issuedAt}
                    onChange={(e) => setIssuedAt(e.target.value)}
                    className="w-full rounded-lg border border-gray-200 dark:border-zinc-700 bg-white dark:bg-zinc-800 text-sm text-gray-900 dark:text-gray-50 px-3 py-2 focus:outline-none focus:ring-2 focus:ring-blue-500"
                  />
                </div>
              )}

              {cityResult === 'corrections_required' && (
                <div>
                  <label className="block text-xs font-medium text-gray-700 dark:text-zinc-300 mb-1">
                    How many correction cycles?
                  </label>
                  <input
                    type="number"
                    min={1}
                    max={10}
                    value={correctionCycles}
                    onChange={(e) => setCorrectionCycles(e.target.value)}
                    className="w-full rounded-lg border border-gray-200 dark:border-zinc-700 bg-white dark:bg-zinc-800 text-sm text-gray-900 dark:text-gray-50 px-3 py-2 focus:outline-none focus:ring-2 focus:ring-blue-500"
                    placeholder="1"
                  />
                </div>
              )}

              <div>
                <label className="block text-xs font-medium text-gray-700 dark:text-zinc-300 mb-1">
                  Notes (optional)
                </label>
                <textarea
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                  maxLength={2000}
                  placeholder="Any notes about what the city flagged?"
                  rows={3}
                  className="w-full rounded-lg border border-gray-200 dark:border-zinc-700 bg-white dark:bg-zinc-800 text-sm text-gray-900 dark:text-gray-50 px-3 py-2 placeholder:text-gray-400 dark:placeholder:text-zinc-500 focus:outline-none focus:ring-2 focus:ring-blue-500 resize-none"
                />
                <p className="text-xs text-gray-400 dark:text-zinc-500 mt-1 text-right">
                  {notes.length}/2000
                </p>
              </div>

              {saveError && <p className="text-sm text-red-600 dark:text-red-400">{saveError}</p>}

              <div className="flex items-center gap-3">
                <Button onClick={handleSave} loading={saving} size="sm">
                  Save outcome
                </Button>
                <button
                  onClick={() => setStep(2)}
                  className="text-sm text-blue-600 dark:text-blue-400 hover:underline"
                >
                  Back
                </button>
              </div>
            </div>
          )}

          {/* Step 4 — Confirmation */}
          {step === 4 && (
            <div className="space-y-4">
              <div className="flex flex-col items-center py-4 text-center">
                <div className="w-12 h-12 rounded-full bg-green-100 dark:bg-green-950/40 flex items-center justify-center mb-3">
                  <CheckCircle size={24} className="text-green-600 dark:text-green-400" />
                </div>
                <p className="text-sm font-medium text-gray-900 dark:text-gray-50">
                  Outcome recorded. Thank you!
                </p>
                <p className="text-xs text-gray-500 dark:text-zinc-400 mt-1">
                  Your feedback helps improve the AI for future users.
                </p>
              </div>

              {cityResult === 'corrections_required' && (
                <div className="rounded-lg border border-amber-200 dark:border-amber-800 bg-amber-50 dark:bg-amber-950/30 px-4 py-4">
                  <p className="text-sm font-medium text-gray-900 dark:text-gray-50 mb-1">
                    Upload your correction letter for a free re-scan
                  </p>
                  <p className="text-xs text-gray-500 dark:text-zinc-400 mb-3">
                    PDF only. We'll analyze the corrections and help you fix them.
                  </p>
                  <input
                    ref={letterInputRef}
                    type="file"
                    accept=".pdf"
                    className="hidden"
                    onChange={(e) => setLetterFile(e.target.files?.[0] ?? null)}
                  />
                  {letterSaved ? (
                    <p className="text-sm text-green-600 dark:text-green-400">
                      Letter saved. Use the Re-scan button to submit corrected documents.
                    </p>
                  ) : (
                    <div className="space-y-2">
                      <button
                        onClick={() => letterInputRef.current?.click()}
                        className="text-sm text-blue-600 dark:text-blue-400 hover:underline"
                      >
                        {letterFile ? letterFile.name : 'Choose PDF file...'}
                      </button>
                      {letterFile && (
                        <div>
                          <Button
                            onClick={handleUploadLetter}
                            loading={uploading}
                            size="sm"
                            variant="secondary"
                          >
                            Upload &amp; offer re-scan
                          </Button>
                        </div>
                      )}
                    </div>
                  )}
                </div>
              )}

              <div className="flex justify-end">
                <Button onClick={onClose} size="sm" variant="secondary">
                  Close
                </Button>
              </div>
            </div>
          )}
        </div>
      </>
    </Modal>
  )
}

function OutcomePrompt({
  reviewId,
  cityLabel,
  hasOutcome,
  onOutcomeSubmitted,
}: {
  reviewId: string
  cityLabel: string
  hasOutcome: boolean
  onOutcomeSubmitted: () => void
}) {
  const dismissKey = `permit-pilot-outcome-dismissed-${reviewId}`
  const [dismissed, setDismissed] = useState(() => {
    try {
      return localStorage.getItem(dismissKey) === 'true'
    } catch {
      return false
    }
  })
  const [modalOpen, setModalOpen] = useState(false)

  if (hasOutcome || dismissed) return null

  function handleDismiss() {
    try {
      localStorage.setItem(dismissKey, 'true')
    } catch {
      // ignore
    }
    setDismissed(true)
  }

  function handleSubmitted() {
    onOutcomeSubmitted()
  }

  return (
    <>
      {modalOpen && (
        <OutcomeModal
          reviewId={reviewId}
          cityLabel={cityLabel}
          onClose={() => setModalOpen(false)}
          onSubmitted={handleSubmitted}
        />
      )}
      <div className="mb-6 rounded-lg border border-amber-200 dark:border-amber-800 bg-amber-50 dark:bg-amber-950/20 px-4 py-3 flex items-start gap-3">
        <MessageSquare size={16} className="text-amber-600 dark:text-amber-400 mt-0.5 shrink-0" />
        <div className="flex-1 min-w-0">
          <p className="text-sm text-amber-900 dark:text-amber-200">
            Did you submit this packet to {cityLabel}? Tell us what happened — it takes 30 seconds and helps improve the AI.
          </p>
          <div className="mt-2">
            <Button
              onClick={() => setModalOpen(true)}
              size="sm"
            >
              Record outcome
            </Button>
          </div>
        </div>
        <button
          onClick={handleDismiss}
          className="shrink-0 text-amber-600 dark:text-amber-400 hover:text-amber-800 dark:hover:text-amber-200 transition-colors"
          aria-label="Dismiss"
        >
          <X size={16} />
        </button>
      </div>
    </>
  )
}

function CompletedView({
  report,
  isDeep,
  reviewId,
  rescanCount,
  scanType,
  jurisdiction,
  hasOutcome,
  onOutcomeSubmitted,
}: {
  report: Report
  isDeep: boolean
  reviewId: string
  rescanCount: number
  scanType: 'light' | 'deep'
  jurisdiction?: string | null
  hasOutcome: boolean
  onOutcomeSubmitted: () => void
}) {
  const [exporting, setExporting] = useState(false)
  const cityLabel = report.jurisdiction_label ?? 'your local permitting authority'

  async function handleExportPdf() {
    setExporting(true)
    try {
      await reviewsApi.downloadReport(reviewId)
    } finally {
      setExporting(false)
    }
  }

  return (
    <div className="space-y-6">
      <OutcomePrompt
        reviewId={reviewId}
        cityLabel={cityLabel}
        hasOutcome={hasOutcome}
        onOutcomeSubmitted={onOutcomeSubmitted}
      />

      <ReportViewer report={report} isDeep={isDeep} />

      <div className="flex justify-end">
        <Button onClick={handleExportPdf} loading={exporting} size="sm" variant="secondary">
          {!exporting && <Download size={14} className="mr-1.5" />}
          {exporting ? 'Exporting...' : 'Export PDF'}
        </Button>
      </div>

      <RescanPanel reviewId={reviewId} rescanCount={rescanCount} scanType={scanType} jurisdiction={jurisdiction} />
    </div>
  )
}

export default function ReviewDetail() {
  const { id } = useParams<{ id: string }>()
  const [searchParams] = useSearchParams()
  const paymentResult = searchParams.get('payment') // 'success' | 'cancelled' | null

  const { data: review } = useQuery({
    queryKey: ['review', id],
    queryFn: () => reviewsApi.getReview(id!),
    refetchInterval: (query) => {
      const status = query.state.data?.status
      return status === 'queued' || status === 'processing' ? 3000 : false
    },
    enabled: !!id,
  })

  const { data: outcomeData } = useQuery({
    queryKey: ['outcome', id],
    queryFn: () => outcomesApi.getOutcome(id!),
    enabled: !!id && review?.status === 'completed',
    staleTime: 30_000,
    retry: false,
  })

  const [outcomeSubmitted, setOutcomeSubmitted] = useState(false)

  const status = review?.status
  const report = review?.report as Report | null | undefined
  const isDeep = review?.scan_type === 'deep'
  const hasOutcome = outcomeSubmitted || (outcomeData?.has_outcome ?? review?.has_outcome ?? false)

  const queryClient = useQueryClient()
  const confirmedRef = useRef(false)
  useEffect(() => {
    if (
      paymentResult === 'success' &&
      status === 'pending_payment' &&
      id &&
      !confirmedRef.current
    ) {
      confirmedRef.current = true
      paymentsApi.confirmPayment(id).then(() => {
        queryClient.invalidateQueries({ queryKey: ['review', id] })
      }).catch(() => {
        confirmedRef.current = false
      })
    }
  }, [paymentResult, status, id, queryClient])

  return (
    <PageWrapper>
      <div className="max-w-3xl mx-auto px-4 sm:px-6 py-8">
        <Link
          to="/dashboard"
          className="inline-flex items-center gap-1.5 text-sm text-gray-500 dark:text-zinc-400 hover:text-gray-700 dark:hover:text-zinc-200 transition-colors duration-100 mb-6"
        >
          <ArrowLeft size={14} />
          Back to Reviews
        </Link>

        {review && (
          <div className="flex items-start justify-between mb-6 gap-4">
            <div>
              <h1 className="text-xl font-semibold text-gray-900 dark:text-gray-50">
                {review.address || 'No address provided'}
              </h1>
              <div className="flex items-center gap-2 mt-1">
                <span className="text-sm text-gray-500 dark:text-zinc-400">
                  {review.permit_type || 'Auto-detect'}
                </span>
                <span className="text-gray-300 dark:text-zinc-700">·</span>
                <span className="text-sm text-gray-400 dark:text-zinc-500">
                  {formatDate(review.created_at)}
                </span>
              </div>
            </div>
            <StatusBadge status={review.status} />
          </div>
        )}

        {!review && (
          <div className="flex items-center justify-center py-20">
            <Spinner size={28} className="text-blue-600" />
          </div>
        )}

        {review && (
          <AnimatePresence mode="wait">
            {status === 'pending_payment' && (
              <motion.div
                key="payment"
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0 }}
                transition={{ duration: 0.2 }}
              >
                <PaymentView reviewId={id!} cancelled={paymentResult === 'cancelled'} />
              </motion.div>
            )}

            {(status === 'queued' || status === 'processing') && (
              <motion.div
                key="processing"
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0 }}
                transition={{ duration: 0.2 }}
              >
                {paymentResult === 'success' && (
                  <p className="text-sm text-green-600 dark:text-green-400 text-center mb-4">
                    Payment confirmed — your review is processing.
                  </p>
                )}
                <ProcessingView status={status} />
              </motion.div>
            )}

            {status === 'failed' && (
              <motion.div
                key="failed"
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0 }}
                transition={{ duration: 0.2 }}
              >
                <FailedView
                  reviewId={id!}
                  rescanCount={review.rescan_count ?? 0}
                  scanType={review.scan_type}
                  jurisdiction={review.jurisdiction}
                />
              </motion.div>
            )}

            {status === 'completed' && report && (
              <motion.div
                key="completed"
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0 }}
                transition={{ duration: 0.25 }}
              >
                <CompletedView
                  report={report}
                  isDeep={isDeep}
                  reviewId={id!}
                  rescanCount={review.rescan_count ?? 0}
                  scanType={review.scan_type}
                  jurisdiction={review.jurisdiction}
                  hasOutcome={hasOutcome}
                  onOutcomeSubmitted={() => setOutcomeSubmitted(true)}
                />
              </motion.div>
            )}

            {status === 'completed' && !report && (
              <motion.div
                key="loading-report"
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0 }}
                className="flex flex-col items-center justify-center py-20 text-center"
              >
                <p className="text-sm text-gray-500 dark:text-zinc-400 mb-4">
                  Report is taking longer than expected.
                </p>
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => queryClient.invalidateQueries({ queryKey: ['review', id] })}
                >
                  Retry
                </Button>
              </motion.div>
            )}
          </AnimatePresence>
        )}

        {review && review.rescan_count > 0 && (
          <ScanHistoryPanel reviewId={id!} />
        )}

        {report && (
          <div className="mt-8 pt-6 border-t border-gray-100 dark:border-zinc-800">
            <div className="flex items-start gap-2">
              <FileText size={13} className="text-gray-300 dark:text-zinc-600 mt-0.5 shrink-0" />
              <p className="text-xs text-gray-400 dark:text-zinc-500 leading-relaxed">
                {report.disclaimer}
              </p>
            </div>
          </div>
        )}
      </div>
    </PageWrapper>
  )
}
