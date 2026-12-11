"""
Jurisdiction registry — the second axis of every workflow lookup.

Until 2026-07-28 PermitPilot was implicitly San José-only: checklists, policy
corpora, zoning lookups, and agent findings all hard-coded California code
citations and San José process (SJePlans, Form 312, Title 20). Austin, TX runs
a completely different stack — 2024 I-Codes instead of the California codes,
Austin Build + Connect instead of SJePlans, a municipal electric utility
instead of PG&E — and in at least one case an *inverted* rule: Austin abolished
parking minimums in late 2023, so San José's replacement-parking conditional on
non-ADU garage conversions is affirmatively wrong there.

New York City (added 2026-08-13) makes the same point twice over. On the parking
axis it gives a *third* answer — City of Yes replaced a citywide mandate with
three transit zones, then exempted conversions and ADUs from all of them — so
"parking minimums are gone" is right in Austin, wrong in San José, and only
conditionally right in NYC. And on ADU owner-occupancy it is the exact inverse of
Austin: HOME deleted the requirement, City of Yes imposes it.

San Francisco (added 2026-08-14) is the case that broke the *other* assumption.
It is California — same CRC, same Title 24, same CALGreen, same PG&E — and
almost none of San José's process. So the danger reverses: NYC failed loudly by
citing a code the city does not adopt, while SF fails **silently**, by omitting a
requirement that does apply. That is why `is_san_jose()` no longer exists; see
the capability predicates below, and §0 of the San Francisco dossier.

That is why jurisdiction is a **required, user-declared** field rather than
something classified from packet text. A wrong jurisdiction doesn't degrade the
review gracefully; it produces confident findings against the wrong code — or,
worse, a clean-looking report missing the one document that gets it returned.

See `docs/research/{austin,nyc,san_francisco}_permits.md` for the full
comparison tables and the source URLs behind each jurisdiction's code stack.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from datetime import date

# Canonical slugs. These are the only values allowed to reach the pipeline.
SAN_JOSE = "san_jose"
AUSTIN = "austin"
NYC = "nyc"
SAN_FRANCISCO = "san_francisco"

# San José is the default only for legacy rows written before jurisdiction
# existed. New submissions must declare one explicitly — the API rejects a
# missing value rather than silently defaulting.
LEGACY_DEFAULT_JURISDICTION = SAN_JOSE

# Code families. This is the axis `applies_california_code` reads, and it is a
# family rather than a boolean because the third value is real: NYC adopts no
# residential code at all — its Building Code governs 1–2 family dwellings via
# Appendix M — so "not California" and "model codes" are different answers.
CODE_FAMILY_CALIFORNIA = "california"   # CRC/CBC/CEC/CPC/CMC, Title 24, CALGreen
CODE_FAMILY_MODEL = "model_codes"       # I-Codes + NEC, with local amendments
CODE_FAMILY_NYC = "nyc"                 # NYC Construction Codes, sui generis

# How long a `code_basis` may go unverified before the test suite fails.
#
# 550 days ≈ 18 months, chosen against California's three-year triennial cycle:
# short enough that every jurisdiction is re-checked at least twice per cycle,
# long enough that it does not nag. The 2022→2025 rollover went unnoticed for
# seven months precisely because nothing could fail on a date.
CODE_BASIS_MAX_AGE_DAYS = 550


@dataclass(frozen=True)
class JurisdictionSpec:
    """
    Declarative description of one jurisdiction.

    Fields:
      slug              — canonical identifier, used in paths and DB rows
      display_name      — human label for reports and UI
      state             — two-letter state code
      data_dir          — subdirectory under backend/data/{checklists,embeddings}
      permit_portal     — the submission system, named in findings
      code_basis        — one-line summary of the adopted code stack, surfaced
                          in reports and on the review form so the user can see
                          which code we reviewed against
      code_basis_verified — ISO date this code stack was last checked against
                          the authority's own published list. Code editions roll
                          over on a schedule (California is triennial), and a
                          stale `code_basis` is a confident, user-facing claim
                          about the wrong code. `test_code_basis_is_not_stale`
                          fails once this passes CODE_BASIS_MAX_AGE_DAYS, which
                          is the only mechanism that can catch a fact that goes
                          wrong while nobody edits the file. See the 2026-08-14
                          entry in AGENTS.md for the miss this prevents.
      electric_utility  — utility whose service application gates the permit
      supports_zoning_lookup — whether a parcel/GIS lookup is wired up. San José
                          has a live GIS integration; Austin does not yet, so the
                          zoning node self-skips rather than emitting a
                          misleading "could not geocode" finding.
    """
    slug: str
    display_name: str
    state: str
    data_dir: str
    permit_portal: str
    #: The office an applicant confirms requirements with, named in the report
    #: disclaimer. Every value below is lifted from that city's own checklist
    #: header, not written from memory.
    #:
    #: The disclaimer used to end "...confirm requirements directly with the
    #: San José Development Services Permit Center" on EVERY report, so an
    #: Austin or New York applicant was pointed at a California office. A
    #: report's last sentence telling somebody where to go is a bad place to
    #: name the wrong city.
    permit_authority: str
    code_basis: str
    electric_utility: str
    # Deliberately NOT defaulted. A new jurisdiction must state which code
    # family it belongs to, because the wrong answer here is silent: inheriting
    # "california" would cite Title 24 at Texas, and inheriting "model_codes"
    # would withhold it from San Francisco.
    code_family: str
    adu_owner_occupancy_required: bool
    # The flagship inverted rule, and the reason jurisdiction is a required
    # field at all. Four cities, and it is NOT a two-valued question:
    # San José requires replacement parking on a non-ADU garage conversion,
    # Austin abolished minimums citywide in 2023, San Francisco abolished them
    # in 2019, and NYC replaced the citywide mandate with three transit zones
    # then exempted conversions and ADUs from all of them. Three of the four
    # answer "no" for different reasons, which is exactly why "not San José"
    # is a tempting and wrong way to express it.
    replacement_parking_on_conversion: bool
    code_basis_verified: str = ""
    supports_zoning_lookup: bool = False
    aliases: tuple[str, ...] = field(default_factory=tuple)


_JURISDICTIONS: tuple[JurisdictionSpec, ...] = (
    JurisdictionSpec(
        slug=SAN_JOSE,
        display_name="San José, CA",
        state="CA",
        data_dir="san_jose",
        permit_portal="SJPermits.org / SJePlans",
        permit_authority="San José Development Services Permit Center",
        # Corrected 2026-08-14. This read "2022 California Residential Code"
        # for seven months after California's triennial rollover — the 2025
        # Title 24 edition published 2025-07-01 and governs every application
        # filed on or after 2026-01-01. San José adopts it with SJMC Title 24
        # amendments. Nothing failed, because no test can assert "current"
        # without a clock; `code_basis_verified` is that clock.
        code_basis=(
            "2025 California Residential Code (CRC) with San José Municipal "
            "Code Title 24 amendments, 2025 California Electrical / Plumbing / "
            "Mechanical Codes, Title 24 Part 6 energy, CALGreen (Part 11) — "
            "effective 2026-01-01"
        ),
        code_basis_verified="2026-08-14",
        electric_utility="PG&E",
        code_family=CODE_FAMILY_CALIFORNIA,
        # Form 312 Property Owner Declaration. California's AB 976 bars cities
        # from *requiring* owner occupancy to build or rent an ADU, so what
        # survives here is the declaration itself rather than a restriction —
        # but the packet is still expected to carry it.
        adu_owner_occupancy_required=True,
        # Title 20 Ch. 20.90 — a non-ADU garage conversion must replace
        # the displaced covered parking. The only "yes" of the four.
        replacement_parking_on_conversion=True,
        supports_zoning_lookup=True,
        aliases=("sanjose", "san_jose_ca", "sj", "sjc", "san jose", "san josé"),
    ),
    JurisdictionSpec(
        slug=AUSTIN,
        display_name="Austin, TX",
        state="TX",
        data_dir="austin",
        permit_portal="Austin Build + Connect (AB+C)",
        permit_authority="Austin Development Services Department",
        code_basis=(
            "2024 IRC with City of Austin Ch. 25-12 amendments, 2023 NEC, "
            "2024 UPC / UMC, 2024 IECC, 2024 IFC / IWUIC, 2024 ISPSC"
        ),
        code_basis_verified="2026-07-28",
        electric_utility="Austin Energy",
        code_family=CODE_FAMILY_MODEL,
        # HOME Phase 1 deleted the owner-occupancy requirement outright, and
        # Austin has no equivalent declaration form.
        adu_owner_occupancy_required=False,
        # Abolished citywide in late 2023.
        replacement_parking_on_conversion=False,
        # Live since 2026-09-24: the City of Austin's own address, zoning and
        # jurisdiction layers. Subchapter F FAR and impervious cover stay
        # declarative in austin_review — the GIS supplies the DISTRICT and
        # whether the address is full-purpose or ETJ, not the envelope
        # arithmetic. Austin publishes no parcel fabric (its parcel layer is
        # city-OWNED property), so lot area still comes from the applicant.
        supports_zoning_lookup=True,
        aliases=("austin_tx", "atx", "austin texas", "city of austin"),
    ),
    JurisdictionSpec(
        slug=NYC,
        display_name="New York City, NY",
        state="NY",
        data_dir="nyc",
        permit_portal="DOB NOW: Build",
        permit_authority="NYC Department of Buildings",
        code_basis=(
            "2022 NYC Construction Codes (2015 IBC base, eff. 2022-11-07), "
            "2025 NYC Electrical Code (NFPA 70-2020 base), 2025 NYC Energy "
            "Conservation Code (enforced from 2026-03-30), 2022 NYC Fire Code"
        ),
        code_basis_verified="2026-08-13",
        electric_utility="Con Edison",
        code_family=CODE_FAMILY_NYC,
        # City of Yes for Housing Opportunity imposed it — the exact inverse of
        # Austin's HOME amendments, and the reason this is a per-jurisdiction
        # flag rather than something derived from the code family.
        adu_owner_occupancy_required=True,
        # City of Yes kept three transit zones but exempted conversions
        # and ADUs from all of them, so the answer for our types is "no".
        replacement_parking_on_conversion=False,
        # Live since 2026-09-24: NYC GeoSearch resolves the address to a BBL
        # and PLUTO returns the tax lot. PLUTO also carries year built and
        # residential unit count, which are what decide the pre-April-1987
        # asbestos gate and the one-or-two-family ceiling-height threshold.
        # `nyc_review` still handles the Zoning Resolution envelope — FAR,
        # yards, sky exposure plane — as declarative "show your math"
        # findings; the lookup supplies the DISTRICT and the lot area, not
        # the bulk arithmetic.
        supports_zoning_lookup=True,
        # Boroughs are aliases on purpose: DOB is the AHJ for all five, and a
        # user is likelier to type "Brooklyn" than "New York City".
        aliases=(
            # "new_york_city_ny" is the collapsed form of the display name
            # "New York City, NY". Without it the display name does not round
            # trip — which is the same failure accent-folding exists to prevent
            # for "San José, CA", and it is pinned by a test over every spec.
            "new_york_city_ny", "new_york_city", "new york city",
            "new_york_ny", "new york ny", "new york", "new_york",
            "city of new york", "nyc_ny", "ny_ny",
            "manhattan", "brooklyn", "queens", "bronx", "the bronx",
            "staten island", "staten_island",
        ),
    ),
    JurisdictionSpec(
        slug=SAN_FRANCISCO,
        display_name="San Francisco, CA",
        state="CA",
        data_dir="san_francisco",
        # Deliberately names the ROUTE, not a product. San Francisco launched
        # "PermitSF" (OpenGov) on 2026-02-13, but it carried five permit types
        # at launch and seven by May — none of which are the plan-review types
        # we cover. Writing "PermitSF" here the way we write "SJePlans" would
        # be wrong for every review we actually run, and wrong again next
        # quarter as the migration proceeds. See §3.1 of the dossier.
        permit_portal=(
            "SF DBI — Form 3/8 over-the-counter or in-house electronic plan "
            "review (Bluebeam); Form 1/2 site permit plus addenda"
        ),
        permit_authority="San Francisco Department of Building Inspection (DBI)",
        code_basis=(
            "2025 California Residential Code (CRC) as amended by the 2025 San "
            "Francisco Building Code, 2025 SF Electrical / Plumbing / "
            "Mechanical Codes, Title 24 Part 6 energy, 2025 SF Green Building "
            "Code, SF Housing and Existing Building Codes — operative "
            "2026-01-01, no grace period"
        ),
        code_basis_verified="2026-08-14",
        electric_utility="PG&E",
        # The whole point of the fourth city: same code family as San José,
        # almost none of the same process.
        code_family=CODE_FAMILY_CALIFORNIA,
        # AB 976 (eff. 2024-01-01) bars California cities from requiring owner
        # occupancy to build or rent an ADU. San Francisco therefore has no
        # Form 312 analogue and asking for one would invent a document.
        adu_owner_occupancy_required=False,
        # Abolished citywide — ordinance signed 2018-12-21, effective January
        # 2019, the first major US city to do so.
        replacement_parking_on_conversion=False,
        # Live since 2026-09-24, and the last of the four. DataSF's parcel
        # table carries the block-lot, the zoning code and the district name on
        # one row, so San Francisco needs no address service and no
        # point-in-polygon query — the simplest of the four integrations.
        # Lot area is not published there, so `sf_review` and the envelope
        # still take it from the applicant.
        supports_zoning_lookup=True,
        aliases=(
            # "san_francisco_ca" is the collapsed display name — without it
            # "San Francisco, CA" does not round trip, the same failure that
            # bit "New York City, NY".
            "san_francisco_ca", "sanfrancisco", "san francisco", "sf", "sf_ca",
            "sfo", "city and county of san francisco", "city of san francisco",
        ),
    ),
)


_BY_SLUG: dict[str, JurisdictionSpec] = {j.slug: j for j in _JURISDICTIONS}

_BY_ALIAS: dict[str, str] = {}
for _spec in _JURISDICTIONS:
    _BY_ALIAS[_spec.slug] = _spec.slug
    for _alias in _spec.aliases:
        _BY_ALIAS[_alias] = _spec.slug


def _strip_accents(value: str) -> str:
    """
    Fold 'San José' → 'San Jose'. The frontend label carries the accent and
    users paste it back in; without this the alias table would miss.
    """
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", value)
        if not unicodedata.combining(ch)
    )


def normalize(value: str | None) -> str | None:
    """
    Map any user-supplied jurisdiction string to a canonical slug.

    Accepts the canonical slug, the display name, and the aliases declared on
    each spec, case- and accent-insensitively. Returns None for unrecognized
    input so callers can raise a validation error — never guesses.
    """
    if not value:
        return None
    folded = _strip_accents(str(value)).strip().lower()
    if not folded:
        return None
    # Try the raw folded form first (catches "san jose"), then the
    # underscore-collapsed form (catches "San_Jose" and "san-jose").
    if folded in _BY_ALIAS:
        return _BY_ALIAS[folded]
    collapsed = folded.replace(" ", "_").replace("-", "_").replace(",", "")
    # Drop a trailing state suffix: "austin_tx" is an alias, but "austin_texas"
    # and "san_jose_california" should resolve too. "_new_york" is safe to strip
    # even though "new_york" is itself an alias — the bare alias is shorter than
    # the suffix, so `endswith` cannot match it and strip it to nothing.
    for suffix in ("_california", "_texas", "_new_york"):
        if collapsed.endswith(suffix):
            collapsed = collapsed[: -len(suffix)]
    return _BY_ALIAS.get(collapsed)


def get_jurisdiction(value: str | None) -> JurisdictionSpec | None:
    """Return the JurisdictionSpec for any accepted spelling, or None."""
    slug = normalize(value)
    return _BY_SLUG.get(slug) if slug else None


def is_supported(value: str | None) -> bool:
    """True iff `value` resolves to a registered jurisdiction."""
    return normalize(value) is not None


def display_name_for(value: str | None) -> str:
    """Human label for reports/logs. Falls back to the raw value."""
    spec = get_jurisdiction(value)
    return spec.display_name if spec else str(value or "unknown")


def data_dir_for(value: str | None) -> str:
    """
    Subdirectory name under backend/data/checklists and backend/data/embeddings.
    Falls back to the legacy default so pre-jurisdiction rows still resolve.
    """
    spec = get_jurisdiction(value)
    return spec.data_dir if spec else _BY_SLUG[LEGACY_DEFAULT_JURISDICTION].data_dir


def resolved_display_name_for(value: str | None) -> str:
    """
    Display name under the same fallback `data_dir_for` uses.

    `display_name_for` echoes the raw value, so a legacy NULL row renders as
    "unknown". That is honest in a log line and wrong in a prompt: a NULL row
    loads the San José corpus, so a prompt built from `display_name_for` would
    tell the model it reviews for "unknown" while handing it San José chunks.
    Use this when the name goes into a prompt rather than a log.
    """
    spec = get_jurisdiction(value)
    return (spec or _BY_SLUG[LEGACY_DEFAULT_JURISDICTION]).display_name


# ── Capability predicates ─────────────────────────────────────────────────────
#
# These replaced a single `is_san_jose()` on 2026-08-14. That helper was
# well-named, had an accurate docstring, and was wrong at four of its six call
# sites the moment a second California city appeared — because it quietly
# answered two different questions ("is this San José's *process*" and "is this
# *California*") that are the same question only while San José is the only
# California city.
#
# The rule that came out of it: **name the predicate after the question, not
# after the city.** Each question below has its own membership set, and
# `requires_adu_owner_occupancy` is the proof that the sets genuinely differ —
# it groups San José with NYC and excludes San Francisco, so the split is not
# "California vs. not" either.
#
# Every predicate treats a missing jurisdiction as San José: legacy reviews
# predate the field and preserving their original behaviour is the safe default.


def _spec_or_legacy(value: str | None) -> JurisdictionSpec:
    """Resolve to a spec, falling back to the legacy default for NULL rows."""
    return get_jurisdiction(value) or _BY_SLUG[LEGACY_DEFAULT_JURISDICTION]


def applies_california_code(value: str | None) -> bool:
    """
    True iff this jurisdiction enforces the California building standards —
    CRC, CBC, CEC, CPC, CMC, CFC, Title 24 Part 6 energy and CALGreen.

    Guards the code-compliance findings inside the SHARED type-specialist
    agents. The agents are shared on purpose (reading a plan for scope is
    jurisdiction-neutral); the code they cite is not.

    Getting this wrong is silent in both directions. Citing Title 24 at an
    Austin applicant is a confident claim about a code Texas does not use;
    *withholding* it from a San Francisco applicant drops a requirement their
    reviewer will demand, and the report looks clean while doing it.
    """
    return _spec_or_legacy(value).code_family == CODE_FAMILY_CALIFORNIA


def utility_is_pge(value: str | None) -> bool:
    """
    True iff PG&E is the serving utility.

    Separate from `applies_california_code` on purpose even though the two sets
    happen to coincide today: they are different questions, and California has
    municipal utilities (SMUD, LADWP) that would split them the moment we add
    Sacramento or Los Angeles. An investor-owned utility's approval runs
    *beside* the permit; a municipal one's runs inside it.
    """
    return _spec_or_legacy(value).electric_utility == "PG&E"


def uses_sj_permit_process(value: str | None) -> bool:
    """
    True iff this is San José's own permit process — SJPermits/SJePlans
    routing, San José handouts, San José-specific submittal conventions.

    This one *is* correctly named after a city, because the question genuinely
    is "is this that city's paperwork". That is the distinction: name it after
    the city when the subject is the city's own forms, and after the question
    whenever the subject is a rule the city merely happens to have.
    """
    return normalize(value) in (None, SAN_JOSE)


def requires_adu_owner_occupancy(value: str | None) -> bool:
    """
    True iff the jurisdiction requires the owner to live on-site to build or
    rent an ADU — San José's Form 312 Property Owner Declaration and NYC's City
    of Yes equivalent.

    The membership set here is the argument for this whole module section: it
    groups San José with **New York City** and excludes San Francisco, across
    two thousand miles and two different code stacks. Austin's HOME amendments
    deleted the requirement; California's AB 976 bars cities from imposing it
    at all, which is why San José's own rule now survives only as the
    declaration form rather than as a restriction.

    Note this covers ADUs, not JADUs. AB 1154 (effective 2026-01-01) requires
    owner occupancy for a JADU only where it shares sanitation facilities with
    the main dwelling — a conditional rule that does not fit a boolean and is
    handled per-type rather than here.
    """
    return _spec_or_legacy(value).adu_owner_occupancy_required


def requires_replacement_parking(value: str | None) -> bool:
    """
    True iff converting a garage to non-ADU habitable space obliges the owner
    to replace the displaced covered parking.

    The rule this product exists to get right, and the clearest argument
    against two-valued jurisdiction logic: **three of our four cities answer
    "no" for three different reasons.** Austin abolished minimums citywide in
    2023, San Francisco in 2019, and NYC kept three transit zones but exempted
    conversions and ADUs from all of them. Only San José says yes.

    Both branches matter. Getting it wrong one way invents a requirement; the
    other way reassures the applicant about an exemption from a rule that does
    not exist where they are building.
    """
    return _spec_or_legacy(value).replacement_parking_on_conversion


def extracts_parcel_id(value: str | None) -> bool:
    """
    True iff our extractor can actually find this jurisdiction's parcel
    identifier, so `field_validator` may require one.

    This is a question about the *extractor*, not about the city. Every
    jurisdiction has a parcel ID — San José an APN, Austin a TCAD Property ID,
    NYC a Borough-Block-Lot, San Francisco an Assessor's Block and Lot — but
    `extraction_tools._APN_RE` matches `123-45-678`, which is Santa Clara
    County's format and nobody else's. Requiring a field we cannot extract
    produces a false "missing" finding on every single review, which is exactly
    what Austin ADU reports did for months.

    Widen `_APN_RE` before adding a jurisdiction here, not after.
    """
    return normalize(value) in (None, SAN_JOSE)


def supports_zoning_lookup(value: str | None) -> bool:
    """True iff this jurisdiction has a wired-up parcel/zoning GIS lookup."""
    spec = get_jurisdiction(value)
    return bool(spec and spec.supports_zoning_lookup)


def all_slugs() -> tuple[str, ...]:
    """Canonical slugs of every registered jurisdiction."""
    return tuple(j.slug for j in _JURISDICTIONS)


def iter_jurisdictions() -> tuple[JurisdictionSpec, ...]:
    """All registered jurisdictions — used by the API to advertise options."""
    return _JURISDICTIONS


def stale_code_bases(today: date | None = None) -> tuple[tuple[str, int], ...]:
    """
    Jurisdictions whose `code_basis` needs re-verifying, as (slug, age_days).

    A missing or unparseable `code_basis_verified` counts as infinitely stale —
    an unset date is exactly the state that let the 2022 CRC survive the 2025
    rollover, so it must fail loudly rather than pass by omission.

    `today` is injectable so tests can pin a date instead of depending on when
    they happen to run.
    """
    now = today or date.today()
    stale: list[tuple[str, int]] = []
    for spec in _JURISDICTIONS:
        try:
            verified = date.fromisoformat(spec.code_basis_verified)
        except ValueError:
            stale.append((spec.slug, 10**6))
            continue
        age = (now - verified).days
        if age > CODE_BASIS_MAX_AGE_DAYS:
            stale.append((spec.slug, age))
    return tuple(stale)
