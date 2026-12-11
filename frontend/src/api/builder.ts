import { apiClient } from './client'

// AI-assisted permit builder — EXPERIMENTAL.
//
// These endpoints only exist when the backend runs with
// ENABLE_PERMIT_BUILDER=true. A 404 here means the flag is off, not that the
// request was malformed — the UI says so rather than showing a generic error,
// because "turn the flag on" is a very different fix from "retry".

/** One saved project, as it appears on a list. Exported for the selector too. */
export interface BuilderProjectSummary {
  id: string
  /** What the owner typed, or null. */
  name: string | null
  /** What to show. Resolved server-side: name -> site address -> permit type. */
  display_name: string
  jurisdiction: string
  permit_type: string
  jurisdiction_label: string
  permit_type_label: string
  /** Null when the checklist for this pair is unavailable — unknown, not zero. */
  documents_total: number | null
  documents_ready: number
  updated_at: string
  created_at: string
  owned: boolean
}

export interface BuilderPermitTypeOption {
  id: string
  label: string
}

export interface BuilderJurisdictionOption {
  jurisdiction: string
  label: string
  permit_types: BuilderPermitTypeOption[]
}

export type FactSource = 'assumed' | 'derived' | 'gis' | 'document' | 'user'

export interface BuilderFact {
  key: string
  value: unknown
  source: FactSource
  trusted: boolean
  note: string
}

export type SlotState =
  | 'empty'
  | 'asked'
  | 'drafted'
  | 'provided'
  | 'confirmed'
  | 'not_applicable'

export type Applicability = 'required' | 'unresolved' | 'not_required'

export interface BuilderSlot {
  id: string
  name: string
  severity: string
  description: string
  applicability: Applicability
  state: SlotState
  condition: string | null
  draftable: boolean
  blocks_submittal: boolean
  content: string | null
  rationale: string
  /** Who accepted the draft on this slot, if anyone. */
  accepted_by: string | null
  /**
   * Accepted AND still outstanding — a schematic somebody signed off that is
   * not the sheet that gets filed.
   *
   * A field rather than something each panel sniffs out of `rationale`. The
   * row read the prose and got this right; the next-action card did not read
   * it and told people to accept a sheet they had already accepted.
   */
  accepted_but_unsatisfying: boolean
}

export type TriggerStatus = 'triggered' | 'not_triggered' | 'unknown'

export interface BuilderTrigger {
  key: string
  name: string
  status: TriggerStatus
  reason: string
  resolves_with: string[]
}

export interface EnvelopeCheck {
  name: string
  proposed: number
  limit: number
  unit: string
  // null means the check could not be evaluated. It is NOT a pass — the
  // backend's `clears` is false whenever any check is null.
  passes: boolean | null
  note: string
  headroom: number
}

export interface BuilderEnvelope {
  blocked: boolean
  missing_inputs: string[]
  lot_area_sqft: number
  unit_count: number
  subchapter_f_applies: boolean
  far_percent: number
  far_percent_per_unit: number[]
  gfa_allowance_sqft: number
  clears: boolean
  checks: EnvelopeCheck[]
  warnings: string[]
}

export interface BuilderMessage {
  role: 'user' | 'assistant'
  content: string
  at: string
}

/**
 * One requirement a document satisfies — or is offered as satisfying.
 *
 * `source` is the seam between step A and step B. "user" means a person said
 * this document covers this requirement, and only that satisfies it.
 * "suggested" means a classifier proposed it: an offer, rendered as one, until
 * somebody confirms. Nothing produces suggestions yet.
 */
export interface DocumentAssociation {
  slot_id: string
  source: 'user' | 'suggested'
  created_at: string
}

/** An attached file, with every requirement it covers. */
export interface BuilderDocument {
  document_id: string
  filename: string
  size_bytes: number
  created_at: string
  satisfies: DocumentAssociation[]
  /** Suggestions this person has already rejected. Not offered again. */
  dismissed: string[]
}

export interface BuilderProject {
  id: string
  jurisdiction: string
  permit_type: string
  /** What the owner typed, or null. Bind the rename input to THIS. */
  name: string | null
  /** What to show. name -> site address -> permit type, resolved server-side. */
  display_name: string
  /** "Austin, TX". Resolved server-side — do not keep a slug map here. */
  jurisdiction_label: string
  /** "New Construction / Addition". Likewise. */
  permit_type_label: string
  /** One sourced sentence about this city's intake, or null if none is written. */
  intake_note: string | null
  created_at: string
  checklist_source: string
  completeness: number
  facts: BuilderFact[]
  unconfirmed_facts: Array<{
    key: string
    value: unknown
    source: string
    note: string
    /** Human phrasing, resolved server-side — the same words the chat uses. */
    reading: string
  }>
  slots: BuilderSlot[]
  triggers: BuilderTrigger[]
  envelope: BuilderEnvelope
  next_questions: string[]
  /** The question the chat asked last, so the rail cannot disagree with it. */
  pending_question: string | null
  messages: BuilderMessage[]
  /** `{slot_id: {assignee_email, note}}`. Present on GET, not on chat. */
  assignments?: Record<string, SlotAssignment>
  /** Attached files, one entry each, with the requirements they cover. */
  documents?: BuilderDocument[]
  your_role?: ProjectRole
}

export interface ChatResult {
  reply: string
  project: BuilderProject
}

// ── Gated drafting ──────────────────────────────────────────────────────────
//
// The builder proposes; a named human disposes. A draft is never part of the
// packet until someone accepts it by name, and sheets that legally need a seal
// are refused outright rather than drafted badly.

export type Producer =
  | 'builder'
  | 'designer'
  | 'engineer'
  | 'surveyor'
  | 'arborist'
  | 'trade'
  | 'applicant'
  | 'authority'

export interface DraftCapability {
  slot_id: string
  producer: Producer
  draftable: boolean
  requires_seal: boolean
  rationale: string
  needs_from_you: string[]
}

export type DraftStatus = 'proposed' | 'accepted' | 'rejected'

export interface DraftBlock {
  type: 'table' | 'notes'
  header?: string[]
  rows?: string[][]
  lines?: string[]
}

export interface BuilderDraft {
  slot_id: string
  title: string
  blocks: DraftBlock[]
  derived_from: string[]
  /** `reading` is the backend's sentence for the assumption — show that, not
   *  the raw key/value pair, which renders as "building footprint sqft = null". */
  assumptions: Array<{ key: string; value: unknown; reading?: string }>
  verify_before_submitting: string[]
  status: DraftStatus
  accepted_by: string
  accepted_at: string | null
  schematic_only: boolean
  rests_on_assumptions: boolean
}

export interface DraftResult {
  draft: BuilderDraft
  project: BuilderProject
}

/**
 * A refusal, unpacked from the 422 body.
 *
 * Deliberately typed as a first-class result rather than an error the UI
 * swallows: "a Texas PE seals this, and here is what they need from you" is
 * content to render, not a failure to retry.
 */
export interface NotDraftable {
  reason: 'not_draftable'
  slot_id: string
  producer: Producer
  requires_seal: boolean
  rationale: string
  needs_from_you: string[]
}

export interface HandoffItem {
  slot_id: string
  name: string
  producer: Producer
  requires_seal: boolean
  needs_from_you: string[]
}

export interface HandoffResult {
  path: string
  outstanding_items: number
  sealed_items: number
  items: HandoffItem[]
  drafts_included: number
}

export function isNotDraftable(err: unknown): NotDraftable | null {
  const detail = (err as { response?: { status?: number; data?: { detail?: unknown } } })
    ?.response
  if (detail?.status !== 422) return null
  const body = detail.data?.detail as NotDraftable | undefined
  return body?.reason === 'not_draftable' ? body : null
}

export const builderApi = {
  /**
   * The cities and permit types the builder can actually serve.
   *
   * Deliberately fetched rather than hardcoded here. The naive cross product
   * is 48 pairs and only 16 are real — the rest used to resolve to that city's
   * ADU checklist, so a homeowner picking "Austin / bathroom remodel" would
   * have been handed an ADU document list under Austin's name. A list in this
   * file would be a second place to forget, and it would drift from the
   * backend the first time a city gained a permit type.
   */
  async options(): Promise<BuilderJurisdictionOption[]> {
    const { data } = await apiClient.get<{ options: BuilderJurisdictionOption[] }>(
      '/builder/options',
    )
    return data.options
  },

  /** Saved projects the user can reopen, newest activity first. */
  async list(): Promise<BuilderProjectSummary[]> {
    const { data } = await apiClient.get<{ projects: BuilderProjectSummary[] }>(
      '/builder/projects',
    )
    return data.projects
  },

  /** Name a project. An empty string clears it back to the derived name. */
  async rename(projectId: string, name: string): Promise<BuilderProject> {
    const { data } = await apiClient.put<BuilderProject>(
      `/builder/projects/${projectId}/name`,
      { name },
    )
    return data
  },

  async create(
    jurisdiction = 'austin',
    permitType = 'addition',
  ): Promise<ChatResult> {
    const { data } = await apiClient.post<ChatResult>('/builder/projects', {
      jurisdiction,
      permit_type: permitType,
    })
    return data
  },

  async get(projectId: string): Promise<BuilderProject> {
    const { data } = await apiClient.get<BuilderProject>(
      `/builder/projects/${projectId}`,
    )
    return data
  },

  async chat(projectId: string, message: string): Promise<ChatResult> {
    const { data } = await apiClient.post<ChatResult>(
      `/builder/projects/${projectId}/chat`,
      { message },
    )
    return data
  },

  async capabilities(): Promise<DraftCapability[]> {
    const { data } = await apiClient.get<{ capabilities: DraftCapability[] }>(
      '/builder/capabilities',
    )
    return data.capabilities
  },

  /** Throws on refusal; unpack with `isNotDraftable`. */
  async draft(projectId: string, slotId: string): Promise<DraftResult> {
    const { data } = await apiClient.post<DraftResult>(
      `/builder/projects/${projectId}/draft/${slotId}`,
    )
    return data
  },

  async acceptDraft(
    projectId: string,
    slotId: string,
    acceptedBy: string,
  ): Promise<DraftResult> {
    const { data } = await apiClient.post<DraftResult>(
      `/builder/projects/${projectId}/draft/${slotId}/accept`,
      { accepted_by: acceptedBy },
    )
    return data
  },

  async rejectDraft(
    projectId: string,
    slotId: string,
    reason = '',
  ): Promise<DraftResult> {
    const { data } = await apiClient.post<DraftResult>(
      `/builder/projects/${projectId}/draft/${slotId}/reject`,
      { reason },
    )
    return data
  },

  async handoff(projectId: string): Promise<HandoffResult> {
    const { data } = await apiClient.post<HandoffResult>(
      `/builder/projects/${projectId}/handoff`,
    )
    return data
  },

  /**
   * Download the handoff PDF.
   *
   * The panel used to print the server-side path instead, which meant the one
   * file the builder exists to produce could not actually be obtained — a
   * tester read that as the Handoff button doing nothing.
   *
   * Fetched as a blob rather than linked directly, because the route needs the
   * Authorization header that a plain <a href> cannot send.
   */
  /**
   * Set which requirements a document satisfies.
   *
   * Send the full list — adding and removing are the same call, so a
   * half-applied change is not representable. Confirming a suggestion is
   * including its slot here, which is what makes it the person's own claim.
   */
  async setDocumentSlots(
    projectId: string,
    documentId: string,
    slotIds: string[],
  ): Promise<{ documents: BuilderDocument[]; completeness: number }> {
    const { data } = await apiClient.put<{
      documents: BuilderDocument[]
      completeness: number
    }>(`/builder/projects/${projectId}/documents/${documentId}/slots`, {
      slot_ids: slotIds,
    })
    return data
  },

  /** Reject a suggested association so it is not offered again. */
  async dismissSuggestion(
    projectId: string,
    documentId: string,
    slotId: string,
  ): Promise<{ documents: BuilderDocument[] }> {
    const { data } = await apiClient.delete<{ documents: BuilderDocument[] }>(
      `/builder/projects/${projectId}/documents/${documentId}/suggestions/${slotId}`,
    )
    return data
  },

  async downloadHandoff(projectId: string, filename: string): Promise<void> {
    const { data } = await apiClient.get<Blob>(
      `/builder/projects/${projectId}/handoff/file`,
      { responseType: 'blob' },
    )
    const url = URL.createObjectURL(data)
    try {
      const a = document.createElement('a')
      a.href = url
      a.download = filename
      document.body.appendChild(a)
      a.click()
      a.remove()
    } finally {
      URL.revokeObjectURL(url)
    }
  },
}

// ── Sharing ─────────────────────────────────────────────────────────────────
//
// A project has one owner and any number of shares, granted by email address.
// The invitee needs an account on that address with the address VERIFIED —
// an invite goes to an address, and holding it has to be proven.

export type ProjectRole = 'owner' | 'collaborator' | 'viewer'

export interface ProjectShare {
  email: string
  role: 'collaborator' | 'viewer'
  created_at: string
  /** Whether they have ever actually opened it. False + an expiry usually
   *  means the address was wrong. */
  opened: boolean
  /** Null once opened — a claimed share no longer expires. */
  expires_at: string | null
}

export interface SlotAssignment {
  assignee_email: string
  note: string
  completed: boolean
  completed_at: string | null
}

export interface ReviewReadiness {
  attached_documents: number
  /** Accepted drafts render into the packet too; the scan reads both. */
  accepted_draft_sheets: number
  /** Drafts nobody has reviewed. Excluded from the scan, named so the UI can say which. */
  unreviewed_drafts: string[]
  can_submit: boolean
  missing_required: string[]
  completeness: number
  note: string
}

export interface SubmitResult {
  review_id: string
  scan_type: 'light' | 'deep'
  documents: number
  checkout_url: string | null
  missing_required: string[]
}

export interface SharesResult {
  your_role: ProjectRole
  can_share: boolean
  shares: ProjectShare[]
}

export interface ProjectScan {
  review_id: string
  scan_type: 'light' | 'deep'
  status: 'pending_payment' | 'queued' | 'processing' | 'completed' | 'failed'
  readiness_score: number | null
  /** The band the backend put this score in. Prefer it over re-deriving from
   *  the number: only the backend can see whether a blocker caps the band. */
  readiness_label: string | null
  correction_risk: string | null
  documents: number
  created_at: string | null
}

export interface ScansResult {
  scans: ProjectScan[]
  /** The most recent scan that actually produced a score — not merely the most
   *  recent scan, which may still be queued or have failed. */
  latest_scored: ProjectScan | null
}

export const packetApi = {
  /** Attaching the document is also how an assignment is completed. */
  /**
   * Attach a document to one requirement, and optionally to others it covers.
   *
   * `alsoSatisfies` exists because one sheet routinely covers several
   * requirements — a small residential set puts the site plan, the floor plans
   * and a foundation detail on one page — and crediting only the slot the
   * upload was addressed to left the rest outstanding.
   */
  async uploadSlotFile(
    projectId: string,
    slotId: string,
    file: File,
    alsoSatisfies: string[] = [],
  ): Promise<{ filename: string; owner_notified: boolean; project: BuilderProject }> {
    const form = new FormData()
    form.append('file', file)
    if (alsoSatisfies.length) {
      form.append('also_satisfies', alsoSatisfies.join(','))
    }
    const { data } = await apiClient.post(
      `/builder/projects/${projectId}/slots/${slotId}/file`,
      form,
      { headers: { 'Content-Type': 'multipart/form-data' } },
    )
    return data
  },

  async scans(projectId: string): Promise<ScansResult> {
    const { data } = await apiClient.get<ScansResult>(
      `/builder/projects/${projectId}/scans`,
    )
    return data
  },

  async readiness(projectId: string): Promise<ReviewReadiness> {
    const { data } = await apiClient.get<ReviewReadiness>(
      `/builder/projects/${projectId}/review-readiness`,
    )
    return data
  },

  async submitForReview(
    projectId: string,
    scanType: 'light' | 'deep',
  ): Promise<SubmitResult> {
    const { data } = await apiClient.post<SubmitResult>(
      `/builder/projects/${projectId}/submit-for-review`,
      { scan_type: scanType },
    )
    return data
  },
}

export const shareApi = {
  async list(projectId: string): Promise<SharesResult> {
    const { data } = await apiClient.get<SharesResult>(
      `/builder/projects/${projectId}/shares`,
    )
    return data
  },

  async add(
    projectId: string,
    email: string,
    role: 'collaborator' | 'viewer',
  ): Promise<{
    email: string
    role: string
    /** False when the grant was recorded but the mail did not go out. */
    invite_sent: boolean
    needs_verification: boolean
    note: string
  }> {
    const { data } = await apiClient.post(
      `/builder/projects/${projectId}/shares`,
      { email, role },
    )
    return data
  },

  async assign(
    projectId: string,
    slotId: string,
    email: string,
    note = '',
  ): Promise<SlotAssignment> {
    const { data } = await apiClient.put(
      `/builder/projects/${projectId}/slots/${slotId}/assignment`,
      { email, note },
    )
    return data
  },

  async unassign(projectId: string, slotId: string): Promise<void> {
    await apiClient.delete(
      `/builder/projects/${projectId}/slots/${slotId}/assignment`,
    )
  },

  async revoke(projectId: string, email: string): Promise<void> {
    await apiClient.delete(
      `/builder/projects/${projectId}/shares/${encodeURIComponent(email)}`,
    )
  },
}
