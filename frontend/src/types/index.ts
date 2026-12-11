export type ReviewStatus =
  | 'pending_payment'
  | 'queued'
  | 'processing'
  | 'completed'
  | 'failed'

export type Severity = 'critical' | 'high' | 'medium' | 'low'
export type FindingStatus = 'missing' | 'present' | 'ambiguous' | 'inconsistent'

export interface Finding {
  agent: string
  title: string
  description: string
  severity: Severity
  status: FindingStatus
  evidence?: string
  confidence: number
}

export interface Scores {
  readiness_score: number
  readiness_label: string
  correction_risk: string
  confidence: string
}

export interface Review {
  review_id: string
  status: ReviewStatus
  permit_type: string
  jurisdiction?: string | null
  address: string
  scan_type: 'light' | 'deep'
  rescan_count: number
  created_at: string
  updated_at: string
  scores?: Scores
  error_count?: number
  has_outcome?: boolean
  city_result?: CityResult | null
  outcome?: Outcome
  report?: Report | null
}

export interface ScoreBreakdown {
  starting_score: number
  deductions: Array<{
    finding_title: string
    weighted_deduction: number
    agent: string
    agent_weight: number
    confidence: number
    severity: string
  }>
  final_score: number
  blockers_count: number
  high_count: number
  medium_count: number
}

export interface PacketSummary {
  files_uploaded: number
  total_pages: number
  sheet_types_found: string[]
  forms_detected: string[]
  ocr_pages: number
}

export interface FieldSummaryEntry {
  found: boolean
  consistent: boolean
  occurrence_count: number
}

export interface Report {
  review_id: string
  generated_at: string
  permit_type: string
  address: string
  scores: Scores
  executive_summary: string
  submission_blockers: Finding[]
  high_risk_issues: Finding[]
  medium_risk_issues: Finding[]
  detected_documents: Finding[]
  missing_documents: Finding[]
  field_issues: Finding[]
  policy_citations: Finding[]
  packet_summary: PacketSummary
  field_summary: Record<string, FieldSummaryEntry>
  score_breakdown: ScoreBreakdown
  disclaimer: string
  /** Canonical city slug for this review, or null on legacy rows. */
  jurisdiction?: string | null
  /** "Austin, TX". Resolved server-side; the page must not map slugs itself. */
  jurisdiction_label?: string
}

export interface ReportResponse {
  review_id: string
  status: ReviewStatus
  report?: Report
}

export interface ScanHistoryEntry {
  scan_number: number
  completed_at: string
  readiness_score: number | null
  /** The band the backend put this score in — only it can see a blocker. */
  readiness_label: string | null
  correction_risk: string | null
  confidence_score: string | null
  error_count: number
}

export interface ScanHistoryEntryWithReport extends ScanHistoryEntry {
  report?: Report
}

export type CityResult = 'accepted' | 'corrections_required' | 'pending' | 'rejected'

export interface Outcome {
  review_id: string
  submitted_to_city: boolean | null
  city_result: CityResult | null
  correction_cycles: number | null
  submitted_at: string | null
  issued_at: string | null
  notes: string | null
  correction_letter_path: string | null
  has_outcome: boolean
}

export interface OutcomeRequest {
  submitted_to_city: boolean
  city_result?: CityResult
  correction_cycles?: number
  submitted_at?: string
  issued_at?: string
  notes?: string
}

export interface AuthTokens {
  access_token: string
  refresh_token: string
  expires_in: number
  token_type: string
}

export interface User {
  id: string
  email: string
  name: string
  is_verified: boolean
  google_linked: boolean
  subscription_tier: string | null
  subscription_status: string | null
  scans_remaining: number
  /** Saved preference, prefilled into the new-review form. Null until chosen. */
  default_jurisdiction: string | null
}

/** One permit type offered in a given jurisdiction. */
export interface PermitTypeOption {
  value: string
  label: string
}

/**
 * A market PermitPilot reviews, as returned by GET /api/v1/jurisdictions.
 *
 * The permit-type list and scan prices come from the backend workflow registry
 * rather than being hard-coded here, so a type only appears for a city where a
 * checklist and policy corpus actually exist. That's what stops the UI from
 * offering, say, a JADU review in Austin — a permit class the HOME amendments
 * abolished.
 */
export interface Jurisdiction {
  slug: string
  display_name: string
  state: string
  permit_portal: string
  code_basis: string
  electric_utility: string
  light_scan_cents: number
  deep_scan_cents: number
  permit_types: PermitTypeOption[]
}

export type OnboardingState = 'pending' | 'completed' | 'skipped' | 'ineligible'

export interface OnboardingStatus {
  status: OnboardingState
  is_verified: boolean
  has_complimentary_credit: boolean
}

export interface OnboardingAnswers {
  role: string
  packets_per_month: string
  permit_types: string[]
  biggest_pain: string
  company_name?: string
  website?: string
}

export interface SubscriptionStatus {
  tier: string | null
  status: string | null
  scans_remaining: number
  period_end: string | null
}

export interface CreateReviewResponse {
  review_id: string
  status: ReviewStatus
  checkout_url?: string
  message?: string
}
