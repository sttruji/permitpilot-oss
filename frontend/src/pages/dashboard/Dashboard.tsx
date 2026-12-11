import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { motion } from 'framer-motion'
import { ChevronRight, Plus, ScanLine, Wand2 } from 'lucide-react'
import { reviewsApi } from '../../api/reviews'
import { builderApi } from '../../api/builder'
import { useAuthStore } from '../../store/auth'
import PageWrapper from '../../components/layout/PageWrapper'
import Button from '../../components/ui/Button'
import { StatusBadge } from '../../components/ui/Badge'
import { ReviewRowSkeleton } from '../../components/ui/Skeleton'
import VerificationBanner from '../../components/ui/VerificationBanner'
import { formatDate, scoreColor } from '../../lib/utils'
import type { CityResult, Review } from '../../types'

const listVariants = {
  hidden: {},
  visible: {
    transition: {
      staggerChildren: 0.05,
    },
  },
}

const itemVariants = {
  hidden: { opacity: 0, y: 8 },
  visible: { opacity: 1, y: 0, transition: { duration: 0.2 } },
}

/**
 * The banner at the top of a section card: icon, title, blurb, one action.
 *
 * Shared so the two halves of the dashboard are visibly the same KIND of
 * thing. The page grew a builder section with a header and left reviews as a
 * bare list under the page title, which read as "reviews are the page and the
 * builder is a widget on it" — when they are two equal ways to use the
 * product. Divergence here would say that again in a different way every time
 * one side was edited.
 */
function SectionHeader({
  icon,
  title,
  description,
  action,
}: {
  icon: React.ReactNode
  title: string
  description: string
  action: React.ReactNode
}) {
  return (
    <div className="px-5 py-4 flex flex-col sm:flex-row sm:items-center gap-4">
      <div className="inline-flex items-center justify-center w-10 h-10 shrink-0 rounded-lg bg-blue-50 dark:bg-blue-950/40">
        {icon}
      </div>
      <div className="min-w-0 flex-1">
        <h2 className="text-sm font-medium text-gray-900 dark:text-gray-50">{title}</h2>
        <p className="text-[13px] text-gray-500 dark:text-zinc-400 mt-0.5">
          {description}
        </p>
      </div>
      <div className="shrink-0">{action}</div>
    </div>
  )
}

const SECTION_CARD =
  'rounded-xl border border-gray-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 overflow-hidden'

/**
 * The second way in: build a packet instead of scanning one.
 *
 * The dashboard has only ever offered "upload a plan set", which asks the user
 * to already have one. The builder is for the other half — somebody who has a
 * project and no drawings yet — and until now it was reachable only by typing
 * /builder into the address bar.
 *
 * `/builder/options` doubles as the feature probe. It is the same call the
 * selector makes, and it 404s when the backend runs without
 * ENABLE_PERMIT_BUILDER, so a flag-off deployment renders nothing here rather
 * than advertising a page that would fail on arrival. `retry: false` keeps
 * that from being three round trips.
 */
function BuilderEntry({ defaultJurisdiction }: { defaultJurisdiction?: string | null }) {
  const { data: options } = useQuery({
    queryKey: ['builder-options'],
    queryFn: () => builderApi.options(),
    retry: false,
    staleTime: 5 * 60 * 1000,
  })

  // Only fetched once the builder is known to be available, so a flag-off
  // deployment makes one failing request rather than two.
  const { data: projects } = useQuery({
    queryKey: ['builder-projects'],
    queryFn: () => builderApi.list(),
    retry: false,
    enabled: Boolean(options && options.length > 0),
  })
  const [expanded, setExpanded] = useState(false)

  if (!options || options.length === 0) return null

  // Carry the city so the selector opens on it. Deliberately NOT the permit
  // type: the type decides what the packet contains and varies job to job, so
  // it is the one choice that stays explicit.
  const target = defaultJurisdiction
    ? `/builder?jurisdiction=${encodeURIComponent(defaultJurisdiction)}`
    : '/builder'

  const cities = options.map((o) => o.label).join(', ')
  const saved = projects ?? []
  // This card sits ABOVE the reviews list, so an uncapped list buries the
  // thing the page is named after — 50 projects measured 3,729px, about five
  // screens. Five is enough to recognise the one you were working on, which
  // is what "resume" actually needs.
  const COLLAPSED = 5
  const visible = expanded ? saved : saved.slice(0, COLLAPSED)
  const hidden = saved.length - visible.length

  return (
    <div className={SECTION_CARD}>
      <SectionHeader
        icon={<Wand2 size={18} className="text-blue-600 dark:text-blue-400" />}
        title="Permit projects"
        description={
          saved.length > 0
            ? 'Pick up where you left off, or start another.'
            : `No plan set yet? Answer questions about your project and the builder assembles the document list your city actually asks for, then drafts what it can. Covers ${cities}.`
        }
        action={
          <Link to={target}>
            <Button variant="secondary" size="sm">
              <Plus size={14} />
              New project
            </Button>
          </Link>
        }
      />

      {saved.length > 0 && (
        <div className="border-t border-gray-200 dark:border-zinc-800">
          {visible.map((p) => (
            <Link
              key={p.id}
              to={`/builder?project=${p.id}`}
              className="flex items-center gap-3 px-5 py-3 border-b last:border-b-0 border-gray-100 dark:border-zinc-800/60 hover:bg-gray-50 dark:hover:bg-zinc-800/40 transition-colors"
            >
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <span className="text-[13px] font-medium text-gray-900 dark:text-gray-100 truncate">
                    {p.display_name}
                  </span>
                  {/* An invited engineer sees the owner's project in this
                      list too. Saying so is the difference between "why is
                      this here" and "this is the one I was invited to". */}
                  {!p.owned && (
                    <span className="shrink-0 px-1.5 py-0.5 rounded text-[10px] font-medium bg-gray-100 dark:bg-zinc-800 text-gray-500 dark:text-zinc-400">
                      Shared with you
                    </span>
                  )}
                </div>
                <p className="text-[11px] text-gray-500 dark:text-zinc-500 mt-0.5 truncate">
                  {p.jurisdiction_label} · {p.permit_type_label} · updated{' '}
                  {formatDate(p.updated_at)}
                </p>
              </div>
              {/* Null total means the checklist could not be resolved. Showing
                  "0 of 0" there would report a missing denominator as though
                  it were an answer about a possibly-finished packet. */}
              <span className="shrink-0 text-[11px] text-gray-400 dark:text-zinc-500">
                {p.documents_total === null
                  ? '—'
                  : `${p.documents_ready}/${p.documents_total} docs`}
              </span>
              <ChevronRight size={14} className="shrink-0 text-gray-300 dark:text-zinc-600" />
            </Link>
          ))}
          {(hidden > 0 || expanded) && (
            <button
              onClick={() => setExpanded(!expanded)}
              className="w-full px-5 py-2.5 text-left text-[12px] text-gray-500 dark:text-zinc-400 hover:text-gray-900 dark:hover:text-gray-100 hover:bg-gray-50 dark:hover:bg-zinc-800/40 transition-colors"
            >
              {expanded ? 'Show fewer' : `Show all ${saved.length} projects`}
            </button>
          )}
        </div>
      )}
    </div>
  )
}

function OutcomeBadge({ cityResult }: { cityResult: CityResult | null | undefined }) {
  if (!cityResult) return null
  const config: Record<CityResult, { label: string; className: string }> = {
    accepted: {
      label: 'Accepted',
      className: 'bg-green-100 dark:bg-green-950/50 text-green-700 dark:text-green-400',
    },
    corrections_required: {
      label: 'Corrections',
      className: 'bg-red-100 dark:bg-red-950/50 text-red-700 dark:text-red-400',
    },
    pending: {
      label: 'Pending',
      className: 'bg-gray-100 dark:bg-zinc-800 text-gray-600 dark:text-zinc-400',
    },
    rejected: {
      label: 'Rejected',
      className: 'bg-red-100 dark:bg-red-950/50 text-red-700 dark:text-red-400',
    },
  }
  const { label, className } = config[cityResult]
  return (
    <span className={`text-xs font-medium px-2 py-0.5 rounded-full ${className}`}>
      {label}
    </span>
  )
}

function ReviewRow({ review }: { review: Review }) {
  const score = review.scores?.readiness_score

  return (
    <motion.div variants={itemVariants}>
      <Link
        to={`/review/${review.review_id}`}
        className="flex items-center justify-between px-4 py-4 hover:bg-gray-50 dark:hover:bg-zinc-800/60 transition-colors duration-100 cursor-pointer group border-b border-gray-100 dark:border-zinc-800 last:border-0"
      >
        <div className="flex-1 min-w-0">
          <p className="text-sm font-medium text-gray-900 dark:text-gray-50 truncate">
            {review.address || 'No address provided'}
          </p>
          <div className="flex items-center gap-2 mt-0.5">
            <span className="text-xs text-gray-500 dark:text-zinc-400">
              {review.permit_type || 'Auto-detect'}
            </span>
            <span className="text-gray-300 dark:text-zinc-700 text-xs">·</span>
            <span className="text-xs text-gray-400 dark:text-zinc-500">
              {formatDate(review.created_at)}
            </span>
          </div>
        </div>
        <div className="flex items-center gap-3 ml-4 shrink-0">
          {score !== undefined && (
            <span className={`text-sm font-semibold tabular-nums ${scoreColor(score, review.scores?.readiness_label)}`}>
              {score}
            </span>
          )}
          <StatusBadge status={review.status} />
          <OutcomeBadge cityResult={review.city_result} />
          <ChevronRight
            size={16}
            className="text-gray-300 dark:text-zinc-600 group-hover:text-gray-500 dark:group-hover:text-zinc-400 transition-colors duration-100"
          />
        </div>
      </Link>
    </motion.div>
  )
}

export default function Dashboard() {
  const user = useAuthStore((s) => s.user)

  const { data: reviews, isLoading, isError } = useQuery({
    queryKey: ['reviews'],
    queryFn: reviewsApi.listReviews,
    refetchOnMount: 'always',
  })

  // Same query key as BuilderEntry's, so react-query serves both from one
  // request. Asked here as well because the PARENT owns two things that must
  // disappear with the builder — the top-level "New project" button and the
  // divider between the sections. A divider whose section above it rendered
  // null is a rule floating under the page title.
  const { data: builderOptions } = useQuery({
    queryKey: ['builder-options'],
    queryFn: () => builderApi.options(),
    retry: false,
    staleTime: 5 * 60 * 1000,
  })
  const builderAvailable = Boolean(builderOptions && builderOptions.length > 0)

  const newProjectTarget = user?.default_jurisdiction
    ? `/builder?jurisdiction=${encodeURIComponent(user.default_jurisdiction)}`
    : '/builder'

  const isEmpty = !isLoading && !isError && reviews?.length === 0

  // Matches the projects list. Five is enough to recognise recent work; the
  // rest is one click away rather than an unbounded scroll.
  const [reviewsExpanded, setReviewsExpanded] = useState(false)
  const visibleReviews = reviewsExpanded ? (reviews ?? []) : (reviews ?? []).slice(0, 5)
  const hiddenReviews = (reviews?.length ?? 0) - visibleReviews.length

  return (
    <PageWrapper>
      <VerificationBanner />
      <div className="max-w-5xl mx-auto px-4 sm:px-6 py-8">
        {/* The page is not "Reviews" any more. It was named after one of the
            two things you can do here, which made the other one look like a
            widget bolted onto it. Both top-level actions live here; each
            section repeats its own below, where it is in context. */}
        <div className="flex items-start justify-between gap-4 mb-7">
          <div>
            <h1 className="text-xl font-semibold text-gray-900 dark:text-gray-50">
              Dashboard
            </h1>
            {user?.name && (
              <p className="text-sm text-gray-500 dark:text-zinc-400 mt-0.5">
                Welcome back, {user.name.split(' ')[0]}
              </p>
            )}
          </div>
          <div className="flex items-center gap-2 shrink-0">
            {builderAvailable && (
              <Link to={newProjectTarget}>
                <Button variant="secondary" size="sm">
                  <Plus size={14} />
                  New project
                </Button>
              </Link>
            )}
            <Link to="/review/new">
              <Button size="sm">
                <Plus size={14} />
                New review
              </Button>
            </Link>
          </div>
        </div>

        {builderAvailable && (
          <>
            <BuilderEntry defaultJurisdiction={user?.default_jurisdiction} />
            {/* The divide the two halves needed. They are different jobs —
                build a packet, or check one you already have — and running the
                lists together made the second read as a continuation of the
                first. Inside the guard: with no builder there is nothing above
                it to divide from. */}
            <div className="h-px bg-gray-200 dark:bg-zinc-800 my-8" />
          </>
        )}

        <div className={SECTION_CARD}>
          <SectionHeader
            icon={<ScanLine size={18} className="text-blue-600 dark:text-blue-400" />}
            title="Reviews"
            description={
              reviews && reviews.length > 0
                ? 'Packets you have had checked against your city’s checklist.'
                : 'Upload a permit packet and get it checked before the city sees it.'
            }
            action={
              <Link to="/review/new">
                <Button variant="secondary" size="sm">
                  <Plus size={14} />
                  New review
                </Button>
              </Link>
            }
          />

          {isLoading && (
            <div className="border-t border-gray-200 dark:border-zinc-800">
              {Array.from({ length: 4 }).map((_, i) => (
                <ReviewRowSkeleton key={i} />
              ))}
            </div>
          )}

          {isError && (
            <div className="border-t border-gray-200 dark:border-zinc-800 text-center py-10">
              <p className="text-sm text-red-600 dark:text-red-400">
                Failed to load reviews. Please try again.
              </p>
            </div>
          )}

          {isEmpty && (
            <div className="border-t border-gray-200 dark:border-zinc-800 text-center py-12 px-5">
              <p className="text-sm text-gray-500 dark:text-zinc-400 mb-5">
                No reviews yet. Upload a permit packet to start a review.
              </p>
              <div className="flex flex-col sm:flex-row items-center justify-center gap-3">
                <Link to="/review/new">
                  <Button>
                    <Plus size={14} />
                    New review
                  </Button>
                </Link>
              </div>
            </div>
          )}

          {reviews && reviews.length > 0 && (
            <>
              <motion.div
                variants={listVariants}
                initial="hidden"
                animate="visible"
                className="border-t border-gray-200 dark:border-zinc-800"
              >
                {visibleReviews.map((review) => (
                  <ReviewRow key={review.review_id} review={review} />
                ))}
              </motion.div>
              {/* Same collapse as the projects list. This side rendered every
                  review with no cap, so the two halves disagreed about what a
                  long list does — and the reviews half had no way to say how
                  many there were without scrolling to the end of them. */}
              {(hiddenReviews > 0 || reviewsExpanded) && (
                <button
                  onClick={() => setReviewsExpanded(!reviewsExpanded)}
                  className="w-full px-5 py-2.5 text-left text-[12px] text-gray-500 dark:text-zinc-400 border-t border-gray-100 dark:border-zinc-800/60 hover:text-gray-900 dark:hover:text-gray-100 hover:bg-gray-50 dark:hover:bg-zinc-800/40 transition-colors"
                >
                  {reviewsExpanded
                    ? 'Show fewer'
                    : `Show all ${reviews.length} reviews`}
                </button>
              )}
            </>
          )}
        </div>
      </div>
    </PageWrapper>
  )
}
