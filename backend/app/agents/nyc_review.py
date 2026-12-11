"""
NYC Review Agent — jurisdiction-specific review gates.

Runs between the type-specialist entry agent and `missing_document`, for New York
City packets only. San José and Austin reviews route straight through.

**Why one node instead of NYC branches inside each type agent.** Same argument as
`austin_review`: these gates are orthogonal to permit type. An asbestos
investigation is required whether you are converting a garage, adding a bathroom,
or mounting panels; a Tenant Protection Plan depends on whether anyone lives in
the building, not on what you are building. Duplicating that into seven agents
means seven places to fix.

**What makes NYC different from Austin.** Austin's cross-cutting surface is
*eleven parallel technical reviews* — the packet is complete, and eleven desks
each look at it. NYC's is a *filing gate*: the question is less "will this pass
review" than "is this filing legally submittable at all," because a NYS PE or RA
must be the Applicant of Record, a Licensed Master Plumber must file the plumbing,
and a Licensed Master Electrician must file the electrical. A packet can be
technically excellent and still be unfileable. That is why the licensing findings
here carry higher severity than anything in `austin_review`.

What it produces:
  - `nyc_*` state flags, authoritative for NYC checklist conditions in
    `evaluate_condition`
  - findings for the gates this packet appears to trigger but not address
  - `nyc_review_gates`, surfaced in the report so the applicant sees which
    agencies and licensees are in their path

Deliberately heuristic and LLM-free, matching the other entry agents: it runs on
every NYC scan including the light tier, where there is no budget for a vision or
LLM pass.

Sources for every threshold and citation here: `docs/research/nyc_permits.md`.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from .jurisdictions import NYC, normalize as normalize_jurisdiction
from .state import Finding, PermitReviewState
from .tools.checklist_tools import CORPUS_CHARS_PER_PAGE

AGENT_NAME = "nyc_review"

# ── signal tables ─────────────────────────────────────────────────────────────
#
# Same matching discipline as austin_review: multi-word entries are plain
# substrings (spaces act as implicit boundaries); anything under ~5 characters
# must be a \b...\b token match. The codebase has been bitten twice by bare short
# tokens ("ess" inside "address", "nem" inside "NEMA"), and NYC adds a nastier
# one — "ra" and "pe" are initials for the two license types we most want to
# detect and are also substrings of half the English language.

_RDP_SIGNALS = (
    "registered architect", "professional engineer", "registered design professional",
    "applicant of record", "architect's seal", "engineer's seal", "professional seal",
    "licensed architect", "licensed engineer", "nys licensed", "n.y.s. licensed",
    "license no", "license #", "lic. no", "signed and sealed",
    # Title-block spellings. The first real NYC packet (265 Cumberland Street)
    # carried "Seal & Signature" on all 17 sheets and this list only had the
    # spelled-out "and", so the agent emitted a CRITICAL "no Registered Design
    # Professional" on a set that was visibly sealed — while the checklist tier,
    # which reads with an LLM, correctly marked the same item satisfied. A report
    # that contradicts itself in two places is worse than either answer alone.
    "seal and signature", "seal & signature",
    "architect of record", "engineer of record",
)
# Initials only as word-boundary tokens, and only the punctuated forms — a bare
# "pe" or "ra" matches inside "type", "permit", "parapet", "grade", "area".
_RDP_TOKENS = ("p.e.", "r.a.", "pe #", "ra #")

_PLUMBING_SIGNALS = (
    "plumbing", "water closet", "lavatory", "fixture schedule", "riser diagram",
    "dwv", "waste and vent", "hot water", "gas piping", "fuel gas", "gas line",
    "sanitary", "water supply", "shower", "bathtub", "sink", "kitchen sink",
    "backflow", "trap", "vent stack",
)
_LMP_SIGNALS = (
    "licensed master plumber", "master plumber", "lmp", "limited alteration",
    "laa", "plumbing permit", "plumbing application",
)

_ELECTRICAL_SIGNALS = (
    "electrical", "panel schedule", "circuit", "receptacle", "branch circuit",
    "service entrance", "load calculation", "single line diagram", "one line diagram",
    "riser", "conduit", "wiring", "switchgear", "meter",
)
_LME_SIGNALS = (
    "licensed master electrician", "master electrician", "lme", "ed16a",
    "electrical permit", "electrical application", "electrical contractor license",
)

_GC_SIGNALS = (
    "general contractor", "gc license", "home improvement contractor", "hic license",
    "dcwp", "department of consumer", "contractor license",
)

_ASBESTOS_SIGNALS = (
    "asbestos", "acp-5", "acp5", "acp-7", "acp7", "acp-21", "acp21", "acp-20",
    "certified asbestos investigator", "asbestos investigation",
    "asbestos assessment", "acm", "asbestos-containing", "asbestos containing",
    "arts control", "dep control",
)

_LANDMARK_SIGNALS = (
    "landmark", "landmarks preservation", "lpc", "historic district",
    "certificate of appropriateness", "certificate of no effect",
    "permit for minor work", "individual landmark", "portico",
    "designated landmark", "contributing building",
)

# Evidence that the LPC permit has actually been obtained, as opposed to the
# property merely being landmarked. Without this the finding fired on the
# synthetic control packet — which carries its Certificate of No Effect on a
# dedicated sheet — telling an applicant who had already done the work that
# they still needed to do it. Note the asymmetry with `_LANDMARK_SIGNALS`:
# these phrases only appear when an approval exists, whereas "landmark" also
# appears as a PW1 *form field label* on packets with no landmark involvement
# at all.
# Bare "landmark" and "historic district" also appear as a PW1 *form field
# label* — "Landmark / historic district: Not indicated" — on packets with no
# landmark involvement at all. The synthetic Queens ADU fixture is exactly that
# case, and it drew an LPC finding telling an ordinary homeowner to obtain a
# permit their property does not need. Same shape as the solar Related Job
# defect: the phrase is present either way, so the answer is in the window
# after it. A negative answer in that window wins.
_LANDMARK_WINDOW = 60
_LANDMARK_PHRASE_RE = re.compile(r"landmark[s]?|historic\s+district", re.IGNORECASE)
# "no" must not match inside "Certificate of No Effect" or "Letter of No
# Objection" — those are the phrases that prove landmark status, so treating
# them as a negative answer suppressed the finding on a genuinely landmarked
# property. Caught by the unit case before it reached a packet.
_NEGATIVE_ANSWER_RE = re.compile(
    r"not\s+indicated|not\s+applicable|not\s+located|"
    # Two things that look like "no" and are not: "Certificate of No Effect" /
    # "Letter of No Objection" (which PROVE landmark status), and "Docket No.
    # LPC-26-09912" / "License No. 037412", where No. abbreviates Number. The
    # second one suppressed the finding on a packet that named its own LPC
    # docket, which is as wrong as this check can get.
    r"\bno\b(?!\s+(?:effect|objection))(?!\.\s*[A-Za-z0-9])|\bnone\b|n/?a\b|"
    r"not\s+in\s+a|not\s+a\s+", re.IGNORECASE,
)

# Negation that precedes the phrase rather than answering it.
_PRE_NEGATION_RE = re.compile(
    r"not\s+(?:located|situated|within|in)\b[^.]{0,20}$|outside\s+(?:of\s+)?[^.]{0,20}$|"
    r"\bnot\s+a\s+[^.]{0,20}$", re.IGNORECASE,
)

_LPC_APPROVAL_SIGNALS = (
    "certificate of no effect", "certificate of appropriateness",
    "permit for minor work", "lpc docket", "lpc-", "lpc approval",
    "landmarks approval", "cofa-",
)

_OCCUPIED_SIGNALS = (
    "tenant protection", "tpp", "occupied during construction", "occupied dwelling",
    "notice to occupants", "tenants", "occupied building", "occupied unit",
    "dust containment", "temporary partition",
)

_COOP_CONDO_SIGNALS = (
    "co-op", "coop", "condominium", "condo", "alteration agreement",
    "board approval", "managing agent",
)
_FEE_SIMPLE_SIGNALS = (
    "fee-simple detached", "fee simple detached", "detached one-family",
    "detached one family", "detached single-family", "detached single family",
)

_CO_CHANGE_SIGNALS = (
    "certificate of occupancy", "change of use", "change in use", "change of occupancy",
    "new certificate of occupancy", "amended certificate of occupancy",
    "alteration-co", "alteration co", "alt-1", "alt 1", "occupancy group change",
    "additional story", "new dwelling unit", "use group",
)

_FLOOD_SIGNALS = (
    "flood", "floodplain", "flood plain", "firm panel", "pfirm",
    "base flood elevation", "bfe", "design flood elevation", "dfe",
    "substantial improvement", "appendix g", "flood hazard", "flood zone",
    "special flood hazard area",
)

_ENERGY_SIGNALS = (
    "energy analysis", "nycecc", "energy conservation code", "rescheck", "comcheck",
    "energy code", "progress inspection", "tabular energy", "u-factor", "shgc",
    "r-value", "insulation schedule",
)

_SPECIAL_INSPECTION_SIGNALS = (
    "special inspection", "tr1", "tr-1", "technical report", "progress inspection",
    "special inspector", "inspection agency",
)

# The single highest-value NYC solar check: the electrical job number must be
# entered as a Related Job on the PW1 *before* the Alteration application is
# submitted, or a Post Approval Amendment is needed before any permit can issue.
#
# The alias tier cannot decide this. On a real filing the PW1 carries the words
# "Related Job" as a FIELD LABEL whether or not a value was entered, and the
# electrical sheet carries "ED16A" and "Electrical Job No." regardless — so
# every alias fires on a packet that explicitly says the field is empty. The
# synthetic solar fixture, built with that exact defect, scored 100 because of
# it. Deciding this needs the window around the phrase, not the phrase.
_RELATED_JOB_WINDOW = 90
_RELATED_JOB_RE = re.compile(r"related\s+job", re.IGNORECASE)
_JOB_NUMBER_RE = re.compile(r"\b(?:el|e)[-\s]?\d{4}[-\s]?\d{4,}\b", re.IGNORECASE)
_NOT_ENTERED_RE = re.compile(
    r"not\s+entered|not\s+provided|not\s+applicable|none\b|n/?a\b|tbd\b|"
    r"to\s+be\s+(?:determined|provided)|—\s*—",
    re.IGNORECASE,
)

_ESS_SIGNALS = (
    "energy storage", "battery storage", "battery backup", "powerwall",
    "ul 9540", "ul9540", "bess", "encharge", "storage capacity", "kwh",
    "lithium", "certificate of approval",
)

# The cellar trap. A *basement* has at least 50% of its height above curb level
# and is a story; a *cellar* has more than half below curb level, is not a story,
# and generally cannot be a legal dwelling unit. City of Yes lists "basement
# apartment" as an eligible ADU typology — "cellar apartment" is not one.
_CELLAR_SIGNALS = ("cellar",)
_BASEMENT_SIGNALS = ("basement",)
_HABITABLE_SIGNALS = (
    "bedroom", "dwelling unit", "habitable", "living room", "apartment",
    "kitchen", "sleeping room", "adu", "accessory dwelling",
)

# ── year extraction ───────────────────────────────────────────────────────────
#
# Austin's historic threshold is a rolling 45 years; NYC's asbestos threshold is
# a fixed calendar date, April 1 1987 (AC §28-106.1), which is far easier to
# answer — IF you can find the construction year.
_ASBESTOS_CUTOFF_YEAR = 1987

_YEAR_RE = re.compile(r"\b(1[89]\d{2}|20[0-2]\d)\b")
_EXPLICIT_YEAR_RE = re.compile(
    r"(?:year\s+built|built\s+in|date\s+of\s+construction|constructed\s+in|"
    r"erected\s+in|original\s+construction|year\s+of\s+construction)"
    r"\D{0,20}(1[89]\d{2}|20[0-2]\d)",
    re.IGNORECASE,
)

# Years that appear on NYC drawings as *code vintages*, not construction dates.
# Without this, the fallback minimum-year scan reads "1968 Building Code" — which
# is cited routinely on alterations to existing buildings — as a construction
# date of 1968, and 1938/1961 (Multiple Dwelling Law, Zoning Resolution) do the
# same. 1987 is excluded because a packet that correctly states the asbestos rule
# ("constructed after April 1, 1987") would otherwise be read as being built that
# year. Excluding these can only cause a *missed* pre-1987 detection when the
# building genuinely dates to one of them, and the finding is written to ask for
# confirmation rather than to assert, so that direction is the safe one.
_CODE_VINTAGE_YEARS = frozenset({1916, 1938, 1961, 1968, 1987, 2008, 2014, 2022})

_NYC_GATES = {
    "rdp": "Registered Design Professional (PE/RA) as Applicant of Record",
    "lmp": "Licensed Master Plumber filing",
    "lme": "Licensed Master Electrician filing",
    "gc": "Licensed General Contractor work permit",
    "asbestos": "DEP asbestos investigation (ACP-5 / ACP-7)",
    "lpc": "Landmarks Preservation Commission",
    "tpp": "Tenant Protection Plan",
    "energy": "NYC Energy Conservation Code analysis + progress inspection",
    "special_inspection": "Special / progress inspections (Technical Reports)",
    "flood": "Flood-resistant construction (BC Appendix G)",
    "fdny": "FDNY (energy storage / rooftop access)",
    "co": "New or amended Certificate of Occupancy",
}


def _has_phrase(corpus: str, phrases: tuple[str, ...]) -> bool:
    return any(p in corpus for p in phrases)


def _has_token(corpus: str, tokens: tuple[str, ...]) -> bool:
    return any(re.search(rf"(?<!\w){re.escape(t)}", corpus) for t in tokens)


def _construction_year(corpus: str) -> tuple[Optional[int], bool]:
    """
    (year, was_explicit) — the building's construction year if determinable.

    An explicit "year built: 1928" is trusted outright. Otherwise the oldest
    plausible year on the sheets is used as a weak proxy, with known code-vintage
    years filtered out. `was_explicit` is returned so the caller can set finding
    confidence honestly rather than treating a guess like a fact.
    """
    explicit = _EXPLICIT_YEAR_RE.search(corpus)
    if explicit:
        try:
            return int(explicit.group(1)), True
        except ValueError:
            pass
    years = [
        int(m.group(1)) for m in _YEAR_RE.finditer(corpus)
        if int(m.group(1)) not in _CODE_VINTAGE_YEARS
    ]
    return (min(years), False) if years else (None, False)


def _landmark_status(corpus: str) -> Optional[bool]:
    """
    True / False / None — is this property actually landmarked?

    True when a landmark phrase appears without a negative answer beside it;
    False when every mention is answered negatively (a form field label with
    "Not indicated"); None when the packet never raises the subject.

    Distinguishing these matters because the finding tells the applicant to stop
    and go to another agency first. Firing it on a Queens two-family with no
    landmark status is the kind of noise that teaches people to skim findings.
    """
    saw_any = False
    for match in _LANDMARK_PHRASE_RE.finditer(corpus):
        saw_any = True
        after = corpus[match.end(): match.end() + _LANDMARK_WINDOW]
        # Negation lands on either side depending on phrasing: a form field
        # answers after ("Landmark: Not indicated"), prose negates before
        # ("property is not located in a historic district").
        before = corpus[max(0, match.start() - _LANDMARK_WINDOW): match.start()]
        if _NEGATIVE_ANSWER_RE.search(after) or _PRE_NEGATION_RE.search(before):
            continue
        return True
    return False if saw_any else None


def _related_job_linked(corpus: str) -> Optional[bool]:
    """
    True / False / None — is an electrical job linked as a Related Job?

    Looks at the text around each "Related Job" mention rather than at the
    phrase itself. A negative marker in the window ("not entered", "n/a") wins
    over a job number elsewhere on the sheet, because the electrical filing's
    own number appears on the electrical sheet whether or not it was ever
    carried onto the PW1. None means the packet never mentions the field, which
    is reported as ambiguous rather than asserted.
    """
    found_any = False
    for match in _RELATED_JOB_RE.finditer(corpus):
        found_any = True
        window = corpus[match.end(): match.end() + _RELATED_JOB_WINDOW]
        if _NOT_ENTERED_RE.search(window):
            return False
        if _JOB_NUMBER_RE.search(window):
            return True
    return None if not found_any else None


def run(state: PermitReviewState) -> dict[str, Any]:
    log: list[str] = []
    findings: list[Finding] = []

    jurisdiction = state.get("jurisdiction")
    if normalize_jurisdiction(jurisdiction) != NYC:
        # Not an error — the graph routes other jurisdictions past this node, and
        # this guard makes the node safe to call directly in tests.
        log.append(f"[{AGENT_NAME}] skipped — jurisdiction={jurisdiction}")
        return {"agent_log": log}

    permit_type = state.get("classified_permit_type")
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

    # ── scope flags ───────────────────────────────────────────────────────────
    rdp_present = _has_phrase(corpus, _RDP_SIGNALS) or _has_token(corpus, _RDP_TOKENS)

    plumbing_scope = _has_phrase(corpus, _PLUMBING_SIGNALS)
    lmp_present = _has_phrase(corpus, _LMP_SIGNALS)
    electrical_scope = _has_phrase(corpus, _ELECTRICAL_SIGNALS)
    lme_present = _has_phrase(corpus, _LME_SIGNALS)
    gc_present = _has_phrase(corpus, _GC_SIGNALS)

    # What the applicant told the builder outranks what the drawings look like.
    #
    # The builder had recorded, from plain answers, that this property is not
    # landmarked, is outside the flood zone, involves no cellar work and no CO
    # change. The scan warned about all four anyway, because this node reads
    # the corpus and the corpus contains the words — the plan sheet literally
    # says "NO HISTORIC DISTRICT OR INDIVIDUAL LANDMARK PER OWNER".
    #
    # `builder_conditions` already carries those answers for missing_document
    # (3d0f1ae). It never reached here, so the checklist stopped requiring the
    # documents while this node went on warning about them — one report
    # disagreeing with itself.
    #
    # Only ever overrides a corpus GUESS with a stated fact. A key the
    # applicant never answered is absent, and the corpus reading stands.
    stated = state.get("builder_conditions") or {}

    def _stated(key: str, corpus_value):
        return stated[key] if key in stated else corpus_value

    asbestos_present = _has_phrase(corpus, _ASBESTOS_SIGNALS)
    landmark_present = _stated(
        "nyc_landmark_or_historic", _landmark_status(corpus) is True
    )
    lpc_approval_present = _has_phrase(corpus, _LPC_APPROVAL_SIGNALS)
    occupied_present = _has_phrase(corpus, _OCCUPIED_SIGNALS)
    coop_or_condo = (
        False if _has_phrase(corpus, _FEE_SIMPLE_SIGNALS)
        else True if _has_phrase(corpus, _COOP_CONDO_SIGNALS)
        else None
    )
    co_change = _stated("nyc_co_change", _has_phrase(corpus, _CO_CHANGE_SIGNALS))
    flood_present = _stated("nyc_flood_zone", _has_phrase(corpus, _FLOOD_SIGNALS))
    energy_present = _has_phrase(corpus, _ENERGY_SIGNALS)
    si_present = _has_phrase(corpus, _SPECIAL_INSPECTION_SIGNALS)
    ess_present = _has_phrase(corpus, _ESS_SIGNALS)
    related_job_linked = _related_job_linked(corpus)

    # Type is a stronger signal than keywords for scope that is near-certain.
    if permit_type in ("kitchen_remodel", "bathroom_remodel"):
        plumbing_scope = True
    if permit_type in ("electrical_panel_upgrade", "solar_storage"):
        electrical_scope = True
    if permit_type in ("adu", "addition"):
        co_change = True

    year_built, year_explicit = _construction_year(corpus)
    # Unknown year is NOT treated as "post-1987". Most of the NYC housing stock
    # predates 1987, so assuming the exemption is the unsafe direction — the same
    # reasoning austin_review applies to an unparseable square footage.
    asbestos_required = year_built is None or year_built < _ASBESTOS_CUTOFF_YEAR

    # Cellar conflict: the packet talks about a cellar AND about habitable space.
    cellar_conflict = _stated("nyc_cellar_conflict", (
        _has_phrase(corpus, _CELLAR_SIGNALS)
        and _has_phrase(corpus, _HABITABLE_SIGNALS)
        and permit_type in ("adu", "garage_conversion", "addition")
    ))

    # ── which gates this packet likely passes through ─────────────────────────
    gates: list[str] = ["rdp"]
    if plumbing_scope:
        gates.append("lmp")
    if electrical_scope:
        gates.append("lme")
    gates.append("gc")
    if asbestos_required:
        gates.append("asbestos")
    if landmark_present:
        gates.append("lpc")
    if occupied_present:
        gates.append("tpp")
    gates.extend(["energy", "special_inspection"])
    if flood_present:
        gates.append("flood")
    if ess_present or permit_type == "solar_storage":
        gates.append("fdny")
    if co_change:
        gates.append("co")
    seen: list[str] = []
    for g in gates:
        if g not in seen:
            seen.append(g)
    gates = seen

    log.append(
        f"[{AGENT_NAME}] flags rdp={rdp_present} plumbing={plumbing_scope}/"
        f"lmp={lmp_present} electrical={electrical_scope}/lme={lme_present} "
        f"gc={gc_present} asbestos_req={asbestos_required} "
        f"year_built={year_built}{'' if year_explicit else ' (inferred)'} "
        f"landmark={landmark_present}/approval={lpc_approval_present} "
        f"occupied={occupied_present} coop_or_condo={coop_or_condo} "
        f"co_change={co_change} flood={flood_present} energy={energy_present} "
        f"si={si_present} ess={ess_present} cellar_conflict={cellar_conflict}"
    )
    log.append(f"[{AGENT_NAME}] likely gates: {', '.join(gates)}")

    # ── findings ──────────────────────────────────────────────────────────────

    # 1. Registered Design Professional. The highest-severity NYC finding, because
    #    it is not a correction — an application without an RDP cannot be
    #    submitted at all.
    if not rdp_present:
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id="rdp_sealed_drawings",
            title="No Registered Design Professional identified",
            description=(
                "Every job filing in DOB NOW: Build must be submitted by a New "
                "York State licensed Professional Engineer or Registered "
                "Architect, who becomes the Applicant of Record and must sign "
                "and seal the drawings. A registered Filing Representative may "
                "prepare the application but may not submit it, and an owner "
                "cannot self-file. Nothing in this packet names a PE or RA. "
                "Note that a professional seal is often a stamped image rather "
                "than text, so if the drawings are sealed, this may be a limit "
                "of the text scan rather than a gap in the filing — confirm the "
                "title block before treating it as an omission."
            ),
            severity="critical",
            status="missing",
            evidence=None,
            confidence=0.6,
        ))

    # 2. Plumbing without a Licensed Master Plumber.
    if plumbing_scope and not lmp_present:
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id="plumbing_lmp_filing",
            title="Plumbing scope with no Licensed Master Plumber filing",
            description=(
                "In New York City only a Licensed Master Plumber may file for "
                "plumbing or fuel-gas work — not the owner, not the general "
                "contractor, and not the architect. Minor repair and "
                "replacement work goes on a Limited Alteration Application "
                "(LAA), which is issued only to an LMP; scope beyond a Limited "
                "Plumbing Alteration additionally requires PE or RA drawings. "
                "This packet shows plumbing scope but names no LMP and "
                "references no plumbing application, so the plumbing portion is "
                "not yet fileable."
            ),
            severity="high",
            status="missing",
            evidence=None,
            confidence=0.62,
        ))

    # 3. Electrical without a Licensed Master Electrician.
    if electrical_scope and not lme_present:
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id="electrical_lme_filing",
            title="Electrical scope with no Licensed Master Electrician filing",
            description=(
                "Electrical work in New York City is a separate filing that only "
                "a NYC Licensed Master Electrician may submit, through DOB NOW: "
                "Build. The LME must work for a registered NYC electrical firm "
                "and maintain a place of business in the city rather than a home "
                "office (AC §28-408, §28-410). Homeowners cannot self-file "
                "electrical work under any circumstances. This packet shows "
                "electrical scope but names no LME."
            ),
            severity="high",
            status="missing",
            evidence=None,
            confidence=0.62,
        ))

    # 4. Asbestos investigation.
    if asbestos_required and not asbestos_present:
        if year_built is not None:
            year_note = (
                f" The packet gives a construction year of {year_built}."
                if year_explicit else
                f" The earliest year referenced in the packet is {year_built}, "
                "which is a weak proxy for the construction date."
            )
        else:
            year_note = (
                " No construction year was found in the packet, and an unknown "
                "year is treated as pre-1987 here because most of the city's "
                "housing stock is."
            )
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id="asbestos_investigation",
            title="No asbestos investigation for a pre-1987 building",
            description=(
                "DEP requires an asbestos investigation by a Certified Asbestos "
                "Investigator before DOB will issue a permit for work in a "
                "building constructed before April 1, 1987; AC §28-106.1 exempts "
                "buildings constructed after that date. The usual outcome is an "
                "ACP-5 Asbestos Assessment Report filed in DEP's ARTS system, "
                "with the control number carried onto the PW1; where abatement "
                "is needed it becomes an ACP-7 followed by an ACP-21."
                f"{year_note} Neither an ACP form nor an exemption claim appears "
                "in this packet, and DOB verifies this before the permit issues."
            ),
            severity="high",
            status="missing",
            evidence=None,
            confidence=0.7 if year_explicit else 0.55,
        ))

    # 5. Landmarks. Sequencing is the point: LPC comes BEFORE the DOB filing, so
    #    discovering it late is not a correction, it is a restart. Suppressed
    #    once the approval itself is in the packet — telling an applicant who
    #    already holds a Certificate of No Effect that they need one is exactly
    #    the noise that trains people to skim past findings.
    if landmark_present and not lpc_approval_present:
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id="landmarks_approval",
            title="Landmark / historic district — LPC permit must precede the DOB filing",
            description=(
                "Work on a designated landmark or on a building in a historic "
                "district needs a Landmarks Preservation Commission permit "
                "BEFORE the DOB application, and the LPC approval has to be "
                "uploaded with the initial filing. LPC issues a Certificate of No "
                "Effect where the work needs a DOB permit but does not affect "
                "protected features, a Permit for Minor Work where it affects "
                "protected features but needs no DOB permit, and a Certificate of "
                "Appropriateness for substantial work. Applications go through "
                "LPC's Portico portal. The ordering matters: this is not a "
                "condition that can be cleared after DOB objections."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.65,
        ))

    # 6. Tenant Protection Plan.
    if occupied_present and "tenant protection" not in corpus:
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id="tenant_protection_plan",
            title="Occupied building with no Tenant Protection Plan",
            description=(
                "Where any dwelling unit will be occupied during construction, "
                "the construction documents must include a Tenant Protection "
                "Plan signed by both the Registered Design Professional and the "
                "owner (AC §28-104.8.4). It must address egress, fire safety, "
                "structural safety, health requirements, housing standards and "
                "noise. The TPP is approved after the job filing but BEFORE the "
                "permit issues, the owner must give DOB 72 hours' written notice "
                "before work starts (Local Law 154 of 2017), and a Notice to "
                "Occupants must be distributed to every occupied unit and posted "
                "in the lobby and on each floor (Local Law 106 of 2019)."
            ),
            severity="high",
            status="missing",
            evidence=None,
            confidence=0.6,
        ))

    # 7. Energy analysis.
    if not energy_present:
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id="energy_analysis",
            title="No NYC Energy Conservation Code analysis on the plans",
            description=(
                "Compliance with the NYC Energy Conservation Code is shown as a "
                "tabular energy analysis on the drawings, with the correct "
                "residential or commercial NYCECC statements and the associated "
                "progress inspections identified. Applications complete on or "
                "after 2026-03-30 fall under the 2025 NYCECC, which is based on "
                "the 2024 IECC and ASHRAE 90.1-2022; note that under the 2025 "
                "code historic buildings are no longer automatically exempt. If "
                "REScheck is used it must be the 2025 New York City version — "
                "the IECC version of REScheck is not accepted."
            ),
            severity="medium",
            status="missing",
            evidence=None,
            confidence=0.55,
        ))

    # 8. Special inspections.
    if not si_present:
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id="technical_reports_special_inspections",
            title="No special inspections or Technical Reports identified",
            description=(
                "Technical Reports (TR1 and companions) identifying the Special "
                "Inspection Agency are part of the filing, and the responsible "
                "agencies must be named before a permit issues. The Special "
                "Inspector must be a third party — they may not work for the "
                "General Contractor. For one- and two-family work there is real "
                "relief available: a registered design professional with relevant "
                "experience may perform most special inspections on Occupancy "
                "Group R-3 buildings three stories or less, though excavation and "
                "foundation work needs additional qualifications."
            ),
            severity="medium",
            status="missing",
            evidence=None,
            confidence=0.55,
        ))

    # 9. Flood.
    if flood_present and "substantial improvement" not in corpus:
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id="flood_compliance",
            title="Flood zone referenced without a substantial-improvement calculation",
            description=(
                "DOB is the city's Floodplain Administrator and NYC Building "
                "Code Appendix G governs work in the floodplain. The threshold "
                "concept is substantial improvement: where the cost of the work "
                "equals or exceeds 50 percent of the pre-improvement market value "
                "of the structure, the entire building must be brought into full "
                "flood-zone compliance as if newly built. The packet references "
                "flood conditions but shows no substantial-improvement "
                "calculation. Plans should carry the FIRM/PFIRM reference, the "
                "base flood elevation, the design flood elevation, and the "
                "calculation itself."
            ),
            severity="high",
            status="missing",
            evidence=None,
            confidence=0.62,
        ))

    # 10. Cellar vs basement — the classic NYC conversion rejection.
    if cellar_conflict:
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id="cellar_basement_determination",
            title="Cellar referenced alongside habitable space",
            description=(
                "New York City distinguishes a basement, which has at least half "
                "its height above curb level, from a cellar, which has more than "
                "half below. The difference is not cosmetic: a basement is a "
                "story and can contain a legal dwelling unit, while a cellar is "
                "not a story and generally cannot. City of Yes lists basement "
                "apartments among the eligible ADU typologies; cellar apartments "
                "are not eligible. This packet uses the word 'cellar' while also "
                "describing habitable space. Because the two words are used "
                "interchangeably in ordinary speech, confirm which one the "
                "section drawing actually shows relative to curb level — a "
                "drawing that contradicts the label is a routine rejection."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.6,
        ))

    # 11a. Solar Related Job linkage.
    if permit_type == "solar_storage" and related_job_linked is not True:
        unresolved = related_job_linked is None
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id="electrical_related_job_link",
            title=("Electrical job not linked as a Related Job on the PW1"
                   if not unresolved else
                   "Related Job linkage to the electrical filing not shown"),
            description=(
                "On a New York City solar filing the electrical job number — the "
                "LME's ED16A — must be entered as a Related Job on the PW1 tab "
                "BEFORE the Alteration application is submitted. If it is not, a "
                "Post Approval Amendment must be filed to add it before any "
                "permit can issue, and the electrical permit must in any case be "
                "issued before the General Contractor can request the solar work "
                "permit. This packet "
                + ("shows the Related Job field without a job number entered."
                   if not unresolved else
                   "does not show the Related Job field on the PW1 at all.")
                + " This is a pure sequencing defect: nothing about the design or "
                "the equipment is wrong, and the cost of missing it is an "
                "amendment cycle on an otherwise approvable job."
            ),
            severity="critical" if not unresolved else "high",
            status="missing" if not unresolved else "ambiguous",
            evidence=None,
            confidence=0.72 if not unresolved else 0.55,
        ))

    # 11. Energy storage — FDNY is a separate AHJ with a hard prerequisite.
    if ess_present and permit_type == "solar_storage":
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id="ess_fdny_certificate_of_approval",
            title="Energy storage requires an FDNY Certificate of Approval",
            description=(
                "Energy storage in New York City is governed by 2022 NYC Fire "
                "Code §608 and FDNY rule 3 RCNY §608-01, and it is a separate "
                "filing from the solar work. Every ESS product must hold an FDNY "
                "Certificate of Approval before any site-specific plan review "
                "will be considered — no COA, no review. The COA rests on UL "
                "1741, UL 1973 and UL 9540 listings plus full-scale UL 9540A "
                "thermal-runaway testing and a Hazard Mitigation Analysis sealed "
                "by a NYS PE or RA. A DOB construction work permit is required "
                "for every stationary ESS regardless of size; outdoor stationary "
                "units of 2 kWh or less are the only ones excepted from the COA. "
                "All indoor systems, and outdoor systems over 20 kWh aggregate, "
                "must additionally be inspected and permitted by FDNY."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.7,
        ))

    log.append(f"[{AGENT_NAME}] complete — {len(findings)} finding(s)")

    return {
        "nyc_rdp_identified": rdp_present,
        "nyc_plumbing_scope": plumbing_scope,
        "nyc_licensed_plumber_identified": lmp_present,
        "nyc_electrical_scope": electrical_scope,
        "nyc_licensed_electrician_identified": lme_present,
        "nyc_asbestos_investigation_required": asbestos_required,
        "nyc_year_built": year_built,
        "nyc_landmark_or_historic": landmark_present,
        "nyc_lpc_approval_present": lpc_approval_present,
        "nyc_occupied_during_construction": occupied_present,
        "nyc_coop_or_condo": coop_or_condo,
        "nyc_co_change": co_change,
        "nyc_flood_zone": flood_present,
        "nyc_ess_present": ess_present,
        "nyc_solar_related_job_linked": related_job_linked,
        "nyc_cellar_conflict": cellar_conflict,
        "nyc_review_gates": [_NYC_GATES[g] for g in gates],
        "findings": findings,
        "agent_log": log,
    }
