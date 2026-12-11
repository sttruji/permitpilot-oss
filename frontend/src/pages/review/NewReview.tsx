import { useState, useRef, useEffect, type DragEvent, type ChangeEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ArrowLeft, UploadCloud, X, FileText, Zap, Search, MapPin } from 'lucide-react'
import { reviewsApi } from '../../api/reviews'
import { authApi } from '../../api/auth'
import { useAuthStore } from '../../store/auth'
import { jurisdictionsApi, formatPrice } from '../../api/jurisdictions'
import type { Jurisdiction } from '../../types'
import PageWrapper from '../../components/layout/PageWrapper'
import Button from '../../components/ui/Button'
import Input from '../../components/ui/Input'
import VerificationBanner from '../../components/ui/VerificationBanner'
import { cn, formatFileSize } from '../../lib/utils'
import { apiErrorMessage } from '../../lib/apiError'

const SCAN_TIERS = [
  {
    id: 'light' as const,
    label: 'Light Scan',
    price: '$10',
    icon: Zap,
    tagline: 'Completeness check',
    features: [
      'Document checklist (15 items)',
      'Field extraction & validation',
      'Zoning district lookup',
      'Readiness score + risk rating',
    ],
  },
  {
    id: 'deep' as const,
    label: 'Deep Scan',
    price: '$17.50',
    icon: Search,
    tagline: 'Full technical review',
    features: [
      'Everything in Light Scan',
      'Site plan vision analysis',
      'Cross-sheet consistency check',
      'Jurisdiction-specific policy citations',
    ],
  },
]

const MAX_FILES = 10
const ACCEPT = '.pdf'

export default function NewReview() {
  const navigate = useNavigate()
  const fileInputRef = useRef<HTMLInputElement>(null)

  const [files, setFiles] = useState<File[]>([])
  const [permitType, setPermitType] = useState('')
  const [address, setAddress] = useState('')
  const [scanType, setScanType] = useState<'light' | 'deep'>('light')
  const [dragging, setDragging] = useState(false)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const [jurisdictions, setJurisdictions] = useState<Jurisdiction[]>([])
  const [jurisdiction, setJurisdiction] = useState('')
  const [catalogLoading, setCatalogLoading] = useState(true)

  // Load the jurisdiction catalogue and prefill from the user's saved
  // preference. A contractor who only works one market should never have to
  // pick it again; a user with no saved preference is left blank on purpose,
  // so the choice is explicit rather than a default they might not notice.
  useEffect(() => {
    let cancelled = false
    async function load() {
      try {
        const [catalog, me] = await Promise.all([
          jurisdictionsApi.list(),
          authApi.getMe().catch(() => null),
        ])
        if (cancelled) return
        setJurisdictions(catalog)
        const saved = me?.default_jurisdiction
        if (saved && catalog.some((j) => j.slug === saved)) {
          setJurisdiction(saved)
        } else if (catalog.length === 1) {
          setJurisdiction(catalog[0].slug)
        }
      } catch {
        if (!cancelled) setError('Could not load jurisdictions. Refresh to try again.')
      } finally {
        if (!cancelled) setCatalogLoading(false)
      }
    }
    load()
    return () => {
      cancelled = true
    }
  }, [])

  const activeJurisdiction = jurisdictions.find((j) => j.slug === jurisdiction) ?? null

  // Permit types are per-jurisdiction: only types with a checklist and corpus
  // for the selected city are offered.
  const permitTypeOptions = [
    { value: '', label: 'Auto-detect' },
    ...(activeJurisdiction?.permit_types ?? []),
  ]

  // Clear a permit type that the newly-selected city doesn't support (e.g.
  // switching a JADU review from San José to Austin, where the HOME
  // amendments abolished the category).
  useEffect(() => {
    if (!activeJurisdiction) return
    if (permitType && !activeJurisdiction.permit_types.some((t) => t.value === permitType)) {
      setPermitType('')
    }
  }, [activeJurisdiction, permitType])

  function addFiles(incoming: FileList | null) {
    if (!incoming) return
    const pdfs = Array.from(incoming).filter(
      (f) => f.type === 'application/pdf' || f.name.endsWith('.pdf'),
    )
    setFiles((prev) => [...prev, ...pdfs].slice(0, MAX_FILES))
  }

  function removeFile(index: number) {
    setFiles((prev) => prev.filter((_, i) => i !== index))
  }

  function handleDragOver(e: DragEvent) {
    e.preventDefault()
    setDragging(true)
  }

  function handleDragLeave(e: DragEvent) {
    e.preventDefault()
    setDragging(false)
  }

  function handleDrop(e: DragEvent) {
    e.preventDefault()
    setDragging(false)
    addFiles(e.dataTransfer.files)
  }

  function handleInputChange(e: ChangeEvent<HTMLInputElement>) {
    addFiles(e.target.files)
    e.target.value = ''
  }

  async function handleSubmit() {
    if (files.length === 0) return
    if (!jurisdiction) {
      setError('Select the jurisdiction you are submitting this permit to.')
      return
    }
    setError('')
    setLoading(true)
    try {
      const result = await reviewsApi.createReview(
        files,
        jurisdiction,
        permitType || undefined,
        address || undefined,
        scanType,
      )
      if (result.checkout_url) {
        window.location.href = result.checkout_url
      } else {
        navigate(`/review/${result.review_id}`)
      }
    } catch (err: unknown) {
      const msg =
        apiErrorMessage(err, 'Failed to submit review. Please try again.')
      setError(msg)
    } finally {
      setLoading(false)
    }
  }

  const selectedTier = SCAN_TIERS.find((t) => t.id === scanType)!
  // Same answer the banner is showing: VerificationBanner refreshes the
  // store on mount, so this is not a second, staler read of it.
  const authedUser = useAuthStore((s) => s.user)
  const needsVerification = Boolean(authedUser && !authedUser.is_verified)

  return (
    <PageWrapper>
      <VerificationBanner />
      <div className="max-w-2xl mx-auto px-4 sm:px-6 py-8">
        <Link
          to="/dashboard"
          className="inline-flex items-center gap-1.5 text-sm text-gray-500 dark:text-zinc-400 hover:text-gray-700 dark:hover:text-zinc-200 transition-colors duration-100 mb-6"
        >
          <ArrowLeft size={14} />
          Back
        </Link>

        <h1 className="text-xl font-semibold text-gray-900 dark:text-gray-50 mb-8">New Review</h1>

        {/* Jurisdiction selector — required, and first, because it determines
            which code stack the packet is reviewed against as well as the
            price. */}
        <div className="mb-8">
          <label
            htmlFor="jurisdiction"
            className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-3"
          >
            Jurisdiction <span className="text-red-500">*</span>
          </label>
          <div className="grid grid-cols-2 gap-3">
            {jurisdictions.map((j) => {
              const selected = jurisdiction === j.slug
              return (
                <button
                  key={j.slug}
                  type="button"
                  onClick={() => setJurisdiction(j.slug)}
                  className={cn(
                    'relative text-left rounded-xl border-2 p-4 transition-all duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500',
                    selected
                      ? 'border-blue-500 bg-blue-50 dark:bg-blue-950/30'
                      : 'border-gray-200 dark:border-zinc-700 hover:border-gray-300 dark:hover:border-zinc-600 bg-white dark:bg-zinc-900',
                  )}
                >
                  <div className="flex items-center gap-2 mb-1">
                    <MapPin
                      size={15}
                      className={selected ? 'text-blue-600 dark:text-blue-400' : 'text-gray-400 dark:text-zinc-500'}
                    />
                    <span className={cn(
                      'text-sm font-semibold',
                      selected ? 'text-blue-700 dark:text-blue-300' : 'text-gray-900 dark:text-gray-50',
                    )}>
                      {j.display_name}
                    </span>
                  </div>
                  <p className="text-xs text-gray-500 dark:text-zinc-400 leading-tight">
                    {j.permit_portal}
                  </p>
                  <p className="text-xs text-gray-400 dark:text-zinc-500 mt-1 tabular-nums">
                    {formatPrice(j.light_scan_cents)} light · {formatPrice(j.deep_scan_cents)} deep
                  </p>
                  {selected && (
                    <span className="absolute top-3 right-3 w-2 h-2 rounded-full bg-blue-500" />
                  )}
                </button>
              )
            })}
          </div>
          {catalogLoading && (
            <p className="mt-2 text-xs text-gray-400 dark:text-zinc-500">Loading jurisdictions…</p>
          )}
          {activeJurisdiction && (
            <p className="mt-3 text-xs text-gray-500 dark:text-zinc-400 leading-relaxed">
              Reviewed against {activeJurisdiction.code_basis}. Utility:{' '}
              {activeJurisdiction.electric_utility}.
            </p>
          )}
          {!catalogLoading && !jurisdiction && (
            <p className="mt-2 text-xs text-amber-600 dark:text-amber-400">
              {/* Counted from the catalogue actually rendered above. It said
                  "the two cities" while four buttons were on screen. */}
              Required — the {jurisdictions.length} cities use different codes, so
              we don&apos;t guess.
            </p>
          )}
        </div>

        {/* Scan tier selector */}
        <div className="mb-8">
          <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-3">
            Scan Type
          </label>
          <div className="grid grid-cols-2 gap-3">
            {SCAN_TIERS.map((tier) => {
              const Icon = tier.icon
              const selected = scanType === tier.id
              return (
                <button
                  key={tier.id}
                  type="button"
                  onClick={() => setScanType(tier.id)}
                  className={cn(
                    'relative text-left rounded-xl border-2 p-4 transition-all duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500',
                    selected
                      ? 'border-blue-500 bg-blue-50 dark:bg-blue-950/30'
                      : 'border-gray-200 dark:border-zinc-700 hover:border-gray-300 dark:hover:border-zinc-600 bg-white dark:bg-zinc-900',
                  )}
                >
                  <div className="flex items-center justify-between mb-2">
                    <Icon
                      size={16}
                      className={selected ? 'text-blue-600 dark:text-blue-400' : 'text-gray-400 dark:text-zinc-500'}
                    />
                    <span className={cn(
                      'text-base font-bold tabular-nums',
                      selected ? 'text-blue-600 dark:text-blue-400' : 'text-gray-900 dark:text-gray-50',
                    )}>
                      {activeJurisdiction
                        ? formatPrice(
                            tier.id === 'deep'
                              ? activeJurisdiction.deep_scan_cents
                              : activeJurisdiction.light_scan_cents,
                          )
                        : tier.price}
                    </span>
                  </div>
                  <p className={cn(
                    'text-sm font-semibold mb-0.5',
                    selected ? 'text-blue-700 dark:text-blue-300' : 'text-gray-900 dark:text-gray-50',
                  )}>
                    {tier.label}
                  </p>
                  <p className="text-xs text-gray-500 dark:text-zinc-400 mb-3">{tier.tagline}</p>
                  <ul className="space-y-1">
                    {tier.features.map((f) => (
                      <li key={f} className="flex items-start gap-1.5">
                        <span className={cn(
                          'mt-0.5 text-xs',
                          selected ? 'text-blue-500 dark:text-blue-400' : 'text-gray-300 dark:text-zinc-600',
                        )}>✓</span>
                        <span className="text-xs text-gray-600 dark:text-zinc-400 leading-tight">{f}</span>
                      </li>
                    ))}
                  </ul>
                  {selected && (
                    <span className="absolute top-3 right-3 w-2 h-2 rounded-full bg-blue-500" />
                  )}
                </button>
              )
            })}
          </div>
        </div>

        {/* Drop zone */}
        <div
          onClick={() => fileInputRef.current?.click()}
          onDragOver={handleDragOver}
          onDragLeave={handleDragLeave}
          onDrop={handleDrop}
          className={cn(
            'relative flex flex-col items-center justify-center rounded-xl border-2 border-dashed px-6 py-12 cursor-pointer transition-all duration-150 select-none',
            dragging
              ? 'border-blue-400 bg-blue-50 dark:bg-blue-950/30 dark:border-blue-500'
              : 'border-gray-200 dark:border-zinc-700 hover:border-gray-300 dark:hover:border-zinc-600 hover:bg-gray-50 dark:hover:bg-zinc-900/60 bg-transparent',
          )}
        >
          <input
            ref={fileInputRef}
            type="file"
            accept={ACCEPT}
            multiple
            className="sr-only"
            onChange={handleInputChange}
          />
          <UploadCloud
            size={32}
            className={cn(
              'mb-3 transition-colors duration-150',
              dragging ? 'text-blue-500 dark:text-blue-400' : 'text-gray-300 dark:text-zinc-600',
            )}
          />
          <p className="text-sm font-medium text-gray-700 dark:text-zinc-300">
            Drop PDF files here or{' '}
            <span className="text-blue-600 dark:text-blue-400">click to browse</span>
          </p>
          <p className="text-xs text-gray-400 dark:text-zinc-500 mt-1">
            PDF only — up to {MAX_FILES} files
          </p>
        </div>

        {/* File list */}
        {files.length > 0 && (
          <ul className="mt-4 space-y-2">
            {files.map((file, i) => (
              <li
                key={`${file.name}-${i}`}
                className="flex items-center gap-3 px-3 py-2.5 rounded-lg bg-white dark:bg-zinc-900 border border-gray-100 dark:border-zinc-800"
              >
                <FileText size={16} className="text-gray-400 dark:text-zinc-500 shrink-0" />
                <div className="flex-1 min-w-0">
                  <p className="text-sm font-medium text-gray-900 dark:text-gray-50 truncate">{file.name}</p>
                  <p className="text-xs text-gray-400 dark:text-zinc-500">{formatFileSize(file.size)}</p>
                </div>
                <button
                  type="button"
                  onClick={(e) => { e.stopPropagation(); removeFile(i) }}
                  className="flex-shrink-0 p-1 rounded-md text-gray-400 dark:text-zinc-500 hover:text-gray-600 dark:hover:text-zinc-300 hover:bg-gray-100 dark:hover:bg-zinc-800 transition-colors duration-100"
                  aria-label="Remove file"
                >
                  <X size={14} />
                </button>
              </li>
            ))}
          </ul>
        )}

        {/* Optional fields */}
        <div className="mt-6 space-y-4">
          <div>
            <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">
              Permit Type
            </label>
            <select
              value={permitType}
              onChange={(e) => setPermitType(e.target.value)}
              disabled={!activeJurisdiction}
              className={cn(
                'h-9 w-full rounded-lg border border-gray-200 dark:border-zinc-700 bg-white dark:bg-zinc-900 px-3 text-sm',
                'text-gray-900 dark:text-gray-50 transition-colors duration-100',
                'focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent',
                'hover:border-gray-300 dark:hover:border-zinc-600',
                'disabled:opacity-50 disabled:cursor-not-allowed',
              )}
            >
              {permitTypeOptions.map((t) => (
                <option key={t.value} value={t.value}>{t.label}</option>
              ))}
            </select>
            <p className="text-xs text-gray-400 dark:text-zinc-500 mt-1">
              {activeJurisdiction
                ? 'Leave as auto-detect to let the AI classify the permit type. Options reflect what this jurisdiction permits.'
                : 'Select a jurisdiction first — the available permit types differ by city.'}
            </p>
          </div>

          <Input
            label="Address"
            type="text"
            placeholder="123 Main St, City, CA 90210"
            value={address}
            onChange={(e) => setAddress(e.target.value)}
            hint="Optional — helps with zoning and validation context."
          />
        </div>

        {error && (
          <p className="mt-4 text-sm text-red-600 dark:text-red-400">{error}</p>
        )}

        {needsVerification && (
          <p className="mt-6 text-sm text-amber-700 dark:text-amber-400">
            Confirm your email before running a scan — your first one is free
            once you do. The link is in your inbox; the banner at the top of
            this page can resend it. Everything you have filled in here stays
            put.
          </p>
        )}

        <div className="mt-8 flex items-center justify-between">
          <p className="text-xs text-gray-400 dark:text-zinc-500">
            {/* `selectedTier.price` is the STATIC constant — San José's rate.
                The tier card 140 lines above already reads the live catalogue,
                so this line sat directly beneath a card saying $5 and told an
                Austin buyer $10, as the last thing read before submitting.
                Missed in the 2026-09-04 sweep precisely because the card was
                checked, found correct, and the file marked done. */}
            {selectedTier.label} ·{' '}
            {activeJurisdiction
              ? formatPrice(
                  scanType === 'deep'
                    ? activeJurisdiction.deep_scan_cents
                    : activeJurisdiction.light_scan_cents,
                )
              : selectedTier.price}{' '}
            one-time
          </p>
          {/* Refuse BEFORE the work, not after it.
              The server rejects an unverified scan, but the only sign of that
              used to be a red line appearing under the button once it had been
              clicked — after choosing a city, choosing a tier, uploading a PDF
              and filling the form. The button stayed enabled, so it could be
              clicked again to no effect. Saying it here costs nothing and the
              resend link is where the refusal is. */}
          <Button
            onClick={handleSubmit}
            disabled={files.length === 0 || needsVerification}
            loading={loading}
            size="md"
            title={needsVerification ? 'Confirm your email first' : undefined}
          >
            {loading ? 'Submitting...' : `Start ${selectedTier.label}`}
          </Button>
        </div>
      </div>
    </PageWrapper>
  )
}
