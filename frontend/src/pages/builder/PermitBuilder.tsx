import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { scoreColor } from '../../lib/utils'
import { BetaBadge } from '../../components/ui/Badge'
import Modal from '../../components/ui/Modal'
import {
  AlertTriangle,
  Check,
  FileText,
  HelpCircle,
  Loader2,
  Send,
  Share2,
  ChevronLeft,
  ChevronRight,
  Pencil,
  ScanLine,
  Trash2,
  Upload,
  UserPlus,
  X,
} from 'lucide-react'
import {
  builderApi,
  isNotDraftable,
  type BuilderDraft,
  type BuilderEnvelope,
  type BuilderJurisdictionOption,
  type BuilderProject,
  type BuilderProjectSummary,
  type BuilderSlot,
  type BuilderTrigger,
  type DraftCapability,
  type EnvelopeCheck,
  type HandoffResult,
  type Producer,
  type ProjectShare,
  type SharesResult,
  type ProjectScan,
  type ReviewReadiness,
  type SlotAssignment,
  packetApi,
  shareApi,
} from '../../api/builder'
import { authApi } from '../../api/auth'

// AI-assisted permit builder — EXPERIMENTAL, dev-only.
//
// Two panes: the chat on the left, the live state of the packet on the right.
// The split exists because the reply text reports only what CHANGED this turn
// — a chat that re-reads the whole project every turn is unreadable by turn
// four — and the panel carries the full picture at all times.

const NBSP = ' '

function fmt(n: number): string {
  return n.toLocaleString('en-US', { maximumFractionDigits: 0 })
}

/** Renders the small subset of markdown the backend actually emits. */
function RichText({ text }: { text: string }) {
  return (
    <>
      {text.split('\n').map((line, i) => {
        const bulleted = line.trimStart().startsWith('- ')
        const body = bulleted ? line.trimStart().slice(2) : line
        const parts = body.split(/(\*\*[^*]+\*\*|`[^`]+`)/g)
        return (
          <div
            key={i}
            className={bulleted ? 'pl-4 -indent-2' : undefined}
            style={line.trim() === '' ? { height: '0.6em' } : undefined}
          >
            {bulleted ? `•${NBSP}` : null}
            {parts.map((part, j) => {
              if (part.startsWith('**') && part.endsWith('**')) {
                return (
                  <strong key={j} className="font-semibold">
                    {part.slice(2, -2)}
                  </strong>
                )
              }
              if (part.startsWith('`') && part.endsWith('`')) {
                return (
                  <code
                    key={j}
                    className="px-1 py-0.5 rounded bg-gray-100 dark:bg-zinc-800 text-[0.9em]"
                  >
                    {part.slice(1, -1)}
                  </code>
                )
              }
              return <span key={j}>{part}</span>
            })}
          </div>
        )
      })}
    </>
  )
}

function TriggerRow({ trigger }: { trigger: BuilderTrigger }) {
  const tone =
    trigger.status === 'triggered'
      ? 'text-amber-700 dark:text-amber-400'
      : trigger.status === 'unknown'
        ? 'text-gray-400 dark:text-zinc-500'
        : 'text-gray-400 dark:text-zinc-600'

  const Icon =
    trigger.status === 'triggered'
      ? AlertTriangle
      : trigger.status === 'unknown'
        ? HelpCircle
        : Check

  return (
    <div className="flex items-start gap-2 py-1.5" title={trigger.reason}>
      <Icon size={14} className={`shrink-0 mt-0.5 ${tone}`} />
      <div className="min-w-0">
        <div
          className={`text-xs leading-snug ${
            trigger.status === 'triggered'
              ? 'font-medium text-gray-900 dark:text-gray-100'
              : 'text-gray-500 dark:text-zinc-400'
          }`}
        >
          {trigger.name}
        </div>
        {trigger.status === 'unknown' && (
          <div className="text-[11px] text-gray-400 dark:text-zinc-500">
            not yet determined
          </div>
        )}
      </div>
    </div>
  )
}

function EnvelopeRow({ check }: { check: EnvelopeCheck }) {
  // A null `passes` is deliberately styled as neutral-grey rather than green.
  // An unevaluated limit is not a limit that was met.
  if (check.passes === null) {
    return (
      <div className="flex items-baseline justify-between gap-3 py-1">
        <span className="text-xs text-gray-400 dark:text-zinc-500">{check.name}</span>
        <span className="text-[11px] text-gray-400 dark:text-zinc-500 text-right">
          {check.note}
        </span>
      </div>
    )
  }
  return (
    <div className="py-1">
      <div className="flex items-baseline justify-between gap-3">
        <span className="text-xs text-gray-700 dark:text-zinc-300">{check.name}</span>
        <span
          className={`text-xs tabular-nums ${
            check.passes
              ? 'text-gray-600 dark:text-zinc-400'
              : 'text-red-600 dark:text-red-400 font-semibold'
          }`}
        >
          {fmt(check.proposed)} / {fmt(check.limit)}
        </span>
      </div>
      <div className="mt-1 h-1 rounded-full bg-gray-100 dark:bg-zinc-800 overflow-hidden">
        <div
          className={`h-full rounded-full ${
            check.passes ? 'bg-emerald-500' : 'bg-red-500'
          }`}
          style={{
            width: `${Math.min(100, (check.proposed / Math.max(check.limit, 1)) * 100)}%`,
          }}
        />
      </div>
      {!check.passes && (
        <div className="text-[11px] text-red-600 dark:text-red-400 mt-0.5">
          over by {fmt(Math.abs(check.headroom))} {check.unit}
        </div>
      )}
    </div>
  )
}

/**
 * The lot, drawn to area — coverage and impervious nested inside it.
 *
 * Why this and not a site plan. The only geometry we honestly have is three
 * AREAS: lot, building footprint, impervious surface. We do not know the lot's
 * shape, where the house sits on it, or any setback the user has not stated —
 * so a site plan would be inventing the very dimensions this package refuses to
 * invent, and a drawing is far more persuasive than a table, which makes a
 * wrong drawing worse than a wrong number.
 *
 * Areas we can draw truthfully. Rendering them as nested proportional squares
 * turns "3,000 of 3,332 sq ft" — a pair of numbers you compare arithmetically —
 * into a visible margin you read at a glance. The lot is drawn as a square
 * because its real proportions are unknown; that is a deliberate abstraction,
 * not a guess, and the caption says so.
 */
function LotDiagram({ envelope }: { envelope: BuilderEnvelope }) {
  const lot = envelope.lot_area_sqft
  if (!lot || envelope.blocked) return null

  const coverage = envelope.checks.find((c) => c.name === 'Building coverage')
  const impervious = envelope.checks.find((c) => c.name === 'Impervious cover')
  // Nothing measured means nothing to draw. An empty frame implying a surveyed
  // lot would be worse than no picture.
  if (!coverage?.passes && coverage?.passes !== false) return null

  const SIDE = 132
  // Area-proportional: a region covering 40% of the lot gets 40% of the square,
  // so side = sqrt(fraction). Scaling the side by the fraction directly would
  // understate every region badly.
  const side = (v: number) => SIDE * Math.sqrt(Math.min(1, Math.max(0, v / lot)))

  const impSide = impervious && impervious.passes !== null ? side(impervious.proposed) : 0
  const impLimit = impervious && impervious.passes !== null ? side(impervious.limit) : 0
  const covSide = side(coverage.proposed)

  return (
    <div className="flex items-start gap-4 py-2">
      <svg width={SIDE + 2} height={SIDE + 2} className="shrink-0" role="img"
           aria-label={`Lot ${fmt(lot)} square feet with building coverage and impervious cover drawn to area`}>
        {/* The lot */}
        <rect x={1} y={1} width={SIDE} height={SIDE} rx={2}
              className="fill-gray-50 dark:fill-zinc-900"
              stroke="currentColor" strokeWidth={1.2}
              style={{ color: 'rgb(113 113 122)' }} />
        {/* The impervious LIMIT, dashed — the line you are trying not to cross.
            Only ONE limit is drawn. A matching rect for the building-coverage
            limit was tried and removed: at 2,962 against 3,000 sq ft of
            impervious it landed on the amber square and the two read as a
            single thick border, which is a numerical coincidence rather than
            anything true about the lot. Both headrooms still appear in the key
            as numbers, which is where a near-tie is legible and a drawing is
            not. */}
        {impLimit > 0 && (
          <rect x={1} y={SIDE + 1 - impLimit} width={impLimit} height={impLimit}
                fill="none" strokeDasharray="3 2" strokeWidth={1}
                style={{ color: 'rgb(217 119 6)' }} stroke="currentColor" />
        )}
        {/* Impervious proposed */}
        {impSide > 0 && (
          <rect x={1} y={SIDE + 1 - impSide} width={impSide} height={impSide}
                className={impervious!.passes
                  ? 'fill-amber-400/25 stroke-amber-500'
                  : 'fill-red-500/30 stroke-red-500'}
                strokeWidth={1.2} />
        )}
        {/* Building footprint, drawn last so it reads as sitting on top */}
        <rect x={1} y={SIDE + 1 - covSide} width={covSide} height={covSide}
              className={coverage.passes
                ? 'fill-blue-500/35 stroke-blue-500'
                : 'fill-red-500/40 stroke-red-500'}
              strokeWidth={1.2} />
      </svg>

      <div className="min-w-0 flex-1 space-y-1.5">
        <div className="text-[11px] text-gray-500 dark:text-zinc-400">
          Lot {fmt(lot)} sq ft
        </div>
        <LotKey swatch="bg-blue-500/50 border-blue-500" label="Building"
                value={coverage.proposed} limit={coverage.limit} lot={lot}
                over={coverage.passes === false} />
        {impervious && impervious.passes !== null && (
          <LotKey swatch="bg-amber-400/40 border-amber-500" label="Impervious"
                  value={impervious.proposed} limit={impervious.limit} lot={lot}
                  over={impervious.passes === false} />
        )}
        <p className="text-[10px] text-gray-400 dark:text-zinc-500 leading-snug pt-0.5">
          Dashed line is the impervious limit. Areas are to scale; lot shape and
          building position are not — those come from your survey.
        </p>
      </div>
    </div>
  )
}

function LotKey({
  swatch, label, value, limit, lot, over,
}: {
  swatch: string
  label: string
  value: number
  limit: number
  lot: number
  over: boolean
}) {
  const headroom = limit - value
  return (
    <div className="flex items-baseline gap-2 text-[11px]">
      <span className={`inline-block w-2.5 h-2.5 rounded-sm border shrink-0 ${swatch}`} />
      <span className="text-gray-700 dark:text-zinc-300">{label}</span>
      <span className="text-gray-500 dark:text-zinc-400 tabular-nums">
        {((value / lot) * 100).toFixed(0)}%
      </span>
      <span
        className={`ml-auto tabular-nums shrink-0 ${
          over
            ? 'text-red-600 dark:text-red-400 font-semibold'
            : 'text-gray-400 dark:text-zinc-500'
        }`}
      >
        {over
          ? `over by ${fmt(Math.abs(headroom))}`
          : `${fmt(headroom)} to spare`}
      </span>
    </div>
  )
}

const PRODUCER_LABEL: Record<Producer, string> = {
  builder: 'we draft this',
  designer: 'designer',
  engineer: 'engineer',
  surveyor: 'surveyor',
  arborist: 'arborist',
  trade: 'trade',
  applicant: 'you',
  authority: 'city',
}

function SlotRow({
  slot,
  capability,
  onDraft,
  onShowProducer,
  drafting,
  assignment,
  onAssign,
  canAssign,
  onUpload,
  canDeliver,
  canDraft,
}: {
  slot: BuilderSlot
  capability?: DraftCapability
  onDraft: (slotId: string) => void
  onShowProducer: (capability: DraftCapability) => void
  drafting: boolean
  assignment?: SlotAssignment
  onAssign: (slotId: string, current?: SlotAssignment) => void
  canAssign: boolean
  onUpload: (slotId: string) => void
  canDeliver: boolean
  /**
   * May this person actually produce a draft?
   *
   * The chip was rendered from `capability.draftable` alone, which describes
   * the SHEET — whether we are willing to draft it at all — and says nothing
   * about who is looking. A viewer saw five live `draft` buttons and got a 403
   * from the API on click. The backend was right; the button should not have
   * been there. A viewer still sees the producer chip, because "an engineer
   * seals this" is information rather than an action.
   */
  canDraft: boolean
}) {
  const filled = slot.state === 'provided' || slot.state === 'confirmed'
  const drafted = slot.state === 'drafted'
  const na = slot.applicability === 'not_required'
  // A draft somebody has already put their name to.
  //
  // An accepted SCHEMATIC stays in the drafted state on purpose — it does not
  // satisfy the requirement — so the row kept offering "review", and clicking
  // it re-drafted a slot whose draft is ACCEPTED. `save_draft` refuses that,
  // correctly, and the user got a 409 for pressing a button the page offered.
  //
  // This read the RATIONALE for the words "accepted by" — prose as an
  // interface. It worked here and the next-action card, which never learned
  // the trick, went on telling people to accept a sheet they had accepted.
  // `accepted_by` is now a field, so there is one answer and both read it.
  const accepted = Boolean(slot.accepted_by)
  const unresolved = slot.applicability === 'unresolved'

  return (
    // `data-focus-scope`: where to put focus back when a dialog opened from
    // this row closes and its trigger no longer exists. Drafting replaces the
    // "draft" button with a "review" one, so the element that opened the
    // dialog is genuinely gone by the time it closes — see Modal.
    <div
      className="flex items-start gap-2 py-1.5"
      title={slot.description}
      data-focus-scope={slot.id}
    >
      <span className="shrink-0 mt-0.5">
        {filled ? (
          <Check size={13} className="text-emerald-600 dark:text-emerald-500" />
        ) : na ? (
          <X size={13} className="text-gray-300 dark:text-zinc-700" />
        ) : drafted ? (
          <FileText size={13} className="text-blue-600 dark:text-blue-400" />
        ) : unresolved ? (
          <HelpCircle size={13} className="text-gray-400 dark:text-zinc-500" />
        ) : (
          <span className="block w-[13px] h-[13px] rounded-sm border border-gray-300 dark:border-zinc-600" />
        )}
      </span>
      <div className="min-w-0 flex-1">
        <div
          className={`text-xs leading-snug ${
            na
              ? 'text-gray-300 dark:text-zinc-700 line-through'
              : unresolved
                ? 'text-gray-400 dark:text-zinc-500'
                : 'text-gray-800 dark:text-zinc-200'
          }`}
        >
          {slot.name}
        </div>
        {/* A drafted sheet says so loudly. It is NOT part of the packet until
            somebody accepts it by name, and a row that looked the same as a
            finished one would quietly undo the entire gate. */}
        {drafted && !accepted && (
          <div className="text-[11px] text-blue-600 dark:text-blue-400 font-medium">
            drafted — needs your review
          </div>
        )}
        {/* An accepted SCHEMATIC stays in the drafted state on purpose — it is
            a base to redline and does not satisfy the requirement — but it has
            been reviewed, and telling somebody to review it again is wrong.
            Two different facts: reviewed, and not sufficient. */}
        {/* The reason comes from the backend, per slot. This said "the filed
            sheet still comes from a survey" on every unsatisfying draft — true
            of the schematic site plan it was written for, and shown verbatim
            on a New York PW3, where no survey and no designer are involved. */}
        {slot.accepted_but_unsatisfying && (
          <div className="text-[11px] text-amber-700 dark:text-amber-500">
            {slot.rationale || 'accepted — the filed version still comes from a professional'}
          </div>
        )}
        {filled && slot.accepted_by && (
          <div className="text-[11px] text-emerald-700 dark:text-emerald-500">
            accepted by {slot.accepted_by}
          </div>
        )}
        {unresolved && slot.rationale && !drafted && (
          <div className="text-[11px] text-gray-400 dark:text-zinc-500">
            depends on your scope
          </div>
        )}
        {assignment && !filled && (
          <button
            onClick={() => canAssign && onAssign(slot.id, assignment)}
            disabled={!canAssign}
            className="text-[11px] text-emerald-700 dark:text-emerald-500 hover:underline disabled:no-underline disabled:cursor-default text-left"
            title={assignment.note || undefined}
          >
            → {assignment.assignee_email}
          </button>
        )}
      </div>

      {/* Uploading the document IS marking it done, so there is one control
          rather than an upload plus a tick box that could disagree. */}
      {!na && !filled && canDeliver && (
        <button
          onClick={() => onUpload(slot.id)}
          className="shrink-0 text-gray-400 hover:text-emerald-700 transition-colors"
          title="Upload the finished document"
        >
          <Upload size={13} />
        </button>
      )}
      {/* Assigning is only offered on sheets somebody else produces. Putting
          an "assign" control on a slot the builder drafts would invite the
          owner to hand out work that is already done. */}
      {!na && !filled && canAssign && capability && !capability.draftable && !assignment && (
        <button
          onClick={() => onAssign(slot.id)}
          className="shrink-0 text-[10px] px-1.5 py-0.5 rounded border border-dashed border-gray-300 dark:border-zinc-700 text-gray-400 dark:text-zinc-500 hover:text-emerald-700 hover:border-emerald-400 transition-colors"
          title="Assign this to someone"
        >
          assign
        </button>
      )}
      {!na && !filled && !accepted && capability && (
        capability.draftable && canDraft ? (
          <button
            onClick={() => onDraft(slot.id)}
            disabled={drafting}
            className="shrink-0 text-[10px] font-medium px-1.5 py-0.5 rounded border border-blue-300 dark:border-blue-800 text-blue-700 dark:text-blue-400 hover:bg-blue-50 dark:hover:bg-blue-950/40 disabled:opacity-40 transition-colors"
          >
            {drafted ? 'review' : 'draft'}
          </button>
        ) : (
          <button
            onClick={() => onShowProducer(capability)}
            className="shrink-0 text-[10px] px-1.5 py-0.5 rounded border border-gray-200 dark:border-zinc-700 text-gray-500 dark:text-zinc-400 hover:bg-gray-50 dark:hover:bg-zinc-900 transition-colors"
            title="Who produces this, and what they need from you"
          >
            {PRODUCER_LABEL[capability.producer]}
            {capability.requires_seal && ' · seal'}
          </button>
        )
      )}

      {slot.severity === 'critical' && !na && !capability && (
        <span className="shrink-0 text-[10px] uppercase tracking-wide text-red-600/70 dark:text-red-400/70">
          critical
        </span>
      )}
    </div>
  )
}

/** What an outside party produces, and what they need from you. */
function ProducerCard({
  capability,
  onClose,
}: {
  capability: DraftCapability
  onClose: () => void
}) {
  return (
    <Modal onClose={onClose} labelledBy="producer-dialog-title" className="max-w-lg p-5">
      <>
        <div className="flex items-start justify-between gap-3 mb-3">
          <div>
            <h3
              id="producer-dialog-title"
              className="text-sm font-semibold text-gray-900 dark:text-gray-50"
            >
              Produced by the {PRODUCER_LABEL[capability.producer]}
            </h3>
            {capability.requires_seal && (
              <span className="inline-block mt-1 text-[10px] font-semibold uppercase tracking-wide px-1.5 py-0.5 rounded bg-red-50 dark:bg-red-950/40 text-red-700 dark:text-red-400">
                requires a professional seal
              </span>
            )}
          </div>
          <button onClick={onClose} className="text-gray-400 hover:text-gray-600">
            <X size={16} />
          </button>
        </div>
        <p className="text-xs text-gray-600 dark:text-zinc-300 leading-relaxed mb-4">
          {capability.rationale}
        </p>
        {capability.needs_from_you.length > 0 && (
          <>
            <h4 className="text-[11px] font-semibold uppercase tracking-wide text-gray-500 dark:text-zinc-400 mb-1.5">
              They will need from you
            </h4>
            <ul className="space-y-1">
              {capability.needs_from_you.map((n, i) => (
                <li key={i} className="text-xs text-gray-700 dark:text-zinc-300 flex gap-2">
                  <span className="text-gray-400">•</span>
                  <span>{n}</span>
                </li>
              ))}
            </ul>
          </>
        )}
        <p className="mt-4 text-[11px] text-gray-400 dark:text-zinc-500">
          This item appears in the handoff file with everything above.
        </p>
      </>
    </Modal>
  )
}

/**
 * Draft review.
 *
 * Deliberately a modal rather than an inline panel. The gate's whole value is
 * that a person looks at the draft before it becomes part of a packet, and an
 * inline card beside twenty other rows is a thing you scroll past. The accept
 * button stays disabled until a name is typed — the same rule the API enforces,
 * restated here so the UI never offers an action the server will refuse.
 */
function DraftReview({
  draft,
  busy,
  onAccept,
  onReject,
  onClose,
}: {
  draft: BuilderDraft
  busy: boolean
  onAccept: (name: string) => void
  onReject: () => void
  onClose: () => void
}) {
  const [name, setName] = useState('')
  const accepted = draft.status === 'accepted'

  return (
    <Modal
      onClose={onClose}
      labelledBy="draft-review-title"
      className="max-w-2xl max-h-[86vh] overflow-y-auto"
    >
      <>
        <div className="sticky top-0 bg-white dark:bg-zinc-950 border-b border-gray-100 dark:border-zinc-900 px-5 py-3 flex items-start justify-between gap-3">
          <div>
            <h3
              id="draft-review-title"
              className="text-sm font-semibold text-gray-900 dark:text-gray-50"
            >
              {draft.title}
            </h3>
            <p className="text-[11px] text-gray-500 dark:text-zinc-400 mt-0.5">
              {accepted
                ? `Accepted by ${draft.accepted_by}`
                : 'Proposal — not part of your packet until you accept it'}
            </p>
          </div>
          <button onClick={onClose} className="text-gray-400 hover:text-gray-600 shrink-0">
            <X size={16} />
          </button>
        </div>

        <div className="px-5 py-4 space-y-4">
          {draft.schematic_only && (
            <div className="rounded-lg border border-amber-300 dark:border-amber-900/50 bg-amber-50 dark:bg-amber-950/20 p-3">
              <p className="text-xs font-semibold text-amber-800 dark:text-amber-300">
                Schematic only — not to scale, not a survey
              </p>
              <p className="text-[11px] text-amber-700 dark:text-amber-400/90 mt-0.5">
                A coordination base for your designer. Do not trace or take
                dimensions from it.
              </p>
            </div>
          )}

          {draft.blocks.map((block, i) =>
            block.type === 'table' ? (
              <div key={i} className="overflow-x-auto">
                <table className="w-full text-xs border-collapse">
                  {block.header && block.header.length > 0 && (
                    <thead>
                      <tr>
                        {block.header.map((h, j) => (
                          <th
                            key={j}
                            className="text-left font-semibold text-gray-500 dark:text-zinc-400 border-b border-gray-200 dark:border-zinc-800 py-1.5 pr-3"
                          >
                            {h}
                          </th>
                        ))}
                      </tr>
                    </thead>
                  )}
                  <tbody>
                    {(block.rows ?? []).map((row, j) => (
                      <tr key={j}>
                        {row.map((cell, k) => (
                          <td
                            key={k}
                            className={`py-1.5 pr-3 border-b border-gray-100 dark:border-zinc-900 ${
                              String(cell).includes('TO BE')
                                ? 'text-amber-700 dark:text-amber-400'
                                : String(cell) === 'OVER'
                                  ? 'text-red-600 dark:text-red-400 font-semibold'
                                  : 'text-gray-700 dark:text-zinc-300'
                            }`}
                          >
                            {cell}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <ul key={i} className="space-y-1">
                {(block.lines ?? []).map((line, j) => (
                  <li
                    key={j}
                    className="text-[11px] text-gray-500 dark:text-zinc-400 flex gap-2 leading-relaxed"
                  >
                    <span className="text-gray-300 dark:text-zinc-600">•</span>
                    <span>{line}</span>
                  </li>
                ))}
              </ul>
            ),
          )}

          {draft.assumptions.length > 0 && (
            <div className="rounded-lg border border-amber-200 dark:border-amber-900/40 bg-amber-50/60 dark:bg-amber-950/10 p-3">
              <h4 className="text-[11px] font-semibold uppercase tracking-wide text-amber-700 dark:text-amber-400 mb-1">
                Built on values nobody stated
              </h4>
              <ul className="space-y-0.5">
                {/* `reading` is the backend's sentence for this assumption.
                    This printed `key = value`, so an Austin FAR draft showed
                    "building footprint sqft = null" and a NYC PW3 showed
                    "added gfa sqft = null" — raw field names and a raw null,
                    in the panel an applicant reads every time. handoff.py had
                    already fixed the identical rendering on its own surface. */}
                {draft.assumptions.map((a, i) => (
                  <li key={i} className="text-[11px] text-amber-800 dark:text-amber-300">
                    {a.reading || `${a.key.replace(/_/g, ' ')} — not stated yet`}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {draft.verify_before_submitting.length > 0 && (
            <div>
              <h4 className="text-[11px] font-semibold uppercase tracking-wide text-gray-500 dark:text-zinc-400 mb-1">
                Verify before submitting
              </h4>
              <ul className="space-y-1">
                {draft.verify_before_submitting.map((v, i) => (
                  <li key={i} className="text-xs text-gray-700 dark:text-zinc-300 flex gap-2">
                    <span className="text-gray-400">•</span>
                    <span>{v}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>

        {!accepted && (
          <div className="sticky bottom-0 bg-white dark:bg-zinc-950 border-t border-gray-100 dark:border-zinc-900 px-5 py-3">
            <label className="block text-[11px] text-gray-500 dark:text-zinc-400 mb-1.5">
              Accepting puts this in your packet under your name.
            </label>
            <div className="flex items-center gap-2">
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Your name"
                className="flex-1 h-9 rounded-lg border border-gray-200 dark:border-zinc-700 bg-white dark:bg-zinc-900 px-3 text-sm text-gray-900 dark:text-gray-100 placeholder:text-gray-400 focus:outline-none focus:ring-2 focus:ring-blue-500/40"
              />
              <button
                onClick={() => onAccept(name.trim())}
                disabled={busy || !name.trim()}
                className="h-9 px-3 rounded-lg bg-blue-600 text-white text-sm font-medium disabled:opacity-40 hover:bg-blue-700 transition-colors"
              >
                Accept
              </button>
              <button
                onClick={onReject}
                disabled={busy}
                className="h-9 px-3 rounded-lg border border-gray-200 dark:border-zinc-700 text-sm text-gray-600 dark:text-zinc-300 hover:bg-gray-50 dark:hover:bg-zinc-900 disabled:opacity-40 transition-colors"
              >
                Discard
              </button>
            </div>
          </div>
        )}
      </>
    </Modal>
  )
}

/**
 * Who can see this project.
 *
 * The verification note is not fine print. An invite goes to an address and
 * the invitee has to prove they hold it — and since nothing else in this
 * product requires email verification, a share that never activates is
 * otherwise an unexplained "my engineer says he can't see it".
 */
function SharePanel({
  projectId,
  onError,
}: {
  projectId: string
  onError: (err: unknown) => void
}) {
  const [state, setState] = useState<SharesResult | null>(null)
  const [email, setEmail] = useState('')
  const [role, setRole] = useState<'viewer' | 'collaborator'>('viewer')
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  // A failed invite is the sender's problem to fix, so it is styled as a
  // warning rather than sitting in the same grey as a success message.
  const [noteIsWarning, setNoteIsWarning] = useState(false)

  useEffect(() => {
    let cancelled = false
    shareApi
      .list(projectId)
      .then((r) => !cancelled && setState(r))
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [projectId])

  async function refresh() {
    try {
      setState(await shareApi.list(projectId))
    } catch (err) {
      onError(err)
    }
  }

  async function add() {
    const addr = email.trim()
    if (!addr || busy) return
    setBusy(true)
    setNote(null)
    setNoteIsWarning(false)
    try {
      const res = await shareApi.add(projectId, addr, role)
      setNote(res.note)
      setNoteIsWarning(!res.invite_sent)
      setEmail('')
      await refresh()
    } catch (err) {
      const detail = (err as { response?: { data?: { detail?: string } } })
        ?.response?.data?.detail
      setNote(detail ?? (err as Error).message)
      setNoteIsWarning(true)
    } finally {
      setBusy(false)
    }
  }

  async function revoke(addr: string) {
    setBusy(true)
    try {
      await shareApi.revoke(projectId, addr)
      await refresh()
    } catch (err) {
      onError(err)
    } finally {
      setBusy(false)
    }
  }

  if (!state) return null

  return (
    <section className="rounded-xl border border-gray-200 dark:border-zinc-800 p-4">
      <div className="flex items-baseline justify-between mb-2">
        <h2 className="text-xs font-semibold uppercase tracking-wide text-gray-500 dark:text-zinc-400">
          People
        </h2>
        <span className="text-[10px] px-1.5 py-0.5 rounded bg-gray-100 dark:bg-zinc-800 text-gray-600 dark:text-zinc-400">
          you are {state.your_role}
        </span>
      </div>

      {state.shares.length === 0 ? (
        <p className="text-[11px] text-gray-400 dark:text-zinc-500 mb-2">
          Only you. Share with your engineer or designer so they can see the
          project data rather than re-keying it from a PDF.
        </p>
      ) : (
        <div className="space-y-1 mb-2">
          {state.shares.map((sh: ProjectShare) => (
            <div key={sh.email} className="flex items-center gap-2">
              <span className="text-[11px] text-gray-700 dark:text-zinc-300 truncate flex-1">
                {sh.email}
              </span>
              <span className="text-[10px] text-gray-500 dark:text-zinc-400 shrink-0">
                {sh.role}
              </span>
              {/* "Invited, never opened" is the state most likely to mean the
                  address was wrong, so it is shown rather than inferred. */}
              {!sh.opened && (
                <span
                  className="text-[10px] text-amber-600 dark:text-amber-500 shrink-0"
                  title="They have not opened it yet. Unopened invites expire."
                >
                  unopened
                </span>
              )}
              {state.can_share && (
                <button
                  onClick={() => void revoke(sh.email)}
                  disabled={busy}
                  className="shrink-0 text-gray-400 hover:text-red-600 disabled:opacity-40"
                  title="Revoke access"
                >
                  <Trash2 size={12} />
                </button>
              )}
            </div>
          ))}
        </div>
      )}

      {state.can_share && (
        <>
          <div className="flex items-center gap-1.5">
            <input
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && void add()}
              placeholder="engineer@firm.com"
              className="flex-1 min-w-0 h-8 rounded-lg border border-gray-200 dark:border-zinc-700 bg-white dark:bg-zinc-900 px-2 text-[11px] text-gray-900 dark:text-gray-100 placeholder:text-gray-400 focus:outline-none focus:ring-2 focus:ring-blue-500/40"
            />
            <select
              value={role}
              onChange={(e) => setRole(e.target.value as 'viewer' | 'collaborator')}
              className="h-8 rounded-lg border border-gray-200 dark:border-zinc-700 bg-white dark:bg-zinc-900 px-1 text-[11px] text-gray-700 dark:text-zinc-300"
            >
              <option value="viewer">view</option>
              <option value="collaborator">edit</option>
            </select>
            <button
              onClick={() => void add()}
              disabled={busy || !email.trim()}
              className="shrink-0 h-8 px-2 rounded-lg bg-blue-600 text-white disabled:opacity-40 hover:bg-blue-700 transition-colors"
              title="Share"
            >
              <UserPlus size={13} />
            </button>
          </div>
          {/* A viewer cannot accept a draft. Stated here because that is the
              one permission difference with real consequences. */}
          <p className="text-[10px] text-gray-400 dark:text-zinc-500 mt-1.5">
            View-only people can read the packet but cannot accept drafts.
          </p>
          {note && (
            <p
              className={`text-[10px] mt-1.5 leading-relaxed ${
                noteIsWarning
                  ? 'text-amber-700 dark:text-amber-400'
                  : 'text-gray-500 dark:text-zinc-400'
              }`}
            >
              {note}
            </p>
          )}
        </>
      )}
    </section>
  )
}

/**
 * Run the finished packet through the scanner without leaving the page.
 *
 * The round trip this removes: download the packet, open a new review, re-upload
 * it, re-declare the jurisdiction and permit type. Everything needed is already
 * on the project.
 *
 * Deliberately offered even when the packet is incomplete, with the gap stated.
 * A scan of an incomplete packet is a legitimate thing to buy — the builder has
 * already listed what is missing for free, so what you are paying for is review
 * of what IS there. Hiding the button until 100% would be paternalistic about
 * the customer's own money.
 */
/**
 * "2 documents", "1 accepted data sheet", or both.
 *
 * The packet is the union of uploaded files and accepted draft sheets, and a
 * summary that counts only one of them will eventually disagree with the
 * button beside it.
 */
function describePacket(r: ReviewReadiness): string {
  const parts: string[] = []
  if (r.attached_documents) {
    parts.push(
      `${r.attached_documents} document${r.attached_documents === 1 ? '' : 's'}`,
    )
  }
  if (r.accepted_draft_sheets) {
    parts.push(
      `${r.accepted_draft_sheets} accepted data sheet${
        r.accepted_draft_sheets === 1 ? '' : 's'
      }`,
    )
  }
  return parts.join(' + ') || 'Nothing'
}

/**
 * Reference material that should not compete with the working surface.
 *
 * The rail had seven equally-weighted panels, so the two you act on — the
 * document list and the scan button — sat below two you consult occasionally.
 * Collapsed by default, with the headline fact in the summary so collapsing
 * costs no information: you can see FAR is 31.1% without opening anything.
 */
function Collapsible({
  title,
  summary,
  children,
  tone = 'default',
}: {
  title: string
  summary?: string
  children: React.ReactNode
  tone?: 'default' | 'warn'
}) {
  const [open, setOpen] = useState(false)
  return (
    <section
      className={`rounded-xl border ${
        tone === 'warn'
          ? 'border-amber-200 dark:border-amber-900/40 bg-amber-50/50 dark:bg-amber-950/10'
          : 'border-gray-200 dark:border-zinc-800'
      }`}
    >
      <button
        onClick={() => setOpen((v) => !v)}
        className="w-full flex items-center gap-2 px-4 py-3 text-left"
      >
        <ChevronRight
          size={13}
          className={`shrink-0 text-gray-400 transition-transform ${open ? 'rotate-90' : ''}`}
        />
        <span
          className={`text-xs font-semibold uppercase tracking-wide ${
            tone === 'warn'
              ? 'text-amber-700 dark:text-amber-400'
              : 'text-gray-500 dark:text-zinc-400'
          }`}
        >
          {title}
        </span>
        {summary && (
          <span className="ml-auto text-[11px] text-gray-500 dark:text-zinc-400 truncate">
            {summary}
          </span>
        )}
      </button>
      {open && <div className="px-4 pb-4">{children}</div>}
    </section>
  )
}

/**
 * Assign a sheet to somebody, without a native dialog.
 *
 * This was `window.prompt()`, with `window.alert()` for the refusal when the
 * assignee had no share. Three problems, in increasing order of seriousness.
 * It looked nothing like the rest of the product, which puts drafts and
 * producer cards in styled modals. It could not show the `note` field the API
 * has always accepted, so the one place you would tell an engineer *what* you
 * need — "sealed, plus the tie-in detail" — was unreachable from the UI. And a
 * native modal blocks the page thread, so the guidance in the refusal arrived
 * as an OS alert divorced from the row it was about.
 *
 * The refusal is rendered inline here instead, next to the field you have to
 * fix, because "share it with them first" is instruction rather than error.
 */
function AssignDialog({
  slot,
  current,
  shares,
  onCancel,
  onSubmit,
  onUnassign,
}: {
  slot: BuilderSlot
  current?: SlotAssignment
  shares: ProjectShare[]
  onCancel: () => void
  onSubmit: (email: string, note: string) => Promise<string | null>
  onUnassign: () => void
}) {
  const [email, setEmail] = useState(current?.assignee_email ?? '')
  const [note, setNote] = useState(current?.note ?? '')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function go() {
    if (busy || !email.trim()) return
    setBusy(true)
    setError(null)
    const failure = await onSubmit(email.trim(), note.trim())
    setBusy(false)
    if (failure) setError(failure)
  }

  return (
    <Modal onClose={onCancel} labelledBy="assign-dialog-title" className="max-w-md">
      <>
        <div className="border-b border-gray-100 dark:border-zinc-900 px-5 py-3">
          <h3
            id="assign-dialog-title"
            className="text-sm font-semibold text-gray-900 dark:text-gray-50"
          >
            Assign {slot.name}
          </h3>
          <p className="text-[11px] text-gray-500 dark:text-zinc-400 mt-0.5">
            Assigning does not grant access — share the project with them first.
          </p>
        </div>

        <div className="px-5 py-4 space-y-3">
          <div>
            <label className="block text-[11px] font-medium text-gray-600 dark:text-zinc-300 mb-1">
              Who is producing it
            </label>
            <input
              value={email}
              onChange={(e) => {
                setEmail(e.target.value)
                // The refusal names an address. Editing the address makes it
                // stale, and a stale error next to a changed field reads as a
                // rejection of what you just typed.
                if (error) setError(null)
              }}
              onKeyDown={(e) => {
                if (e.key === 'Enter') void go()
              }}
              placeholder="engineer@firm.com"
              list="assign-known-people"
              className="w-full rounded-lg border border-gray-200 dark:border-zinc-700 bg-white dark:bg-zinc-900 px-3 py-2 text-sm text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500/40"
            />
            {/* The people already shared with, so the common case is a pick
                rather than a retyped address that has to match exactly. */}
            <datalist id="assign-known-people">
              {shares.map((sh) => (
                <option key={sh.email} value={sh.email} />
              ))}
            </datalist>
          </div>

          <div>
            <label className="block text-[11px] font-medium text-gray-600 dark:text-zinc-300 mb-1">
              What you need from them{' '}
              <span className="text-gray-400 dark:text-zinc-600">(optional)</span>
            </label>
            <textarea
              value={note}
              onChange={(e) => setNote(e.target.value)}
              rows={2}
              placeholder="sealed, plus the tie-in detail to the existing foundation"
              className="w-full resize-none rounded-lg border border-gray-200 dark:border-zinc-700 bg-white dark:bg-zinc-900 px-3 py-2 text-[13px] text-gray-900 dark:text-gray-100 placeholder:text-gray-400 dark:placeholder:text-zinc-600 focus:outline-none focus:ring-2 focus:ring-blue-500/40"
            />
            <p className="text-[10px] text-gray-400 dark:text-zinc-600 mt-1">
              Goes into the handoff file next to this sheet.
            </p>
          </div>

          {error && (
            <div className="rounded-lg border border-amber-300 dark:border-amber-900/50 bg-amber-50/60 dark:bg-amber-950/15 px-3 py-2">
              <p className="text-[11px] leading-relaxed text-amber-800 dark:text-amber-300">
                {error}
              </p>
            </div>
          )}
        </div>

        <div className="border-t border-gray-100 dark:border-zinc-900 px-5 py-3 flex items-center justify-between">
          <div>
            {current && (
              <button
                onClick={onUnassign}
                className="text-[11px] text-gray-500 dark:text-zinc-400 hover:text-red-600 dark:hover:text-red-400"
              >
                Unassign
              </button>
            )}
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={onCancel}
              className="h-8 px-3 rounded-lg text-[12px] text-gray-600 dark:text-zinc-300 hover:bg-gray-100 dark:hover:bg-zinc-900"
            >
              Cancel
            </button>
            <button
              onClick={() => void go()}
              disabled={busy || !email.trim()}
              className="h-8 px-3 rounded-lg bg-blue-600 text-white text-[12px] font-medium disabled:opacity-40 hover:bg-blue-700"
            >
              {current ? 'Update' : 'Assign'}
            </button>
          </div>
        </div>
      </>
    </Modal>
  )
}

/**
 * The one thing to do next.
 *
 * Every row in the rail carries the same visual weight, which is honest — the
 * checklist genuinely does not rank itself — but it leaves a first-time user
 * with sixteen equally-loud things and no entry point. This picks one.
 *
 * The order below is not importance, it is DEPENDENCY: describing the project
 * removes documents from the list, so doing it first is strictly less work than
 * doing it fifth. Drafting comes before outside work because a draft is free
 * and instant and an engineer is neither. Confirming assumptions comes late
 * because there is nothing to confirm until something has been assumed.
 *
 * Returns null once nothing is outstanding — an empty state is a real answer
 * here, and inventing a next action for a finished packet would be worse than
 * silence.
 */
function NextAction({
  project,
  caps,
  onDraft,
}: {
  project: BuilderProject
  caps: Record<string, DraftCapability>
  onDraft: (slotId: string) => void
}) {
  const stated = project.facts.some((f) => f.source !== 'assumed')

  // 1. Nothing said yet. The chat is the whole entry point.
  if (!stated) {
    return (
      <Next tone="blue" label="Start here">
        Describe the project in the chat — address, lot size, year built, and
        what you're adding. Several documents below will drop off once I know.
      </Next>
    )
  }

  // A slot is outstanding until it counts toward completeness. `drafted` is
  // deliberately in this list: a draft nobody accepted is not a document, and
  // treating it as done here would contradict the progress bar directly above.
  const outstanding = (sl: BuilderSlot) =>
    sl.state === 'empty' || sl.state === 'asked' || sl.state === 'drafted'

  // 2. A draft already waiting on them — closer to done than anything else.
  //
  // `state === 'drafted'` is not the same question as "nobody has accepted
  // this". An accepted schematic stays DRAFTED on purpose, because it is a
  // base to redline and not the sheet that gets filed — so this card told an
  // applicant their plot plan was "drafted and waiting for you to accept it"
  // straight after Jordan Ellis accepted it, with the row directly beside it
  // saying "schematic accepted". Two panels, one project, opposite answers.
  const waiting = project.slots.find(
    (sl) =>
      sl.applicability === 'required' &&
      sl.state === 'drafted' &&
      !sl.accepted_by,
  )
  if (waiting) {
    return (
      <Next tone="blue" label="Next">
        <span className="font-semibold">{waiting.name}</span> is drafted and
        waiting for you to accept it. Until you do, it doesn't count toward the
        packet.
      </Next>
    )
  }

  // 3. Questions still outstanding.
  //
  // This sits ABOVE drafting deliberately, and it is the fix for a trap the
  // first version walked users into. The chat was asking "What's the property
  // address?" while this card said "Draft the site plan" — and a user who
  // trusts the rail never reads the chat. Following the rail from a blank
  // project produced a permit application with six of eight fields empty and a
  // site plan where every row read TO BE SUPPLIED, each of which could be
  // accepted, each of which moved the progress bar UP. The packet looked more
  // finished while containing nothing.
  //
  // An answer is worth more than a draft in both directions: it improves every
  // sheet drafted after it, and it can remove documents from the list
  // entirely. Drafting first only ever has to be redone.
  // Prefer the question the CHAT actually asked. `next_questions[0]` is the
  // highest-leverage outstanding fact, and the chat skips anything it just
  // asked — so the two disagreed whenever the top question went unanswered,
  // and the rail looked stale.
  if (project.pending_question || project.next_questions.length > 0) {
    const q = project.pending_question ?? project.next_questions[0]
    const more = Math.max(0, project.next_questions.length - 1)
    return (
      <Next tone="blue" label="Next">
        Answer in the chat: <span className="font-semibold">{q}</span>
        {more > 0 &&
          ` Then ${more} more question${more === 1 ? '' : 's'}.`}{' '}
        Every answer makes the sheets I draft for you more complete — and some
        answers remove documents from the list.
      </Next>
    )
  }

  // Who has to act. A partition, so every outstanding slot lands in exactly
  // one of steps 4 and 6 and none falls through both into silence.
  //
  // An accepted schematic is draftable and still needs somebody else: the
  // draft has been made and signed off, and the filed sheet comes from a
  // surveyor. Left in the draftable bucket it offered "Draft it" on a slot
  // whose draft is already accepted — which `save_draft` correctly refuses
  // with a 409, so the card was offering a button that could only fail.
  const needsSomeoneElse = (sl: BuilderSlot) =>
    !caps[sl.id]?.draftable || sl.accepted_but_unsatisfying

  // 4. Something we can produce, for free, right now.
  const draftable = project.slots.find(
    (sl) =>
      sl.applicability === 'required' &&
      outstanding(sl) &&
      !needsSomeoneElse(sl),
  )
  if (draftable) {
    return (
      <Next
        tone="blue"
        label="Next"
        action={{ text: 'Draft it', onClick: () => onDraft(draftable.id) }}
      >
        I can draft <span className="font-semibold">{draftable.name}</span> from
        what you've told me. Review it before accepting — nothing counts until
        you do.
      </Next>
    )
  }

  // 5. Assumptions that would go to the city unchallenged.
  if (project.unconfirmed_facts.length > 0) {
    const f = project.unconfirmed_facts[0]
    return (
      <Next tone="amber" label="Next">
        Confirm <span className="font-semibold">{f.key.replace(/_/g, ' ')}</span>
        {project.unconfirmed_facts.length > 1 &&
          ` and ${project.unconfirmed_facts.length - 1} other assumption${
            project.unconfirmed_facts.length > 2 ? 's' : ''
          }`}
        . I guessed these; the city will read them as stated fact.
      </Next>
    )
  }

  // 6. Work only somebody else can do. The handoff is how it leaves here.
  const outside = project.slots.filter(
    (sl) =>
      sl.applicability === 'required' && outstanding(sl) && needsSomeoneElse(sl),
  )
  if (outside.length > 0) {
    const sealed = outside.filter((sl) => caps[sl.id]?.requires_seal).length
    return (
      <Next tone="blue" label="Next">
        {outside.length} document{outside.length === 1 ? '' : 's'} need someone
        else
        {sealed > 0 && `, ${sealed} of them sealed`}. Send the handoff file from
        the header, or share the project and assign the sheets.
      </Next>
    )
  }

  return null
}

/** Shared shell so the next-action line looks like one thing, not four. */
function Next({
  tone,
  label,
  children,
  action,
}: {
  tone: 'blue' | 'amber'
  label: string
  children: React.ReactNode
  action?: { text: string; onClick: () => void }
}) {
  const ring =
    tone === 'amber'
      ? 'border-amber-300 dark:border-amber-900/50 bg-amber-50/60 dark:bg-amber-950/15'
      : 'border-blue-300 dark:border-blue-900/50 bg-blue-50/60 dark:bg-blue-950/15'
  const chip =
    tone === 'amber'
      ? 'text-amber-700 dark:text-amber-400'
      : 'text-blue-700 dark:text-blue-400'
  return (
    <section className={`rounded-xl border p-4 ${ring}`}>
      <h2
        className={`text-[10px] font-semibold uppercase tracking-wide mb-1.5 ${chip}`}
      >
        {label}
      </h2>
      <p className="text-[12px] leading-relaxed text-gray-700 dark:text-zinc-200">
        {children}
      </p>
      {action && (
        <button
          onClick={action.onClick}
          className="mt-2.5 h-7 px-3 rounded-lg bg-blue-600 text-white text-[11px] font-medium hover:bg-blue-700 transition-colors"
        >
          {action.text}
        </button>
      )}
    </section>
  )
}

/**
 * What this will take, before the list can be specific to your project.
 *
 * The problem this replaces: a first-time user opened the page to sixteen
 * documents they did not have. The list was CORRECT — it is just the answer to
 * "what will this take?" delivered before they have said what they are
 * building, which makes it a wall rather than information.
 *
 * So while the project has no scope, the rail shows the SHAPE of the work
 * instead of its contents: how many sheets, and who produces them. That is the
 * genuinely useful answer at this stage — "three of these need a sealed
 * engineer" is what decides whether somebody starts at all — and it fits in
 * five rows instead of sixteen.
 *
 * The full list stays one click away, always. Hiding it would be a different
 * failure: the point of this product is that nothing is required at review that
 * it did not tell you about up front.
 */
function GettingStarted({
  slots,
  caps,
  onShowAll,
}: {
  slots: BuilderSlot[]
  caps: Record<string, DraftCapability>
  onShowAll: () => void
}) {
  const live = slots.filter((sl) => sl.applicability !== 'not_required')
  const required = live.filter((sl) => sl.applicability === 'required')
  const conditional = live.filter((sl) => sl.applicability === 'unresolved')

  const byProducer = new Map<Producer, number>()
  for (const sl of live) {
    const c = caps[sl.id]
    if (!c) continue
    byProducer.set(c.producer, (byProducer.get(c.producer) ?? 0) + 1)
  }
  const order: Producer[] = [
    'builder', 'engineer', 'designer', 'arborist', 'trade', 'applicant', 'authority',
  ]
  const rows = order
    .filter((pr) => byProducer.has(pr))
    .map((pr) => [pr, byProducer.get(pr)!] as const)

  return (
    <section className="rounded-xl border border-gray-200 dark:border-zinc-800 p-4">
      <h2 className="text-xs font-semibold uppercase tracking-wide text-gray-500 dark:text-zinc-400 mb-2">
        What this will take
      </h2>
      <p className="text-[11px] text-gray-600 dark:text-zinc-300 leading-relaxed mb-3">
        <span className="font-semibold text-gray-900 dark:text-gray-100">
          {required.length} required documents
        </span>
        {conditional.length > 0 && `, plus ${conditional.length} that depend on your scope`}
        . Tell me about the project and this narrows to yours — several of these
        will turn out not to apply.
      </p>

      <div className="space-y-1.5 mb-3">
        {rows.map(([pr, n]) => (
          <div key={pr} className="flex items-baseline gap-2 text-[11px]">
            <span className="tabular-nums text-gray-900 dark:text-gray-100 font-semibold w-4 shrink-0">
              {n}
            </span>
            <span className="text-gray-600 dark:text-zinc-300">
              {pr === 'builder'
                ? 'we draft for you'
                : pr === 'engineer'
                  ? 'need a sealed engineer'
                  : pr === 'designer'
                    ? 'need a designer or architect'
                    : pr === 'arborist'
                      ? 'need a certified arborist'
                      : pr === 'trade'
                        ? 'need your licensed trades'
                        : pr === 'applicant'
                          ? 'you file directly'
                          : 'a city determination'}
            </span>
          </div>
        ))}
      </div>

      <button
        onClick={onShowAll}
        className="text-[11px] text-blue-600 dark:text-blue-400 hover:underline"
      >
        Show the full list anyway →
      </button>
    </section>
  )
}

function SubmitPanel({
  projectId,
  canSubmit,
  packetKey,
  onError,
}: {
  projectId: string
  canSubmit: boolean
  /**
   * Changes whenever the packet's CONTENTS change.
   *
   * Readiness used to be fetched once per projectId and never again, so
   * accepting a draft left this panel holding the answer from before it
   * existed: "Nothing to scan yet", both buttons disabled, while the API
   * said can_submit. The only way out was a page refresh, and the thing on
   * the other side of those buttons is the only revenue event in the
   * product — so the stale read was not a cosmetic lag, it was a wall in
   * front of checkout.
   */
  packetKey: string
  onError: (err: unknown) => void
}) {
  const [ready, setReady] = useState<ReviewReadiness | null>(null)
  const [scans, setScans] = useState<ProjectScan[]>([])
  const [scored, setScored] = useState<ProjectScan | null>(null)
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<string | null>(null)

  async function refreshScans() {
    try {
      const r = await packetApi.scans(projectId)
      setScans(r.scans)
      setScored(r.latest_scored)
    } catch {
      /* a project with no scans is the common case, not an error */
    }
  }

  useEffect(() => {
    let cancelled = false
    packetApi
      .readiness(projectId)
      .then((r) => !cancelled && setReady(r))
      .catch(() => undefined)
    void refreshScans()
    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId, packetKey])

  async function submit(scanType: 'light' | 'deep') {
    if (busy) return
    setBusy(true)
    setResult(null)
    try {
      const res = await packetApi.submitForReview(projectId, scanType)
      if (res.checkout_url) {
        window.location.href = res.checkout_url
        return
      }
      setResult(`Queued — review ${res.review_id} (${res.documents} documents).`)
      await refreshScans()
    } catch (err) {
      const detail = (err as { response?: { data?: { detail?: string } } })
        ?.response?.data?.detail
      if (detail) {
        setResult(detail)
        return
      }
      onError(err)
    } finally {
      setBusy(false)
    }
  }

  if (!ready || !canSubmit) return null

  return (
    <section className="rounded-xl border border-emerald-200 dark:border-emerald-900/40 bg-emerald-50/40 dark:bg-emerald-950/10 p-4">
      <h2 className="text-xs font-semibold uppercase tracking-wide text-emerald-800 dark:text-emerald-400 mb-1">
        Run it through a scan
      </h2>
      {/* One sentence built from both sources. The previous version keyed the
          headline on `attached_documents` alone, so a project whose packet was
          entirely accepted draft sheets read "Nothing attached yet" directly
          above a footnote saying it had one — the panel contradicting itself. */}
      <p className="text-[11px] text-gray-600 dark:text-zinc-300 leading-relaxed mb-2">
        {ready.can_submit
          ? `${describePacket(ready)} — no download and re-upload needed.`
          : 'Nothing to scan yet. Upload your sheets, accept a drafted one, or have your assignees upload theirs.'}
      </p>
      {ready.missing_required.length > 0 && ready.can_submit && (
        <p className="text-[11px] text-amber-700 dark:text-amber-400 mb-2 leading-relaxed">
          {ready.missing_required.length} required document
          {ready.missing_required.length === 1 ? '' : 's'} still missing — the
          scan will flag {ready.missing_required.length === 1 ? 'it' : 'them'}.
        </p>
      )}
      <div className="flex items-center gap-2">
        <button
          onClick={() => void submit('light')}
          disabled={busy || !ready.can_submit}
          className="flex-1 inline-flex items-center justify-center gap-1.5 h-9 px-3 rounded-lg bg-emerald-600 text-white text-xs font-medium disabled:opacity-40 hover:bg-emerald-700 transition-colors"
        >
          <ScanLine size={13} />
          Light scan
        </button>
        <button
          onClick={() => void submit('deep')}
          disabled={busy || !ready.can_submit}
          className="flex-1 inline-flex items-center justify-center gap-1.5 h-9 px-3 rounded-lg border border-emerald-300 dark:border-emerald-800 text-emerald-800 dark:text-emerald-400 text-xs font-medium disabled:opacity-40 hover:bg-emerald-100/60 dark:hover:bg-emerald-950/30 transition-colors"
        >
          <ScanLine size={13} />
          Deep scan
        </button>
      </div>
      <p className="text-[10px] text-gray-400 dark:text-zinc-500 mt-2 leading-relaxed">
        {ready.note}
      </p>
      {result && (
        <p className="text-[11px] text-gray-700 dark:text-zinc-300 mt-2">{result}</p>
      )}

      {/* The loop, closed. Submitting used to hand off and say nothing further,
          so the readiness score — the reason for running it — lived on a page
          the builder never linked to. */}
      {scans.length > 0 && (
        <div className="mt-3 pt-3 border-t border-emerald-200/60 dark:border-emerald-900/30">
          <div className="flex items-baseline justify-between mb-1.5">
            <h3 className="text-[11px] font-semibold uppercase tracking-wide text-emerald-800 dark:text-emerald-400">
              Scans
            </h3>
            <button
              onClick={() => void refreshScans()}
              className="text-[10px] text-gray-500 dark:text-zinc-400 hover:text-gray-700 dark:hover:text-zinc-200"
            >
              refresh
            </button>
          </div>

          {scored && (
            <div className="flex items-baseline gap-2 mb-1.5">
              <span
                className={`text-2xl font-bold tabular-nums ${scoreColor(
                  scored.readiness_score!,
                  scored.readiness_label,
                )}`}
              >
                {scored.readiness_score}
              </span>
              <span className="text-[11px] text-gray-500 dark:text-zinc-400">
                / 100 readiness
                {scored.correction_risk ? ` · ${scored.correction_risk} correction risk` : ''}
              </span>
            </div>
          )}

          <div className="space-y-1">
            {scans.slice(0, 4).map((sc) => (
              <div key={sc.review_id} className="flex items-center gap-2 text-[11px]">
                <span className="text-gray-500 dark:text-zinc-400 w-10 shrink-0">
                  {sc.scan_type}
                </span>
                <Link
                  to={`/review/${sc.review_id}`}
                  className="text-blue-600 dark:text-blue-400 hover:underline truncate"
                >
                  {sc.readiness_score !== null
                    ? `${sc.readiness_score}/100`
                    : sc.status.replace('_', ' ')}
                </Link>
                <span className="ml-auto text-gray-400 dark:text-zinc-500 shrink-0">
                  {sc.documents} doc{sc.documents === 1 ? '' : 's'}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}
    </section>
  )
}

/**
 * The project's name, editable in place.
 *
 * Bound to `project.name` — what a person actually typed — and NOT to
 * `display_name`, which may be the site address the builder derived. Seeding
 * the input with a derived string would silently convert "I have not named
 * this" into "I named it after my address" the moment they saved, and the two
 * are different facts.
 */
function ProjectTitle({
  project,
  canWrite,
  onRenamed,
}: {
  project: BuilderProject
  canWrite: boolean
  onRenamed: (p: BuilderProject) => void
}) {
  const [editing, setEditing] = useState(false)
  const [value, setValue] = useState('')
  const [saving, setSaving] = useState(false)

  async function commit() {
    if (saving) return
    const next = value.trim()
    if (next === (project.name ?? '')) {
      setEditing(false)
      return
    }
    setSaving(true)
    try {
      onRenamed(await builderApi.rename(project.id, next))
      setEditing(false)
    } catch {
      // Keep the box open with the text intact. Closing it would discard what
      // they typed to report a failure they can do nothing about.
    } finally {
      setSaving(false)
    }
  }

  if (!editing) {
    return (
      <h1 className="text-lg font-bold text-gray-900 dark:text-gray-50 truncate flex items-center gap-1.5 min-w-0">
        <span className="truncate">{project.display_name}</span>
        {canWrite && (
          <button
            onClick={() => {
              setValue(project.name ?? '')
              setEditing(true)
            }}
            title="Rename this project"
            className="shrink-0 text-gray-400 hover:text-gray-700 dark:hover:text-gray-200 transition-colors"
          >
            <Pencil size={13} />
          </button>
        )}
      </h1>
    )
  }

  return (
    <div className="flex items-center gap-1.5 min-w-0">
      <input
        autoFocus
        value={value}
        maxLength={200}
        disabled={saving}
        placeholder={project.display_name}
        onChange={(e) => setValue(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') void commit()
          if (e.key === 'Escape') setEditing(false)
        }}
        onBlur={() => void commit()}
        className="h-8 px-2 min-w-0 w-64 rounded-lg border border-gray-300 dark:border-zinc-700 bg-white dark:bg-zinc-900 text-base font-semibold text-gray-900 dark:text-gray-50 disabled:opacity-50"
      />
      {saving && <Loader2 className="animate-spin text-gray-400 shrink-0" size={14} />}
    </div>
  )
}

/**
 * Pick a city and a permit type before the project exists.
 *
 * Why this is a step rather than a default
 * ----------------------------------------
 * The builder used to call `create('austin', 'addition')` on mount, so there
 * was no moment at which a choice could be made. Adding one is not just a
 * convenience: the packet, the reviews and the envelope are all decided at
 * creation and none of them can be changed afterwards, so a wrong default is a
 * wrong project that looks completely normal.
 *
 * The options come from the backend. Every pair listed here is one the server
 * will accept — see `GET /builder/options`, which is derived from the same
 * gate `POST /builder/projects` enforces.
 */
function StartProject({
  options,
  loading,
  error,
  busy,
  initialJurisdiction,
  onStart,
}: {
  options: BuilderJurisdictionOption[]
  loading: boolean
  error: string | null
  busy: boolean
  initialJurisdiction: string | null
  onStart: (jurisdiction: string, permitType: string) => void
}) {
  const [jurisdiction, setJurisdiction] = useState('')
  const [permitType, setPermitType] = useState('')
  const [recent, setRecent] = useState<BuilderProjectSummary[]>([])

  // Show the projects that already exist, right here.
  //
  // This screen is what somebody sees when they navigate to /builder with no
  // id — from a bookmark, from "New project", or from the address bar. Their
  // saved work is one click away on the dashboard, but nothing on this page
  // said so, and a page headed "Start a permit project" is a convincing
  // impression that everything you did last time is gone. It is not: the
  // project persisted, the URL just stopped naming it.
  useEffect(() => {
    let cancelled = false
    builderApi
      .list()
      .then((ps) => !cancelled && setRecent(ps))
      .catch(() => undefined) // no projects yet is the common case, not an error
    return () => {
      cancelled = true
    }
  }, [])

  // Prefill the city from the account's saved market, matching the scanner's
  // behaviour on /review/new. A contractor who only works one city should not
  // have to say so twice. The permit type is deliberately NOT prefilled — it
  // changes what the packet contains, and it varies job to job for the same
  // person, so it is the one choice that has to be made deliberately.
  useEffect(() => {
    if (jurisdiction || !initialJurisdiction) return
    if (options.some((o) => o.jurisdiction === initialJurisdiction)) {
      setJurisdiction(initialJurisdiction)
    }
  }, [initialJurisdiction, options, jurisdiction])

  const active = options.find((o) => o.jurisdiction === jurisdiction) ?? null

  // The sentence below used to name "Austin and New York City" as a literal,
  // sitting directly above a dropdown built from `options`. The moment San
  // Francisco was switched on, the page listed three cities and told the
  // reader there were two — and the reader has no way to know which half is
  // right. Derived from the same array the dropdown renders, so the two
  // cannot disagree again.
  const openCities = options.map((o) => o.label.replace(/,\s*[A-Z]{2}$/, ''))
  const openCityList =
    openCities.length === 0
      ? ''
      : openCities.length === 1
        ? openCities[0]
        : `${openCities.slice(0, -1).join(', ')} and ${openCities[openCities.length - 1]}`

  // Drop a permit type the newly-picked city does not offer. Austin has no
  // JADU — the HOME amendments abolished the category — so switching a JADU
  // project from San José to Austin must clear the type rather than carry a
  // selection the server would reject.
  useEffect(() => {
    if (!active) return
    if (permitType && !active.permit_types.some((t) => t.id === permitType)) {
      setPermitType('')
    }
  }, [active, permitType])

  if (loading) {
    return (
      <div className="flex flex-col items-center justify-center py-32 gap-3">
        <Loader2 className="animate-spin text-gray-400" size={20} />
        <p className="text-[12px] text-gray-500 dark:text-zinc-400">
          Loading the cities we cover…
        </p>
      </div>
    )
  }

  return (
    <div className="max-w-lg mx-auto px-6 py-16">
      {/* The selector is a dead end without this. Somebody who opens it and
          decides not to start anything has nowhere to go — the same complaint
          the editor had, on the screen before it. */}
      <Link
        to="/dashboard"
        className="inline-flex items-center gap-1 mb-4 text-[12px] text-gray-500 dark:text-zinc-400 hover:text-gray-900 dark:hover:text-gray-100 transition-colors"
      >
        <ChevronLeft size={14} />
        All projects
      </Link>
      <h1 className="flex items-center gap-2 text-xl font-semibold text-gray-900 dark:text-gray-50 mb-2">
        Start a permit project
        <BetaBadge />
      </h1>
      <p className="text-sm text-gray-600 dark:text-zinc-400 mb-8">
        The builder works from your city's own checklist and review list, so it
        needs both before it can tell you anything useful. Neither can be
        changed once the project starts.
        {openCityList
          ? ` It is open in ${openCityList} while the rest catch up — everywhere else is still served by a packet scan.`
          : ' Everywhere else is still served by a packet scan.'}
      </p>

      {error && (
        <div className="mb-6 rounded-lg border border-red-200 dark:border-red-900/50 bg-red-50 dark:bg-red-950/30 px-4 py-3">
          <p className="text-[13px] text-red-700 dark:text-red-400">{error}</p>
        </div>
      )}

      <label
        htmlFor="builder-jurisdiction"
        className="block text-[13px] font-medium text-gray-900 dark:text-gray-100 mb-2"
      >
        City
      </label>
      <select
        id="builder-jurisdiction"
        value={jurisdiction}
        onChange={(e) => setJurisdiction(e.target.value)}
        disabled={busy}
        className="w-full h-10 px-3 rounded-lg border border-gray-300 dark:border-zinc-700 bg-white dark:bg-zinc-900 text-sm text-gray-900 dark:text-gray-100 disabled:opacity-50"
      >
        <option value="">Select a city…</option>
        {options.map((o) => (
          <option key={o.jurisdiction} value={o.jurisdiction}>
            {o.label}
          </option>
        ))}
      </select>

      <label
        htmlFor="builder-permit-type"
        className="block text-[13px] font-medium text-gray-900 dark:text-gray-100 mt-6 mb-2"
      >
        Permit type
      </label>
      <select
        id="builder-permit-type"
        value={permitType}
        onChange={(e) => setPermitType(e.target.value)}
        disabled={busy || !active}
        className="w-full h-10 px-3 rounded-lg border border-gray-300 dark:border-zinc-700 bg-white dark:bg-zinc-900 text-sm text-gray-900 dark:text-gray-100 disabled:opacity-50"
      >
        <option value="">
          {active ? 'Select a permit type…' : 'Pick a city first'}
        </option>
        {active?.permit_types.map((t) => (
          <option key={t.id} value={t.id}>
            {t.label}
          </option>
        ))}
      </select>
      <p className="mt-2 text-[11px] leading-relaxed text-gray-500 dark:text-zinc-500">
        {active
          ? 'Only the permit types this city has a checklist and a review list for are shown. Others are still handled by a packet scan.'
          : 'The permit types on offer differ by city.'}
      </p>

      <button
        onClick={() => onStart(jurisdiction, permitType)}
        disabled={busy || !jurisdiction || !permitType}
        className="mt-8 inline-flex items-center gap-2 h-10 px-4 rounded-lg bg-blue-600 text-white text-sm font-medium hover:bg-blue-700 disabled:opacity-40 disabled:cursor-not-allowed transition-colors"
      >
        {busy && <Loader2 className="animate-spin" size={15} />}
        {busy ? 'Starting…' : 'Start project'}
      </button>

      {recent.length > 0 && (
        <div className="mt-10 pt-6 border-t border-gray-200 dark:border-zinc-800">
          <h2 className="text-[13px] font-medium text-gray-900 dark:text-gray-100 mb-1">
            Or pick up where you left off
          </h2>
          <p className="text-[11px] text-gray-500 dark:text-zinc-500 mb-3">
            Nothing here is lost — projects save as you go.
          </p>
          <div className="rounded-lg border border-gray-200 dark:border-zinc-800 overflow-hidden">
            {recent.slice(0, 4).map((p) => (
              <Link
                key={p.id}
                to={`/builder?project=${p.id}`}
                className="flex items-center gap-3 px-3 py-2.5 border-b last:border-b-0 border-gray-100 dark:border-zinc-800/60 hover:bg-gray-50 dark:hover:bg-zinc-800/40 transition-colors"
              >
                <div className="min-w-0 flex-1">
                  <span className="block text-[13px] text-gray-900 dark:text-gray-100 truncate">
                    {p.display_name}
                  </span>
                  <span className="block text-[11px] text-gray-500 dark:text-zinc-500 truncate">
                    {p.jurisdiction_label} · {p.permit_type_label}
                  </span>
                </div>
                <ChevronRight
                  size={14}
                  className="shrink-0 text-gray-300 dark:text-zinc-600"
                />
              </Link>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}


/**
 * Attached files, one row each, with every requirement they cover.
 *
 * The builder used to credit only the slot an upload was addressed to, so a
 * six-sheet plan set uploaded under "Floor Plans" left the site plan and
 * elevations inside it outstanding. A document is the thing here, and the
 * requirements it covers are chips on it.
 *
 * Two kinds of chip, and the difference is the whole point:
 *
 *   user       a person said this sheet covers this requirement. Solid. It
 *              satisfies, and the × takes it back.
 *   suggested  a classifier proposed it. Dashed, labelled, and it satisfies
 *              NOTHING until the ✓ is clicked. Nothing produces these yet;
 *              the rendering exists so the classifier lands on a UI that
 *              already distinguishes an offer from a fact.
 */
function DocumentsPanel({
  project,
  canWrite,
  onChanged,
  onError,
}: {
  project: BuilderProject
  canWrite: boolean
  onChanged: () => void
  onError: (err: unknown) => void
}) {
  const [pendingFor, setPendingFor] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const documents = project.documents ?? []
  if (documents.length === 0) return null

  const nameOf = (slotId: string) =>
    project.slots.find((s) => s.id === slotId)?.name ?? slotId

  async function apply(fn: () => Promise<unknown>) {
    if (busy) return
    setBusy(true)
    try {
      await fn()
      onChanged()
    } catch (err) {
      onError(err)
    } finally {
      setBusy(false)
      setPendingFor(null)
    }
  }

  return (
    <section className="rounded-xl border border-gray-200 dark:border-zinc-800 p-4">
      <h2 className="text-xs font-semibold uppercase tracking-wide text-gray-500 dark:text-zinc-400 mb-1">
        Attached documents
      </h2>
      <p className="text-[11px] text-gray-500 dark:text-zinc-400 mb-3">
        One sheet often covers several requirements. Say which, and the
        checklist stops asking for what you have already sent.
      </p>

      <div className="space-y-3">
        {documents.map((doc) => {
          const chosen = doc.satisfies.filter((a) => a.source === 'user')
          const suggested = doc.satisfies.filter((a) => a.source === 'suggested')
          const taken = new Set(doc.satisfies.map((a) => a.slot_id))
          const addable = project.slots.filter(
            (s) => !taken.has(s.id) && !doc.dismissed.includes(s.id),
          )
          return (
            <div
              key={doc.document_id}
              className="rounded-lg border border-gray-100 dark:border-zinc-900 p-3"
            >
              <div className="flex items-center gap-2 mb-2">
                <FileText size={14} className="text-gray-400 shrink-0" />
                <span className="text-sm font-medium text-gray-900 dark:text-gray-100 break-all">
                  {doc.filename}
                </span>
              </div>

              <div className="flex flex-wrap gap-1.5">
                {chosen.map((a) => (
                  <span
                    key={a.slot_id}
                    className="inline-flex items-center gap-1 h-6 pl-2 pr-1 rounded-md bg-blue-50 dark:bg-blue-950/40 border border-blue-200 dark:border-blue-900 text-[11px] text-blue-800 dark:text-blue-300"
                  >
                    {nameOf(a.slot_id)}
                    {canWrite && (
                      <button
                        title="This document does not cover that requirement"
                        onClick={() =>
                          void apply(() =>
                            builderApi.setDocumentSlots(
                              project.id,
                              doc.document_id,
                              chosen
                                .filter((c) => c.slot_id !== a.slot_id)
                                .map((c) => c.slot_id),
                            ),
                          )
                        }
                        className="text-blue-400 hover:text-blue-700 disabled:opacity-40"
                        disabled={busy}
                      >
                        <X size={11} />
                      </button>
                    )}
                  </span>
                ))}

                {suggested.map((a) => (
                  <span
                    key={a.slot_id}
                    className="inline-flex items-center gap-1 h-6 pl-2 pr-1 rounded-md border border-dashed border-amber-300 dark:border-amber-800 bg-amber-50/50 dark:bg-amber-950/20 text-[11px] text-amber-800 dark:text-amber-300"
                    title="Suggested from the pages — it does not count until you confirm it"
                  >
                    {nameOf(a.slot_id)}
                    <span className="opacity-60">· suggested</span>
                    {canWrite && (
                      <>
                        <button
                          title="Yes, this document covers it"
                          onClick={() =>
                            void apply(() =>
                              builderApi.setDocumentSlots(
                                project.id,
                                doc.document_id,
                                [...chosen.map((c) => c.slot_id), a.slot_id],
                              ),
                            )
                          }
                          className="text-amber-500 hover:text-amber-800 disabled:opacity-40"
                          disabled={busy}
                        >
                          <Check size={11} />
                        </button>
                        <button
                          title="No — do not offer this again"
                          onClick={() =>
                            void apply(() =>
                              builderApi.dismissSuggestion(
                                project.id,
                                doc.document_id,
                                a.slot_id,
                              ),
                            )
                          }
                          className="text-amber-400 hover:text-amber-700 disabled:opacity-40"
                          disabled={busy}
                        >
                          <X size={11} />
                        </button>
                      </>
                    )}
                  </span>
                ))}

                {canWrite && addable.length > 0 && (
                  pendingFor === doc.document_id ? (
                    <select
                      autoFocus
                      disabled={busy}
                      defaultValue=""
                      onChange={(e) => {
                        const slotId = e.target.value
                        if (!slotId) return
                        void apply(() =>
                          builderApi.setDocumentSlots(
                            project.id,
                            doc.document_id,
                            [...chosen.map((c) => c.slot_id), slotId],
                          ),
                        )
                      }}
                      onBlur={() => setPendingFor(null)}
                      className="h-6 text-[11px] rounded-md border border-gray-200 dark:border-zinc-700 bg-white dark:bg-zinc-900 px-1"
                    >
                      <option value="">Also covers…</option>
                      {addable.map((s) => (
                        <option key={s.id} value={s.id}>
                          {s.name}
                        </option>
                      ))}
                    </select>
                  ) : (
                    <button
                      onClick={() => setPendingFor(doc.document_id)}
                      disabled={busy}
                      className="inline-flex items-center gap-1 h-6 px-2 rounded-md border border-dashed border-gray-300 dark:border-zinc-700 text-[11px] text-gray-500 dark:text-zinc-400 hover:border-gray-400 disabled:opacity-40"
                    >
                      + Also covers…
                    </button>
                  )
                )}
              </div>
            </div>
          )
        })}
      </div>
    </section>
  )
}

export default function PermitBuilder() {
  const [project, setProject] = useState<BuilderProject | null>(null)
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [needsAuth, setNeedsAuth] = useState(false)
  const [caps, setCaps] = useState<Record<string, DraftCapability>>({})
  const [activeDraft, setActiveDraft] = useState<BuilderDraft | null>(null)
  const [producerCard, setProducerCard] = useState<DraftCapability | null>(null)
  const [handoff, setHandoff] = useState<HandoffResult | null>(null)
  const [drafting, setDrafting] = useState(false)
  // Set when the user asks for the full list before the project has scope.
  // Sticky for the session — having asked once, they should not have to keep
  // asking on every re-render.
  const [forceFullList, setForceFullList] = useState(false)
  const scrollRef = useRef<HTMLDivElement>(null)

  // `?project=<id>` opens an existing project; no param starts a new one.
  //
  // This existed before the invite email did, and the invite email is why it
  // had to: a share link that landed on a freshly-created blank project would
  // be worse than sending no link at all — the invitee would conclude the
  // share was broken while looking at a working page.
  const [searchParams, setSearchParams] = useSearchParams()
  const requestedProjectId = searchParams.get('project')
  // Set when the project has not arrived after a few seconds.
  //
  // The open effect handles every ERROR it can be handed — 401, a 404 on a
  // specific id, the flag-off 404, and a generic fallback. What it cannot
  // handle is a request that never settles: axios carries no default timeout,
  // so a hung backend or a dropped connection leaves the promise pending
  // forever and the page sits on a bare spinner with no text, no explanation
  // and no way out but a manual reload. Creation normally takes ~30ms, so
  // several seconds of silence already means something is wrong.
  const [slowStart, setSlowStart] = useState(false)

  // The city/type selector, shown only when we are starting something new.
  const [options, setOptions] = useState<BuilderJurisdictionOption[]>([])
  const [optionsLoading, setOptionsLoading] = useState(!requestedProjectId)
  const [savedJurisdiction, setSavedJurisdiction] = useState<string | null>(null)
  const [starting, setStarting] = useState(false)
  const [startError, setStartError] = useState<string | null>(null)

  // A dashboard tile can name the pair in the URL and skip the selector, so
  // somebody who already picked a city there is not asked to pick it again.
  const presetJurisdiction = searchParams.get('jurisdiction')
  const presetPermitType = searchParams.get('permit_type')

  useEffect(() => {
    // Only meaningful while a project is being fetched or created. Without the
    // `starting` half this fires against the selector, which is not slow —
    // it is waiting for a person.
    if (project || (!requestedProjectId && !starting)) return
    const t = setTimeout(() => setSlowStart(true), 6000)
    return () => clearTimeout(t)
  }, [project, requestedProjectId, starting])

  useEffect(() => {
    let cancelled = false

    // An invite link opens an existing project. It must never show a selector:
    // the pair was decided when the owner created it, and offering a choice
    // would imply the invitee could change what they were invited to.
    if (requestedProjectId) {
      builderApi
        .get(requestedProjectId)
        .then((p) => {
          if (!cancelled) setProject(p)
        })
        .catch((err) => {
          if (!cancelled) handleOpenError(err)
        })
      return () => {
        cancelled = true
      }
    }

    Promise.all([
      builderApi.options(),
      authApi.getMe().catch(() => null),
    ])
      .then(([opts, me]) => {
        if (cancelled) return
        setOptions(opts)
        setSavedJurisdiction(me?.default_jurisdiction ?? null)
        setOptionsLoading(false)

        // Deep link from the dashboard. Validated against the options rather
        // than trusted, so a stale bookmark for a pair we no longer offer
        // lands on the selector with the list still correct — not on a 400.
        const city = opts.find((o) => o.jurisdiction === presetJurisdiction)
        const type = city?.permit_types.find((t) => t.id === presetPermitType)
        if (city && type) start(city.jurisdiction, type.id)
      })
      .catch((err) => {
        if (cancelled) return
        setOptionsLoading(false)
        handleOpenError(err)
      })

    return () => {
      cancelled = true
    }
  }, [])

  function start(jurisdiction: string, permitType: string) {
    setStarting(true)
    setStartError(null)
    builderApi
      .create(jurisdiction, permitType)
      .then((res) => {
        setProject(res.project)
        // Put the id in the URL. Without it a reload lands back on the
        // selector and offers to start a SECOND project, which reads as
        // having lost the first — the project was saved the whole time, but
        // the address bar was the only thing that knew which one it was.
        // `replace` so Back still leaves the builder rather than stepping
        // through a create the user cannot repeat.
        setSearchParams({ project: res.project.id }, { replace: true })
      })
      .catch((err) => {
        setStarting(false)
        const status = err?.response?.status
        if (status === 400) {
          // The pair is well-formed and not offered. The server's message
          // names what IS available in that city, so show it rather than a
          // generic failure — this is the branch the ADU fallback used to
          // make unreachable by quietly succeeding with the wrong checklist.
          setStartError(
            err?.response?.data?.detail ??
              'That combination is not available. Pick another permit type.',
          )
          return
        }
        handleOpenError(err)
      })
  }

  function handleOpenError(err: any) {
    const status = err?.response?.status
    if (status === 401) {
      // Every builder route requires auth as of 2026-08-18. Distinguished
      // from the flag-off case because the fixes are opposite: one is "sign
      // in", the other is "restart the backend differently".
      setNeedsAuth(true)
      return
    }
    if (status === 404 && requestedProjectId) {
      // A 404 on a specific id is deliberately indistinguishable from
      // "not shared with you" — see the backend's `_loaded`. Say both,
      // because the user cannot tell and guessing for them would be wrong.
      setError(
        'That project does not exist, or it is not shared with this ' +
          'account. If someone invited you, check you are signed in as the ' +
          'address they used.',
      )
      return
    }
    setError(
      status === 404
        ? 'The builder API is not mounted. Start the backend with ENABLE_PERMIT_BUILDER=true.'
        : (err?.message ?? 'Could not start a project.'),
    )
  }

  /**
   * Keep the newest message in view.
   *
   * There WAS a scroll here keyed on message count, and it looked right in the
   * code and wrong on screen: every turn left the newest reply clipped at the
   * bottom edge. The count changes when state lands, but the height changes
   * later — a turn appends a user bubble and an assistant reply whose envelope
   * block and trigger lines are still being laid out when the effect runs. So
   * it read a scrollHeight from before the tallest part existed and smoothly
   * scrolled to a target that was already stale.
   *
   * A ResizeObserver watches the actual rendered height instead of guessing
   * when it settles, which also covers late reflow from font loading and from
   * a long reply wrapping.
   *
   * `pinned` is what keeps this from being obnoxious: someone who has scrolled
   * up to re-read an earlier answer must not be yanked back down mid-sentence
   * every time the height changes. Scrolled away means they want to stay away.
   */
  const pinnedToBottom = useRef(true)

  useEffect(() => {
    const el = scrollRef.current
    if (!el) return

    const NEAR_BOTTOM_PX = 80
    const onScroll = () => {
      pinnedToBottom.current =
        el.scrollHeight - el.scrollTop - el.clientHeight < NEAR_BOTTOM_PX
    }
    el.addEventListener('scroll', onScroll, { passive: true })

    const observer = new ResizeObserver(() => {
      if (pinnedToBottom.current) {
        el.scrollTop = el.scrollHeight
      }
    })
    // Observe the CONTENT, not the viewport: the container is a fixed height,
    // so only its children changing size signals that there is more to show.
    for (const child of Array.from(el.children)) observer.observe(child)
    observer.observe(el)

    return () => {
      el.removeEventListener('scroll', onScroll)
      observer.disconnect()
    }
  }, [project?.id])

  useEffect(() => {
    // A new turn is always a reason to return to the bottom, even if the last
    // height change happened while the user was reading further up.
    pinnedToBottom.current = true
    const el = scrollRef.current
    if (!el) return
    el.scrollTop = el.scrollHeight
  }, [project?.messages.length])

  useEffect(() => {
    let cancelled = false
    builderApi
      .capabilities()
      .then((list) => {
        if (cancelled) return
        setCaps(Object.fromEntries(list.map((c) => [c.slot_id, c])))
      })
      // A missing capability map degrades to "no draft buttons", which is the
      // correct failure: the packet checklist still works, and nothing offers
      // an action the server might refuse.
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [])

  // A token can expire mid-session. Anything that comes back 401 sends the
  // user to the same sign-in screen rather than showing a raw axios message.
  function handleError(err: unknown) {
    if ((err as { response?: { status?: number } })?.response?.status === 401) {
      setNeedsAuth(true)
      return
    }
    setError((err as Error).message)
  }

  async function runDraft(slotId: string) {
    if (!project || drafting) return
    setDrafting(true)
    try {
      const res = await builderApi.draft(project.id, slotId)
      setProject(res.project)
      setActiveDraft(res.draft)
    } catch (err) {
      // A refusal is content, not a failure. Show who produces the sheet and
      // what they need rather than an error toast the user can only dismiss.
      const refusal = isNotDraftable(err)
      if (refusal) {
        setProducerCard({
          slot_id: refusal.slot_id,
          producer: refusal.producer,
          draftable: false,
          requires_seal: refusal.requires_seal,
          rationale: refusal.rationale,
          needs_from_you: refusal.needs_from_you,
        })
      } else {
        handleError(err)
      }
    } finally {
      setDrafting(false)
    }
  }

  async function acceptActive(name: string) {
    if (!project || !activeDraft || busy) return
    setBusy(true)
    try {
      const res = await builderApi.acceptDraft(project.id, activeDraft.slot_id, name)
      setProject(res.project)
      setActiveDraft(null)
      setHandoff(null)      // the outstanding list just changed
    } catch (err) {
      handleError(err)
    } finally {
      setBusy(false)
    }
  }

  async function rejectActive() {
    if (!project || !activeDraft || busy) return
    setBusy(true)
    try {
      const res = await builderApi.rejectDraft(project.id, activeDraft.slot_id)
      setProject(res.project)
      setActiveDraft(null)
    } catch (err) {
      handleError(err)
    } finally {
      setBusy(false)
    }
  }

  // Which slot the assign dialog is open for. `null` means closed.
  const [assignFor, setAssignFor] = useState<string | null>(null)
  // People already shared with, for the dialog's suggestion list. Fetched here
  // rather than lifted out of SharePanel: the panel owns this list for its own
  // reasons and hoisting it would couple two unrelated things to make an
  // autocomplete work. Refetched each time the dialog opens so a share added
  // moments ago is offered.
  const [knownPeople, setKnownPeople] = useState<ProjectShare[]>([])

  useEffect(() => {
    if (!assignFor || !project) return
    let cancelled = false
    shareApi
      .list(project.id)
      .then((r) => !cancelled && setKnownPeople(r.shares))
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [assignFor, project?.id])

  /**
   * Returns a message to show INSIDE the dialog, or null on success.
   *
   * The refusal path is the reason this returns instead of throwing: being
   * told "share it with them first" is only useful next to the field you have
   * to change, and the dialog stays open holding what you typed.
   */
  async function submitAssignment(
    slotId: string,
    email: string,
    note: string,
  ): Promise<string | null> {
    if (!project) return null
    try {
      await shareApi.assign(project.id, slotId, email, note)
      setProject(await builderApi.get(project.id))
      setAssignFor(null)
      return null
    } catch (err) {
      const detail = (err as { response?: { data?: { detail?: string } } })
        ?.response?.data?.detail
      if (detail) return detail
      handleError(err)
      return 'Could not assign that. Try again.'
    }
  }

  async function clearAssignment(slotId: string) {
    if (!project) return
    try {
      await shareApi.unassign(project.id, slotId)
      setProject(await builderApi.get(project.id))
    } catch (err) {
      handleError(err)
    } finally {
      setAssignFor(null)
    }
  }

  const fileInputRef = useRef<HTMLInputElement>(null)
  const [uploadSlot, setUploadSlot] = useState<string | null>(null)

  function pickFile(slotId: string) {
    setUploadSlot(slotId)
    fileInputRef.current?.click()
  }

  async function onFileChosen(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    e.target.value = ''            // so re-picking the same file still fires
    if (!file || !project || !uploadSlot) return
    setBusy(true)
    try {
      const res = await packetApi.uploadSlotFile(project.id, uploadSlot, file)
      setProject(await builderApi.get(project.id))
      if (res.owner_notified) setHandoff(null)
    } catch (err) {
      const detail = (err as { response?: { data?: { detail?: string } } })
        ?.response?.data?.detail
      if (detail) {
        window.alert(detail)
        return
      }
      handleError(err)
    } finally {
      setBusy(false)
      setUploadSlot(null)
    }
  }

  async function buildHandoff() {
    if (!project || busy) return
    setBusy(true)
    try {
      setHandoff(await builderApi.handoff(project.id))
    } catch (err) {
      handleError(err)
    } finally {
      setBusy(false)
    }
  }

  async function send() {
    const text = input.trim()
    if (!text || !project || busy) return
    setInput('')
    setBusy(true)
    try {
      const res = await builderApi.chat(project.id, text)
      setProject(res.project)
    } catch (err) {
      handleError(err)
    } finally {
      setBusy(false)
    }
  }

  if (needsAuth) {
    return (
      <div className="max-w-lg mx-auto px-6 py-24 text-center">
        <h1 className="text-xl font-semibold text-gray-900 dark:text-gray-50 mb-2">
          Sign in to use the permit builder
        </h1>
        <p className="text-sm text-gray-600 dark:text-zinc-400 mb-6">
          Projects belong to an account. A draft you accept is recorded against
          your sign-in, so the builder needs to know who you are before it will
          put anything in a packet under your name.
        </p>
        <Link
          to="/auth/signin"
          className="inline-flex items-center h-10 px-4 rounded-lg bg-blue-600 text-white text-sm font-medium hover:bg-blue-700 transition-colors"
        >
          Sign in
        </Link>
      </div>
    )
  }

  if (error) {
    return (
      <div className="max-w-2xl mx-auto px-6 py-20">
        <h1 className="text-xl font-semibold text-gray-900 dark:text-gray-50 mb-2">
          Permit builder unavailable
        </h1>
        <p className="text-sm text-gray-600 dark:text-zinc-400">{error}</p>
        {/* Including here. This is the screen an invitee lands on when a link
            has gone stale, and leaving them with an explanation and no exit is
            the worst place in the app to have no navigation. */}
        <Link
          to="/dashboard"
          className="inline-flex items-center gap-1 mt-5 text-[13px] text-blue-600 dark:text-blue-400 hover:underline"
        >
          <ChevronLeft size={14} />
          Back to your projects
        </Link>
      </div>
    )
  }

  // Nothing to open and nothing started yet: ask which project this is.
  if (!project && !requestedProjectId && !starting) {
    return (
      <StartProject
        options={options}
        loading={optionsLoading}
        error={startError}
        busy={starting}
        // The URL wins over the profile: a user who clicked through from a
        // dashboard card that named a city expects that city, even if their
        // account default is another one.
        initialJurisdiction={presetJurisdiction ?? savedJurisdiction}
        onStart={start}
      />
    )
  }

  if (!project) {
    return (
      <div className="flex flex-col items-center justify-center py-32 gap-3 px-6 text-center">
        <Loader2 className="animate-spin text-gray-400" size={20} />
        <p className="text-[12px] text-gray-500 dark:text-zinc-400">
          {requestedProjectId
            ? 'Opening the project…'
            : 'Setting up your permit project…'}
        </p>
        {slowStart && (
          <div className="max-w-sm space-y-2">
            <p className="text-[11px] leading-relaxed text-amber-700 dark:text-amber-400">
              This is taking longer than it should. The server may be waking up,
              or the connection dropped — nothing you typed has been lost,
              because the project has not started yet.
            </p>
            <button
              onClick={() => window.location.reload()}
              className="h-8 px-3 rounded-lg bg-blue-600 text-white text-[12px] font-medium hover:bg-blue-700"
            >
              Try again
            </button>
          </div>
        )}
      </div>
    )
  }

  /**
   * Has the user told us anything about THEIR project yet?
   *
   * The test is "does any fact come from something other than an assumption" —
   * a project fresh out of `create` carries exactly one fact, an ASSUMED
   * `unit_count`, and nothing else. The moment the user states a lot size or a
   * scope, a fact with a real source lands and the checklist is about them.
   *
   * An earlier version of this counted unresolved conditionals against a
   * hardcoded 5. That number was correct for Austin additions on the day it was
   * written and belonged to no jurisdiction in particular — it would have gone
   * quietly wrong the first time somebody added a conditional sheet, with the
   * only symptom being a summary card that never expanded. Provenance is
   * already on the wire and means the same thing everywhere.
   */
  const scopeKnown =
    forceFullList || project.facts.some((f) => f.source !== 'assumed')

  // Is there anything in the packet at all? Both the scan offer and the
  // confirm-your-assumptions warning are premature without this: a scan of
  // nothing costs money to be told everything is missing, and an assumption
  // is not worth challenging before the user has stated anything for it to
  // contradict. `unit_count` is ASSUMED from the moment the project exists,
  // so that panel fired on a blank page.
  // Every slot state AND its acceptance, in order. Any transition that changes
  // what a scan would read changes this string, and the readiness fetch
  // re-runs.
  //
  // The acceptance half is not decoration. Accepting a draft whose capability
  // is `satisfies_requirement=False` leaves the slot in `drafted` on purpose —
  // it is signed off and still not the filed sheet — so the state string did
  // not move and the panel never refetched. All three New York drafts are that
  // kind, so a tester accepted all three and the scan panel went on saying "2
  // accepted data sheets and 1 draft still awaiting your review" against a
  // database where all three were accepted.
  //
  // Before NYC had non-satisfying drafts, accepting always moved a slot to
  // CONFIRMED and this key always changed. The invalidation signal was
  // load-bearing on an invariant that quietly stopped being true.
  const packetKey = project.slots
    .map((sl) => `${sl.state}${sl.accepted_by ? ':a' : ''}`)
    .join('|')

  // May this person change the project? Owner and collaborator can; a viewer
  // cannot, and every write affordance must agree with that. The API already
  // enforced it — a viewer got 403 from chat and from drafting — but the UI
  // rendered the controls anyway, so the only way to discover the rule was to
  // press a button and be refused.
  const canWrite =
    project.your_role === 'owner' || project.your_role === 'collaborator'

  const hasContent = project.slots.some(
    (sl) =>
      sl.state === 'drafted' ||
      sl.state === 'provided' ||
      sl.state === 'confirmed',
  )

  const requiredSlots = project.slots.filter((s) => s.applicability === 'required')
  const otherSlots = project.slots.filter((s) => s.applicability !== 'required')
  const blocking = requiredSlots.filter((s) => s.blocks_submittal).length
  const triggered = project.triggers.filter((t) => t.status === 'triggered').length
  const unknownTriggers = project.triggers.filter((t) => t.status === 'unknown').length

  return (
    <div className="max-w-7xl mx-auto px-4 sm:px-6 py-6">
      {assignFor && project && (() => {
        const slot = project.slots.find((sl) => sl.id === assignFor)
        if (!slot) return null
        return (
          <AssignDialog
            slot={slot}
            current={project.assignments?.[assignFor]}
            shares={knownPeople}
            onCancel={() => setAssignFor(null)}
            onSubmit={(email, note) =>
              submitAssignment(assignFor, email, note)
            }
            onUnassign={() => void clearAssignment(assignFor)}
          />
        )
      })()}

      <input
        ref={fileInputRef}
        type="file"
        accept="application/pdf"
        className="hidden"
        onChange={(e) => void onFileChosen(e)}
      />
      {/* The way out. The builder had none: once you were in the editor the
          only exits were the browser back button and editing the URL, which
          is a poor thing to discover about an app that autosaves. */}
      <Link
        to="/dashboard"
        className="inline-flex items-center gap-1 mb-3 text-[12px] text-gray-500 dark:text-zinc-400 hover:text-gray-900 dark:hover:text-gray-100 transition-colors"
      >
        <ChevronLeft size={14} />
        All projects
      </Link>

      <div className="mb-5 flex items-start justify-between gap-4">
        <div className="min-w-0">
          <div className="flex items-center gap-2 mb-1">
            <ProjectTitle
              project={project}
              canWrite={canWrite}
              onRenamed={setProject}
            />
            {/* Was "experimental" here and nothing at all in the navbar or on
                the landing page, which is two different claims about one
                feature and no way to discover it. One badge, one word,
                everywhere the builder is named. */}
            <BetaBadge />
          </div>
          {/* Both labels come off the payload. This line read "Austin, TX ·
              residential addition & alteration · R- 434" as literal JSX for
              every project in every city. */}
          <p className="text-xs text-gray-500 dark:text-zinc-400">
            {project.jurisdiction_label} · {project.permit_type_label}
          </p>
        </div>
        <button
          onClick={() => void buildHandoff()}
          disabled={busy}
          className="shrink-0 inline-flex items-center gap-1.5 h-9 px-3 rounded-lg border border-gray-200 dark:border-zinc-700 text-sm font-medium text-gray-700 dark:text-zinc-200 hover:bg-gray-50 dark:hover:bg-zinc-900 disabled:opacity-40 transition-colors"
          title="Generate the separate file you send to your engineer or designer"
        >
          <Share2 size={14} />
          Handoff file
        </button>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-[1fr_400px] gap-5 items-start">
        {/* ── Chat ─────────────────────────────────────────────────────── */}
        <div className="flex flex-col rounded-xl border border-gray-200 dark:border-zinc-800 bg-white dark:bg-zinc-950 overflow-hidden h-[calc(100vh-220px)] min-h-[440px]">
          <div ref={scrollRef} className="flex-1 overflow-y-auto p-4 space-y-4">
            {project.messages.map((m, i) => (
              <div
                key={i}
                className={m.role === 'user' ? 'flex justify-end' : 'flex justify-start'}
              >
                <div
                  className={`max-w-[85%] rounded-xl px-3.5 py-2.5 text-sm leading-relaxed ${
                    m.role === 'user'
                      ? 'bg-blue-600 text-white'
                      : 'bg-gray-50 dark:bg-zinc-900 text-gray-800 dark:text-zinc-200'
                  }`}
                >
                  <RichText text={m.content} />
                </div>
              </div>
            ))}
            {busy && (
              <div className="flex justify-start">
                <div className="rounded-xl px-3.5 py-2.5 bg-gray-50 dark:bg-zinc-900">
                  <Loader2 className="animate-spin text-gray-400" size={14} />
                </div>
              </div>
            )}
          </div>

          <div className="border-t border-gray-200 dark:border-zinc-800 p-3">
            <div className="flex items-end gap-2">
              <textarea
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault()
                    void send()
                  }
                }}
                rows={2}
                disabled={!canWrite}
                placeholder={
                  canWrite
                    ? "Describe the project — address, lot size, year built, what you're adding…"
                    : 'View-only access — you can read the packet and deliver sheets assigned to you.'
                }
                className="flex-1 resize-none rounded-lg border border-gray-200 dark:border-zinc-700 bg-white dark:bg-zinc-900 px-3 py-2 text-sm text-gray-900 dark:text-gray-100 placeholder:text-gray-400 dark:placeholder:text-zinc-600 focus:outline-none focus:ring-2 focus:ring-blue-500/40"
              />
              <button
                onClick={() => void send()}
                disabled={busy || !input.trim() || !canWrite}
                className="shrink-0 h-9 px-3 rounded-lg bg-blue-600 text-white text-sm font-medium disabled:opacity-40 hover:bg-blue-700 transition-colors inline-flex items-center gap-1.5"
              >
                <Send size={14} />
                Send
              </button>
            </div>
          </div>
        </div>

        {/* ── Live packet state ────────────────────────────────────────── */}
        <div className="space-y-4">
          <NextAction
            project={project}
            caps={caps}
            onDraft={(id) => void runDraft(id)}
          />

          <section className="rounded-xl border border-gray-200 dark:border-zinc-800 p-4">
            <div className="flex items-baseline justify-between mb-2">
              <h2 className="text-xs font-semibold uppercase tracking-wide text-gray-500 dark:text-zinc-400">
                Packet
              </h2>
              <span className="text-xs tabular-nums text-gray-500 dark:text-zinc-400">
                {Math.round(project.completeness * 100)}%
              </span>
            </div>
            <div className="h-1.5 rounded-full bg-gray-100 dark:bg-zinc-800 overflow-hidden mb-2">
              <div
                className="h-full rounded-full bg-blue-600 transition-all"
                style={{ width: `${project.completeness * 100}%` }}
              />
            </div>
            {/* The count is true everywhere. The sentence after it was
                Austin's intake policy, rendered for every project in every
                city — so it now comes from the payload and is null for the
                three cities where nobody has verified what intake does. No
                note, no claim. */}
            <p className="text-[11px] text-gray-500 dark:text-zinc-400">
              {blocking} document{blocking === 1 ? '' : 's'} still required.
              {project.intake_note ? ` ${project.intake_note}` : ''}
            </p>
          </section>

          {!scopeKnown ? (
            <GettingStarted
              slots={project.slots}
              caps={caps}
              onShowAll={() => setForceFullList(true)}
            />
          ) : (
          <section className="rounded-xl border border-gray-200 dark:border-zinc-800 p-4">
            <h2 className="text-xs font-semibold uppercase tracking-wide text-gray-500 dark:text-zinc-400 mb-2">
              Required documents
            </h2>
            <div className="divide-y divide-gray-100 dark:divide-zinc-900">
              {requiredSlots.map((s) => (
                <SlotRow
                  key={s.id}
                  slot={s}
                  capability={caps[s.id]}
                  onDraft={(id) => void runDraft(id)}
                  onShowProducer={setProducerCard}
                  drafting={drafting}
                  assignment={project.assignments?.[s.id]}
                  onAssign={(id) => setAssignFor(id)}
                  canAssign={project.your_role === 'owner'}
                  onUpload={pickFile}
                  canDraft={canWrite}
                  canDeliver={
                    project.your_role === 'owner' ||
                    project.your_role === 'collaborator' ||
                    !!project.assignments?.[s.id]
                  }
                />
              ))}
            </div>
            {otherSlots.length > 0 && (
              <>
                <h3 className="text-[11px] font-semibold uppercase tracking-wide text-gray-400 dark:text-zinc-500 mt-4 mb-1">
                  Depends on scope
                </h3>
                <div className="divide-y divide-gray-100 dark:divide-zinc-900">
                  {otherSlots.map((s) => (
                    <SlotRow
                  key={s.id}
                  slot={s}
                  capability={caps[s.id]}
                  onDraft={(id) => void runDraft(id)}
                  onShowProducer={setProducerCard}
                  drafting={drafting}
                  assignment={project.assignments?.[s.id]}
                  onAssign={(id) => setAssignFor(id)}
                  canAssign={project.your_role === 'owner'}
                  onUpload={pickFile}
                  canDraft={canWrite}
                  canDeliver={
                    project.your_role === 'owner' ||
                    project.your_role === 'collaborator' ||
                    !!project.assignments?.[s.id]
                  }
                />
                  ))}
                </div>
              </>
            )}
            <p className="text-[10px] text-gray-400 dark:text-zinc-600 mt-3 break-all">
              from {project.checklist_source.split('/').slice(-3).join('/')}
            </p>
          </section>
          )}

          <DocumentsPanel
            project={project}
            canWrite={canWrite}
            onChanged={() => {
              // Refetch rather than patch in place: changing what a document
              // covers moves slot states and completeness, and the server is
              // the one that knows both.
              void builderApi.get(project.id).then(setProject).catch(handleError)
            }}
            onError={handleError}
          />

          {hasContent && (
            <SubmitPanel
              projectId={project.id}
              canSubmit={project.your_role === 'owner'}
              packetKey={packetKey}
              onError={handleError}
            />
          )}

          {/* Values the builder supplied rather than the user.

              This panel was a full amber card headed "CONFIRM BEFORE
              SUBMITTING" listing "unit count = 1 (assumed)" — alarm styling
              around a variable dump, competing for attention with every real
              warning on the page while telling the user nothing they could
              act on. It is not an error state: it is the builder showing its
              working, which is the most trustworthy thing on the screen if it
              looks like it belongs there.

              So: the neutral card the other sections use, the same phrasing
              the chat reads back, the provenance as a quiet chip, and the
              note that says why it matters and how to change it. */}
          {scopeKnown && project.unconfirmed_facts.length > 0 && (
            <section className="rounded-xl border border-gray-200 dark:border-zinc-800 bg-white dark:bg-zinc-950 p-4">
              <div className="flex items-baseline justify-between gap-2 mb-1">
                <h2 className="text-xs font-semibold uppercase tracking-wide text-gray-500 dark:text-zinc-400">
                  Filled in for you
                </h2>
                <span className="text-[10px] text-gray-400 dark:text-zinc-600">
                  {project.unconfirmed_facts.length} to check
                </span>
              </div>
              <p className="text-[11px] leading-relaxed text-gray-500 dark:text-zinc-500 mb-3">
                Nobody stated these — say the real value in the chat and I'll
                update the packet.
              </p>
              <ul className="divide-y divide-gray-100 dark:divide-zinc-800/60">
                {project.unconfirmed_facts.map((f) => (
                  <li key={f.key} className="py-2.5 first:pt-0 last:pb-0">
                    <div className="flex items-baseline gap-2">
                      {/* The same phrasing the chat reads back, which is
                          written mid-sentence ("Got it — 1 dwelling unit").
                          On its own line it wants a capital; taking it in CSS
                          keeps one source of wording for both surfaces. */}
                      <span className="text-[12px] font-medium text-gray-800 dark:text-zinc-200 first-letter:uppercase">
                        {f.reading}
                      </span>
                      <span className="shrink-0 px-1.5 py-px rounded text-[9px] font-medium uppercase tracking-wide bg-amber-100 dark:bg-amber-950/40 text-amber-700 dark:text-amber-500">
                        {f.source}
                      </span>
                    </div>
                    {f.note && (
                      <p className="mt-0.5 text-[11px] leading-relaxed text-gray-500 dark:text-zinc-500">
                        {f.note}
                      </p>
                    )}
                  </li>
                ))}
              </ul>
            </section>
          )}

          <SharePanel projectId={project.id} onError={handleError} />

          <Collapsible
            title="Zoning envelope"
            summary={
              project.envelope.blocked
                ? 'needs more inputs'
                : `FAR ${project.envelope.far_percent.toFixed(1)}%`
            }
          >

              {project.envelope.blocked ? (
                <p className="text-[11px] text-gray-400 dark:text-zinc-500">
                  Needs {project.envelope.missing_inputs.join(', ').replace(/_/g, ' ')}.
                </p>
              ) : (
                <>
                  <LotDiagram envelope={project.envelope} />
                  <div className="flex items-baseline justify-between mb-2 mt-2 pt-2 border-t border-gray-100 dark:border-zinc-900">
                    <span className="text-xs text-gray-500 dark:text-zinc-400">
                      FAR
                    </span>
                    <span className="text-sm font-semibold tabular-nums text-gray-900 dark:text-gray-100">
                      {project.envelope.far_percent.toFixed(1)}%
                    </span>
                  </div>
                  <div className="divide-y divide-gray-100 dark:divide-zinc-900">
                    {project.envelope.checks.map((c) => (
                      <EnvelopeRow key={c.name} check={c} />
                    ))}
                  </div>
                  {project.envelope.warnings.length > 0 && (
                    <ul className="mt-3 space-y-1.5">
                      {project.envelope.warnings.map((w, i) => (
                        <li
                          key={i}
                          className="text-[11px] leading-snug text-gray-500 dark:text-zinc-400"
                        >
                          {w}
                        </li>
                      ))}
                    </ul>
                  )}
                </>
              )}
          </Collapsible>

          <Collapsible
            title="Reviews triggered"
            summary={`${triggered} of ${project.triggers.length}${
              unknownTriggers > 0 ? ` · ${unknownTriggers} unknown` : ''
            }`}
          >

              <p className="text-[11px] text-gray-400 dark:text-zinc-500 mb-2">
                {triggered} of {project.triggers.length} triggered
                {unknownTriggers > 0 && ` · ${unknownTriggers} still unknown`}
              </p>
              <div className="divide-y divide-gray-100 dark:divide-zinc-900">
                {project.triggers.map((t) => (
                  <TriggerRow key={t.key} trigger={t} />
                ))}
              </div>
          </Collapsible>

          {handoff && (
            <section className="rounded-xl border border-blue-200 dark:border-blue-900/40 bg-blue-50/40 dark:bg-blue-950/10 p-4">
              <div className="flex items-start justify-between gap-2 mb-2">
                <h2 className="text-xs font-semibold uppercase tracking-wide text-blue-700 dark:text-blue-400">
                  Handoff file
                </h2>
                <button
                  onClick={() => setHandoff(null)}
                  className="text-gray-400 hover:text-gray-600 shrink-0"
                >
                  <X size={13} />
                </button>
              </div>
              <p className="text-[11px] text-gray-600 dark:text-zinc-300 leading-relaxed mb-2">
                {handoff.outstanding_items} item
                {handoff.outstanding_items === 1 ? '' : 's'} for someone else to
                produce
                {handoff.sealed_items > 0 &&
                  `, ${handoff.sealed_items} needing a professional seal`}
                . {handoff.drafts_included} draft
                {handoff.drafts_included === 1 ? '' : 's'} included as data.
              </p>
              <div className="space-y-1 mb-2">
                {handoff.items.slice(0, 6).map((i) => (
                  <div key={i.slot_id} className="flex items-baseline gap-2">
                    <span className="text-[10px] shrink-0 w-14 text-gray-500 dark:text-zinc-400">
                      {PRODUCER_LABEL[i.producer]}
                    </span>
                    <span className="text-[11px] text-gray-700 dark:text-zinc-300 truncate">
                      {i.name}
                      {i.requires_seal && (
                        <span className="text-red-600/70 dark:text-red-400/70">
                          {' '}
                          · seal
                        </span>
                      )}
                    </span>
                  </div>
                ))}
                {handoff.items.length > 6 && (
                  <div className="text-[10px] text-gray-400 dark:text-zinc-500 pl-16">
                    + {handoff.items.length - 6} more in the file
                  </div>
                )}
              </div>
              {/* A download, not a path. The comment here used to say these
                  routes were unauthenticated and dev-only — true once, and not
                  since every builder route took get_current_user. Printing a
                  server path meant the file this whole screen exists to produce
                  could not be obtained, which a tester reported as the button
                  doing nothing. */}
              <button
                onClick={() =>
                  void builderApi
                    .downloadHandoff(project.id, `${project.display_name} — handoff.pdf`)
                    .catch(handleError)
                }
                className="inline-flex items-center gap-1.5 h-8 px-3 rounded-lg bg-blue-600 hover:bg-blue-700 text-white text-xs font-medium transition-colors"
              >
                <Share2 size={13} />
                Download handoff PDF
              </button>
            </section>
          )}
        </div>
      </div>

      {activeDraft && (
        <DraftReview
          draft={activeDraft}
          busy={busy}
          onAccept={(name) => void acceptActive(name)}
          onReject={() => void rejectActive()}
          onClose={() => setActiveDraft(null)}
        />
      )}
      {producerCard && (
        <ProducerCard
          capability={producerCard}
          onClose={() => setProducerCard(null)}
        />
      )}
    </div>
  )
}
