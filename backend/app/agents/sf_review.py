"""
San Francisco cross-cutting review — the fourth jurisdiction's one node.

**What shape is San Francisco's rejection surface?** The playbook insists on
asking before writing a checklist, because the answer decides what this node
emits. The three previous answers were all different:

  - San José — document completeness. Does the packet contain the required set?
  - Austin   — eleven parallel technical reviews, each able to bounce the job.
  - NYC      — a *filing gate*. Who is legally permitted to submit at all.

San Francisco is a fourth: **a discretionary clock.** Planning Code §311 gives
neighbours 30 days on any residential alteration in an RH or RM district that
increases exterior dimensions, and Discretionary Review lets the Planning
Commission take a project that meets *every* requirement of the Code. A San
Francisco packet can be technically perfect, correctly filed by an eligible
applicant, and still lose two months.

That distinction drives severity here. `nyc_review` emits `critical` when a job
is **unfileable** — no Registered Design Professional means the filing cannot be
made. Almost nothing in San Francisco is unfileable; what SF findings describe is
**exposure**: a clock the applicant has not planned for, a discretionary path
they have not been told about, a prerequisite approval that is missing. Those are
`high`, not `critical`, and the wording says *what will happen* rather than
*what is missing*.

The exception, and it is a real one: the ADU program fork. San Francisco runs a
State program and a Local program with different document sets, different review
clocks and different appeal exposure. A packet that does not declare which one it
is filed under cannot be checked against the right requirements at all — so that
is `critical`, on the same reasoning as a missing RDP. It is not "you forgot a
document", it is "we cannot tell you which documents you need".

**What this node deliberately does NOT do.** It emits no California code
findings. San Francisco enforces the CRC, CEC, CPC, CMC, Title 24 and CALGreen
exactly as San José does, and the shared type-specialist agents already cover
them — now correctly, since `applies_california_code()` replaced `is_san_jose()`.
Restating them here would duplicate knowledge across two modules, which is the
bug `code_vocabulary` exists to prevent. This node covers only what is genuinely
San Francisco's.

Writes `sf_*` state flags, which are authoritative in `evaluate_condition` in
exactly the way the `gc_*`, `ep_*`, `atx_*` and `nyc_*` families are.

Research trail and open questions: docs/research/san_francisco_permits.md
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Optional

from .jurisdictions import SAN_FRANCISCO, normalize as normalize_jurisdiction
from .state import Finding, PermitReviewState
from .tools.checklist_tools import CORPUS_CHARS_PER_PAGE

AGENT_NAME = "sf_review"

# ── the ADU program declaration is a different row on each of the two lists ───
#
# San Francisco offers a State and a Local ADU program, and a JADU exists only
# under State — so the sheet that declares the program is `adu_program_declaration`
# on the ADU checklist and `jadu_state_program_declaration` on the JADU one. A
# permit type absent from this table has no such row, which is why `.get()`
# returning None is the answer rather than a lookup failure.
_ADU_PROGRAM_DECLARATION_ID: dict[str, str] = {
    "adu": "adu_program_declaration",
    "jadu": "jadu_state_program_declaration",
}


# ── Planning Code §311 — neighbourhood notification ───────────────────────────
#
# The trigger is geometric: an increase in the building's exterior dimensions,
# or a change of use, in an RH or RM district. These signals detect that the
# SCOPE is present, not that the applicant has addressed the consequence.
_EXTERIOR_EXPANSION_SIGNALS: tuple[str, ...] = (
    "horizontal addition", "vertical addition", "rear addition",
    "second story addition", "third story addition", "story addition",
    "new deck", "deck addition", "roof deck", "rear deck",
    "expand the building", "building expansion", "increase the envelope",
    "new bay window", "pop-out", "pop out", "bump-out", "bump out",
    "new detached structure", "detached adu", "new detached",
    "increase in exterior dimensions", "exterior dimensions",
)

# Evidence the applicant already knows about the clock. Absence of these with
# expansion scope present is the finding.
_SECTION_311_SIGNALS: tuple[str, ...] = (
    "section 311", "sec. 311", "§311", "neighborhood notification",
    "neighbourhood notification", "311 notification", "pre-application meeting",
    "notice of addition", "30-day notification", "30 day notification",
    "discretionary review",
)

_RH_RM_SIGNALS: tuple[str, ...] = (
    "rh-1", "rh-2", "rh-3", "rh1", "rh2", "rh3", "rm-1", "rm-2", "rm-3",
    "rm-4", "residential house district", "residential mixed district",
)


# ── Historic ──────────────────────────────────────────────────────────────────
_HISTORIC_SCOPE_SIGNALS: tuple[str, ...] = (
    "article 10", "article 11", "landmark", "historic district",
    "conservation district", "category a", "category b",
    "historic resource", "contributory building", "contributor",
    "secretary of the interior", "preservation",
)

_HISTORIC_APPROVAL_SIGNALS: tuple[str, ...] = (
    "certificate of appropriateness", "administrative certificate of appropriateness",
    "acoa", "certificate of appropriateness application",
    "historic resource evaluation", "hre", "preservation planner",
    "historic resource review", "not a historic resource",
    "category c", "no historic resource",
)


# ── Planning Code §317 — loss of dwelling units ───────────────────────────────
#
# Bare "demolition" and "demolish" were removed on 2026-08-15 after the first
# run against real San Francisco packets. Two reasons, both structural:
#
#   1. EVERY architectural set carries an abbreviations legend, and it reads
#      "DEMO  DEMOLISH". So the bare word matched a glossary entry on a packet
#      that removed no dwelling unit at all.
#   2. Most alteration sets have a DEMOLITION PLAN sheet. §317 is about the loss
#      of DWELLING UNITS, not about removing a wall.
#
# Full-building demolition genuinely is a §317 matter, so it is matched by
# shape below instead of by the bare word.
_UNIT_LOSS_SCOPE_SIGNALS: tuple[str, ...] = (
    "merge the units", "unit merger", "merger of dwelling",
    "remove a dwelling unit", "removal of dwelling",
    "convert to non-residential", "unauthorized dwelling unit",
    "unauthorized unit", "reduce the unit count", "combine units",
    "de-conversion", "deconversion",
)

# "demolition of the existing two story house", "demolish (e) residence" — a
# whole building coming down, rather than a demo plan or a glossary line.
_FULL_DEMOLITION_RE = re.compile(
    r"demoli(?:sh|tion)\s+(?:of\s+)?(?:the\s+)?(?:\(e\)\s*)?(?:existing\s+)?"
    r"(?:\w+[\s\-]+){0,3}(?:house|dwelling|residence|building|structure)"
)

# How a real drawing set actually annotates the §317 answer.
#
# The Planning Code's own phrasing was all this list originally held, and it
# missed a packet that addressed §317 *thoroughly* — two full calculation
# tables headed "DEMOLITION JUSTIFICATION PER SFPC 317(b)(2)(b)" with
# percentage-removed figures. Architects write "SFPC 317", not "Section 317",
# and they write "demolition calculations", not "tantamount to demolition".
#
# Writing the detector from the statute rather than from the drawings is how
# you produce a confident finding about a document that is right in front of
# you.
_UNIT_LOSS_ADDRESSED_SIGNALS: tuple[str, ...] = (
    "section 317", "sec. 317", "§317", "sfpc 317", "317(b)",
    "planning code section 317", "tantamount to demolition",
    "demolition calculation", "demolition justification",
    "percent removed", "% removed",
    "conditional use authorization", "dwelling unit removal",
    "no dwelling units are removed", "no units removed",
    "unit count unchanged", "no loss of dwelling",
)


# ── ADU program fork ──────────────────────────────────────────────────────────
_STATE_ADU_SIGNALS: tuple[str, ...] = (
    "state adu", "state accessory dwelling unit", "state adu program",
    "government code 66323", "gov. code 66323", "66323",
    "streamlined adu", "ministerial approval", "ministerial review",
    "planning director bulletin no. 3", "director bulletin 3",
)

_LOCAL_ADU_SIGNALS: tuple[str, ...] = (
    "local adu", "san francisco local adu", "local adu program",
    "planning code 207.1", "section 207.1", "§207.1",
    "notice of addition", "costa-hawkins", "costa hawkins",
    "rent board declaration", "regulatory agreement",
)

_JADU_SIGNALS: tuple[str, ...] = (
    "junior accessory dwelling unit", "junior adu", "jadu",
)

# AB 1154 (eff. 2026-01-01): a JADU needs owner occupancy ONLY where it shares
# sanitation facilities with the main dwelling.
_JADU_SHARED_BATH_SIGNALS: tuple[str, ...] = (
    "shared bathroom", "shares the bathroom", "shared sanitation",
    "shares sanitation", "shared bath", "no private bathroom",
    "sanitation facilities shared",
)
_JADU_OWN_BATH_SIGNALS: tuple[str, ...] = (
    "own bathroom", "private bathroom", "separate bathroom",
    "own sanitation", "separate sanitation", "full bath within",
)


# ── Agent authorization ───────────────────────────────────────────────────────
#
# "AUTHORIZATION OF AGENT" is a PRINTED SECTION HEADING on Form 3/8. It is on
# every application whether or not an agent is involved, so matching it alone
# reports an agent filing on an owner-filed packet — the exact form-label trap
# the playbook names, and one this detector fell into on its first run against
# the synthetic fixtures.
#
# So the owner-filed signals are checked FIRST and win. Read the answer, not the
# label, exactly as `_landmark_status` does in nyc_review.
_AGENT_FILING_SIGNALS: tuple[str, ...] = (
    "authorization of agent", "agent authorization", "authorized agent",
    "owner's authorized agent", "letter of authorization",
)

_OWNER_FILED_SIGNALS: tuple[str, ...] = (
    "owner of record is the applicant", "owner is the applicant",
    "no agent is acting", "owner-builder", "owner builder",
    "not acting through an agent",
)

# The signature date, so the 30-day rule can be CHECKED rather than merely
# prompted about. Matches "Date signed: 2026-07-28" and the common US forms.
_SIGNED_DATE_RE = re.compile(
    r"date\s*(?:signed|of\s+signature)?\s*[:\-]?\s*"
    r"(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4})"
)

# San Francisco requires the owner's Authorization of Agent to be dated within
# this many days at issuance.
_AGENT_AUTHORIZATION_MAX_AGE_DAYS = 30


# ── Parking ───────────────────────────────────────────────────────────────────
#
# San Francisco abolished minimums in January 2019. A packet that PROMISES
# replacement parking is not wrong, but a packet that describes it as REQUIRED
# has imported another city's rule — usually from a template.
_PARKING_REQUIRED_CLAIM_SIGNALS: tuple[str, ...] = (
    "replacement parking is required", "required replacement parking",
    "parking must be replaced", "required off-street parking",
    "off-street parking is required", "parking requirement of",
    "minimum parking requirement", "required parking space",
)


# ── Code edition ──────────────────────────────────────────────────────────────
#
# 2025 California + 2025 SF amendments became operative 2026-01-01 with NO
# grace period, so a set citing a superseded edition is citing a code the plan
# checker no longer enforces.
_SUPERSEDED_EDITION_RE = re.compile(
    r"\b(2016|2019|2022)\s+(?:california|c\.?b\.?c|c\.?r\.?c|title\s*24|"
    r"san\s+francisco)\b"
)
_CURRENT_EDITION_SIGNALS: tuple[str, ...] = (
    "2025 california", "2025 crc", "2025 cbc", "2025 cec", "2025 cpc",
    "2025 cmc", "2025 san francisco", "2025 sf",
)


# ── Site permit ───────────────────────────────────────────────────────────────
# "addenda" / "addendum" were removed on 2026-08-15: a drawing set uses
# "ADDENDUM" for any revision, so they fired on sets that were never on the
# site-permit path.
#
# "site permit" alone is still not enough either — a title-block REVISION LOG
# reads "SITE PERMIT SUBMISSION 5-16-19" as project history long after the
# filing has moved on. Same form-label trap as "AUTHORIZATION OF AGENT": the
# phrase is present whether or not it describes the current filing. So a bare
# "site permit" hit next to a date is treated as history, not as a route.
_SITE_PERMIT_SIGNALS: tuple[str, ...] = (
    "site permit", "form 1/2", "form 1 / 2",
)

# A date within ~30 characters of the phrase means a revision log entry.
_SITE_PERMIT_HISTORY_RE = re.compile(
    r"site\s+permit[^.\n]{0,30}?\d{1,2}[\-/]\d{1,2}[\-/]\d{2,4}"
    r"|\d{1,2}[\-/]\d{1,2}[\-/]\d{2,4}[^.\n]{0,30}?site\s+permit"
)
_ADDENDA_SCHEDULE_SIGNALS: tuple[str, ...] = (
    "addenda schedule", "addendum schedule", "approved addenda",
    "dbi.ppcrequest",
)


# Gate labels surfaced on the report so a reader can see which SF-specific
# controls were evaluated, mirroring `nyc_review_gates`.
_SF_GATES: dict[str, str] = {
    "section_311": "Planning Code §311 neighbourhood notification",
    "historic": "Article 10 / 11 historic review",
    "section_317": "Planning Code §317 dwelling-unit loss",
    "adu_program": "State vs. Local ADU program",
    "authorization": "Owner / agent authorization",
    "code_edition": "2025 code edition",
    "site_permit": "Site permit addenda sequence",
}


def _has_phrase(corpus: str, phrases: tuple[str, ...]) -> bool:
    return any(p in corpus for p in phrases)


def _adu_program(corpus: str) -> Optional[str]:
    """
    Which ADU program the packet declares — "state", "local", or None.

    None means *not stated*, which is the finding. It does not mean "neither":
    every SF ADU is filed under one of the two, so an undeclared program is a
    packet we cannot check rather than a packet with no program.

    When both vocabularies appear, the packet is contradicting itself and we
    return None for the same reason — an ambiguous declaration is not a
    declaration.
    """
    state = _has_phrase(corpus, _STATE_ADU_SIGNALS)
    local = _has_phrase(corpus, _LOCAL_ADU_SIGNALS)
    if state and not local:
        return "state"
    if local and not state:
        return "local"
    return None


def _jadu_owner_occupancy_applies(corpus: str) -> Optional[bool]:
    """
    Whether AB 1154 owner occupancy applies to a JADU — True / False / None.

    Reads the *answer*, not the label. This is the trap NYC's `_landmark_status`
    was written for: "sanitation facilities" appears on a form whether or not
    anything was filled in, so a keyword hit proves nothing. Here the two
    outcomes have genuinely different vocabulary — a shared bath versus a
    private one — so both are detectable and "unknown" stays honest.
    """
    if _has_phrase(corpus, _JADU_OWN_BATH_SIGNALS):
        return False
    if _has_phrase(corpus, _JADU_SHARED_BATH_SIGNALS):
        return True
    return None


def _authorization_age_days(corpus: str, today: date | None = None) -> Optional[int]:
    """
    Age in days of the owner's Authorization of Agent signature, or None.

    The 30-day rule is *checkable* — the date is printed on the form — so
    prompting "verify the authorization is current" on every agent-filed packet
    is the lazy version of this check, and it fires on correct packets. Reading
    the date lets a compliant packet pass silently and turns a stale one into a
    specific, actionable finding.

    `today` is injectable so a fixture can pin it instead of drifting.
    """
    match = _SIGNED_DATE_RE.search(corpus)
    if not match:
        return None
    raw = match.group(1)
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y"):
        try:
            signed = datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
        return ((today or date.today()) - signed).days
    return None


def run(state: PermitReviewState) -> dict[str, Any]:
    log: list[str] = []
    findings: list[Finding] = []

    jurisdiction = state.get("jurisdiction")
    if normalize_jurisdiction(jurisdiction) != SAN_FRANCISCO:
        # Not an error — the graph routes other jurisdictions past this node.
        # Guarding here as well as in the router makes the node safe to call
        # directly in tests and impossible to leak through a graph rewiring.
        log.append(f"[{AGENT_NAME}] skipped — jurisdiction={jurisdiction}")
        return {"agent_log": log}

    permit_type = state.get("classified_permit_type") or ""
    pages = state.get("all_pages", [])
    sheet_index = state.get("sheet_index", [])

    parts = list(sheet_index)
    for page in pages:
        if page.get("sheet_title"):
            parts.append(page["sheet_title"])
        parts.append((page.get("text") or "")[:CORPUS_CHARS_PER_PAGE])
    corpus = " ".join(parts).lower()

    log.append(
        f"[{AGENT_NAME}] starting — permit_type={permit_type} "
        f"corpus={len(corpus):,} chars"
    )

    gates: list[str] = []

    # ── 1. §311 neighbourhood notification ────────────────────────────────────
    expansion_scope = _has_phrase(corpus, _EXTERIOR_EXPANSION_SIGNALS)
    notification_addressed = _has_phrase(corpus, _SECTION_311_SIGNALS)
    rh_rm_district = _has_phrase(corpus, _RH_RM_SIGNALS)

    # An ADU under the State program is exempt from §311 outright, and a Local
    # program ADU wholly within the existing envelope is exempt too. Encoding
    # the first here; the envelope test needs drawing geometry we do not have.
    adu_program = _adu_program(corpus)
    state_adu_exempt = adu_program == "state"

    section_311_exposure = expansion_scope and not state_adu_exempt

    if section_311_exposure:
        gates.append("section_311")
    if section_311_exposure and not notification_addressed:
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id="section_311_notification",
            title="Exterior expansion — Planning Code §311 notification not addressed",
            description=(
                "The scope increases the building's exterior dimensions, which "
                "triggers Planning Code §311 neighbourhood notification in RH "
                "and RM districts. That opens a 30-day public review period "
                "during which any neighbour may request Discretionary Review, "
                "and the Planning Commission may take a project even when it "
                "meets every requirement of the Planning Code. Nothing in the "
                "packet acknowledges the notification period. This is a "
                "schedule and approval-path exposure rather than a plan defect "
                "— but it is the single largest source of delay in a San "
                "Francisco residential alteration, and it cannot be designed "
                "away. Confirm the zoning district and build the 30 days into "
                "the programme."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.65 if rh_rm_district else 0.5,
        ))

    # ── 2. Historic review ────────────────────────────────────────────────────
    historic_scope = _has_phrase(corpus, _HISTORIC_SCOPE_SIGNALS)
    historic_addressed = _has_phrase(corpus, _HISTORIC_APPROVAL_SIGNALS)

    if historic_scope:
        gates.append("historic")
    if historic_scope and not historic_addressed:
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id="historic_determination",
            title="Historic status referenced without a preservation determination",
            description=(
                "The packet refers to historic status but shows no "
                "preservation determination. A Certificate of Appropriateness "
                "is required for exterior alterations requiring a permit on any "
                "Article 10 landmark or contributory building in an Article 10 "
                "district, reviewed against Article 10 and the Secretary of the "
                "Interior's Standards; Article 11 governs downtown conservation "
                "districts under §1111.6. Separately, a Category A or B rated "
                "property changing its front facade can trigger Historic "
                "Resource Review inside environmental review. Confirm the "
                "property's survey rating and include the determination — or a "
                "statement that the property is not a historic resource — so "
                "the packet does not route to Preservation staff by default."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.6,
        ))

    # ── 3. §317 dwelling-unit loss ────────────────────────────────────────────
    unit_loss_scope = (_has_phrase(corpus, _UNIT_LOSS_SCOPE_SIGNALS)
                       or bool(_FULL_DEMOLITION_RE.search(corpus)))
    unit_loss_addressed = _has_phrase(corpus, _UNIT_LOSS_ADDRESSED_SIGNALS)

    if unit_loss_scope:
        gates.append("section_317")
    if unit_loss_scope and not unit_loss_addressed:
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id="section_317_analysis",
            title="Demolition or unit-removal scope — Planning Code §317 not addressed",
            description=(
                "The scope describes demolition, merger, conversion or an "
                "unauthorized unit, and the packet does not address Planning "
                "Code §317. §317 requires Conditional Use authorization for "
                "projects that remove housing by demolition, merger or "
                "conversion — and, critically, also where an alteration is "
                "considered TANTAMOUNT TO DEMOLITION, a threshold that catches "
                "extensive remodels never described as demolition. A Conditional "
                "Use hearing is a materially different approval path from a "
                "building permit, so establish early whether §317 applies and "
                "state the conclusion on the cover sheet."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.6,
        ))

    # ── 4. The ADU program fork ───────────────────────────────────────────────
    is_adu_type = permit_type in ("adu", "jadu")
    is_jadu = permit_type == "jadu" or _has_phrase(corpus, _JADU_SIGNALS)

    if is_adu_type:
        gates.append("adu_program")

    if is_adu_type and adu_program is None:
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id=_ADU_PROGRAM_DECLARATION_ID.get(permit_type),
            title="ADU program not declared — State or Local",
            description=(
                "San Francisco runs two parallel ADU programs and the packet "
                "does not say which one it is filed under. They are not "
                "cosmetic variants. The State program (Gov. Code §66323) is "
                "ministerial with a 60-day clock, is exempt from §311 "
                "notification, has no Discretionary Review and no appeal, and "
                "is the only path that permits a Junior ADU. The San Francisco "
                "Local program requires §311 notification plus a Notice of "
                "Addition of ADU(s), is subject to discretionary design review, "
                "allows no JADUs, and requires a declaration to the SF Rent "
                "Board under a Costa-Hawkins regulatory agreement. Until the "
                "program is declared, the required document set is undetermined "
                "— this review cannot tell you what is missing, only that the "
                "question is unanswered."
            ),
            severity="critical",
            status="missing",
            evidence=None,
            confidence=0.7,
        ))

    # A JADU is only available under the State program. Filing one as Local is
    # not a missing document — it is the wrong program, and the fix is to
    # re-file rather than to add a sheet.
    if is_jadu and adu_program == "local":
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id=None,
            title="Junior ADU filed under the Local program — not offered",
            description=(
                "The packet describes a Junior ADU but declares the San "
                "Francisco Local ADU program. The Local program does not allow "
                "JADUs at all; only the State ADU program does. This is a "
                "program selection error rather than a documentation gap, so "
                "adding drawings will not resolve it — the filing needs to move "
                "to the State program, which also removes the §311 "
                "notification and Discretionary Review exposure."
            ),
            severity="critical",
            status="missing",
            evidence=None,
            confidence=0.75,
        ))

    # AB 1154's conditional owner-occupancy rule. Note this fires only for a
    # JADU: California bars San Francisco from requiring owner occupancy for an
    # ordinary ADU at all, so there is deliberately no Form 312 analogue here.
    jadu_owner_occupancy = _jadu_owner_occupancy_applies(corpus) if is_jadu else None
    if is_jadu and jadu_owner_occupancy is None:
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id="jadu_sanitation_arrangement",
            title="Junior ADU — sanitation arrangement not stated",
            description=(
                "Whether this Junior ADU carries an owner-occupancy requirement "
                "turns entirely on one drawing fact, and the packet does not "
                "state it. AB 1154, effective 2026-01-01, amended Government "
                "Code §66333(b) so owner occupancy is required ONLY where the "
                "JADU shares sanitation facilities with the main dwelling. A "
                "JADU with its own bathroom carries no owner-occupancy "
                "requirement at all. Show the bathroom arrangement explicitly "
                "on the floor plan and state the conclusion — this is a "
                "one-line note that decides whether a recorded restriction is "
                "needed."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.6,
        ))

    # ── 5. Owner / agent authorization ────────────────────────────────────────
    # Owner-filed wins over the printed heading. See _OWNER_FILED_SIGNALS.
    agent_filing = (_has_phrase(corpus, _AGENT_FILING_SIGNALS)
                    and not _has_phrase(corpus, _OWNER_FILED_SIGNALS))
    authorization_age = _authorization_age_days(corpus) if agent_filing else None

    if agent_filing:
        gates.append("authorization")

    # Three outcomes, because the date is printed on the form and can be READ.
    # An earlier version prompted "verify the authorization is current" on every
    # agent-filed packet, which fired on correct ones — and a finding that fires
    # on correct packets is the fastest way to teach a user to skim past the
    # whole report.
    if agent_filing and authorization_age is not None and \
            authorization_age > _AGENT_AUTHORIZATION_MAX_AGE_DAYS:
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id="owner_agent_authorization",
            title=(
                f"Owner's Authorization of Agent is {authorization_age} days old "
                f"— over the {_AGENT_AUTHORIZATION_MAX_AGE_DAYS}-day limit"
            ),
            description=(
                "The Authorization of Agent on the application is dated "
                f"{authorization_age} days ago. San Francisco requires it to be "
                f"dated within the past {_AGENT_AUTHORIZATION_MAX_AGE_DAYS} days "
                "at issuance, and the date is checked at the counter rather than "
                "at plan review — so an otherwise complete packet gets turned "
                "away before anyone opens the drawings. Have the owner re-sign "
                "and re-date the authorization before submitting. Note also that "
                "a tenant may not pull a permit unless acting as agent for the "
                "owner or the contractor."
            ),
            severity="high",
            status="inconsistent",
            evidence=None,
            confidence=0.8,
        ))
    elif agent_filing and authorization_age is None:
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id="owner_agent_authorization",
            title="Agent-filed application — authorization date not found",
            description=(
                "The application is filed by an agent rather than the owner, but "
                "no signature date could be read from the Authorization of Agent "
                "section. San Francisco requires that authorization to be dated "
                f"within the past {_AGENT_AUTHORIZATION_MAX_AGE_DAYS} days at "
                "issuance, checked at the counter rather than at plan review. "
                "Confirm the section is completed AND dated — an undated "
                "authorization is treated the same as a stale one."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.55,
        ))

    # ── 6. Superseded code edition ────────────────────────────────────────────
    superseded = _SUPERSEDED_EDITION_RE.search(corpus)
    current_edition = _has_phrase(corpus, _CURRENT_EDITION_SIGNALS)
    if superseded and not current_edition:
        gates.append("code_edition")
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id="code_basis_2025",
            title=f"Superseded code edition cited ({superseded.group(1)})",
            description=(
                "The packet cites the "
                f"{superseded.group(1)} California codes. San Francisco has "
                "been on the 2025 California codes and the 2025 San Francisco "
                "amendments since they became operative on January 1, 2026, "
                "and the City states explicitly that there is NO GRACE PERIOD "
                "— an application filed on or after that date is reviewed "
                "against the 2025 edition regardless of when the drawings were "
                "prepared. Update the code-basis note on the cover sheet and "
                "check any section numbers that moved between editions."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.7,
        ))

    # ── 7. Imported parking requirement ───────────────────────────────────────
    if _has_phrase(corpus, _PARKING_REQUIRED_CLAIM_SIGNALS):
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id=None,
            title="Packet asserts a parking requirement San Francisco does not have",
            description=(
                "The packet describes off-street parking as required. San "
                "Francisco eliminated minimum off-street parking requirements "
                "citywide — the ordinance was signed December 21, 2018 and took "
                "effect in January 2019, the first major US city to do so. "
                "There is no minimum for any use type, so a garage conversion "
                "here owes no replacement parking. This usually means the sheet "
                "was adapted from another jurisdiction's template, which is "
                "worth checking for elsewhere in the set. Note the converse "
                "does not follow: no parking requirement does not mean no "
                "obstacle, because §317 may still apply if the work affects a "
                "dwelling unit."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.6,
        ))

    # ── 8. Site permit addenda sequence ───────────────────────────────────────
    # A revision-log mention is history, not a filing route.
    site_permit = (_has_phrase(corpus, _SITE_PERMIT_SIGNALS)
                   and not _SITE_PERMIT_HISTORY_RE.search(corpus))
    if site_permit:
        gates.append("site_permit")
        if not _has_phrase(corpus, _ADDENDA_SCHEDULE_SIGNALS):
            findings.append(Finding(
                agent=AGENT_NAME,
                checklist_id="site_permit_addenda_schedule",
                title="Site permit path — addenda schedule not referenced",
                description=(
                    "The packet uses the two-stage site permit path. DBI's "
                    "review of a site permit establishes only that no major "
                    "factor precludes a code-complying design; the detail "
                    "arrives afterwards as numbered addenda. No addendum "
                    "package may be submitted before the site permit issues, "
                    "and a project intending multiple addenda must first get an "
                    "addenda schedule approved by DBI (dbi.ppcrequest@sfgov.org) "
                    "and include it with each submission. Sequencing errors "
                    "here stall the job without any drawing being wrong."
                ),
                severity="medium",
                status="ambiguous",
                evidence=None,
                confidence=0.55,
            ))

    log.append(
        f"[{AGENT_NAME}] gates={sorted(set(gates))} findings={len(findings)} "
        f"adu_program={adu_program} section_311={section_311_exposure}"
    )

    return {
        "sf_section_311_exposure": section_311_exposure,
        "sf_historic_resource": historic_scope,
        "sf_historic_determination_present": historic_addressed,
        "sf_unit_loss_scope": unit_loss_scope,
        "sf_adu_program": adu_program,
        # None, not False, when the program is undeclared. False would tell
        # `evaluate_condition` the item DOES NOT APPLY, silently dropping the
        # Notice of Addition and Rent Board items from a Local-program packet
        # that simply forgot to say which program it was. Undeclared is
        # "unknown", and the critical finding above is what surfaces it.
        "sf_adu_state_program": (adu_program == "state") if adu_program else None,
        "sf_adu_local_program": (adu_program == "local") if adu_program else None,
        "sf_jadu_owner_occupancy": jadu_owner_occupancy,
        "sf_agent_filed": agent_filing,
        "sf_authorization_age_days": authorization_age,
        "sf_site_permit_path": site_permit,
        "sf_review_gates": [_SF_GATES[g] for g in sorted(set(gates))],
        "findings": findings,
        "agent_log": log,
    }
