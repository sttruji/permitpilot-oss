"""
One place that rewrites San José code vocabulary into another jurisdiction's.

Every deep-tier vision agent ships a system prompt written in San José's code
language — CRC, CEC, Title 24, CALGreen, "San José reviewers expect". Sending
that prompt unchanged to a vision model looking at an Austin sheet produces
findings that cite California code to an Austin builder: "San José is in Seismic
Design Category D2" on a wind-governed project, "Title 24 notes not shown" in a
city that has never used Title 24.

**This module exists because the same swap table was previously copy-pasted into
two agents and omitted from four others.** That is precisely how the defect
survived a fix: `addition_plan.py` and `garage_conv_plan.py` were corrected on
2026-07-29, while `decks_plan.py`, `kitchen_bath_plan.py`, `solar_site_plan.py`
and `electrical_panel_plan.py` kept emitting California code with no
jurisdiction guard at all. Duplicated knowledge is the bug; one table is the fix.

## What is safe to swap, and what is not

Some California codes are the model code plus state amendments, so section
numbers carry over unchanged and a prefix swap is exact:

  - **CRC → IRC.** The California Residential Code is the IRC with amendments;
    R507.9.2, R311.7.8, R308.4 are the same sections in both.
  - **CEC → NEC.** Likewise, 230.85 / 230.67 / 220.83 / 110.26 are NEC articles.

Others have **no section-level equivalent**, and inventing one would be worse
than saying nothing — a fabricated citation is the fastest way to lose a
professional reader:

  - **CFC 605.11** (solar fire pathways) is California's numbering. The IFC
    renumbered this; rather than guess, the text generalises to the adopted
    fire code without a section number.
  - **Title 24 / CF1R** map to the 2024 IECC as a compliance path, not as a
    numbered section.
  - **CALGreen** has no Austin analogue at all and is dropped, not translated.

Ordering matters: longer, more specific phrases must precede the short prefix
rules, or `CRC R` would fire first and strip the context the longer rules match
on. Each table below is ordered accordingly and is applied in sequence.

## Why the tables are per-jurisdiction

This module originally had one table and applied it to every non-San-José
jurisdiction, on the reasoning that a new city inheriting model-code vocabulary
(IRC/NEC/IECC) was closer to correct than inheriting California's. **New York
City disproved that.** NYC does not adopt the IRC at all — the NYC Building Code,
which is IBC-based, governs one- and two-family dwellings too (see Appendix M).
So the `CRC R` → `IRC R` rule, which is exact for Austin, would have told a
Brooklyn architect about "IRC R507.9.2", a citation to a code their reviewer does
not enforce. That is the same class of confidently-wrong citation this module was
built to stop, arriving through the fallback rather than through a missing guard.

Hence: every jurisdiction declares its own table, and `_GENERIC_SWAPS` is a
deliberately vague safety net for a city that has been registered but whose table
has not been written yet. It names no code and no section number, because saying
"the adopted building code" is useless-but-safe while saying "IRC R507.9.2" is
useful-but-wrong. `tests/test_jurisdiction_routing.py` asserts that every
registered non-San-José jurisdiction has a real table, so the net should never
actually catch anything.
"""
from __future__ import annotations

from typing import Optional

from .jurisdictions import (
    AUSTIN,
    NYC,
    SAN_FRANCISCO,
    SAN_JOSE,
    applies_california_code,
    normalize as normalize_jurisdiction,
)

# Sentences the *entry* agents emit verbatim. These must come first: they
# contain "San José" and "Seismic Design Category D2", so the shorter rules
# further down would fire inside them and produce broken English
# ("Austin is in wind as the governing lateral load ...").
#
# The replacement text is lifted byte-for-byte from the `else` branch these
# agents used to carry, so Austin output is unchanged by the refactor that moved
# the phrasing here.
_AUSTIN_AGENT_SENTENCES: tuple[tuple[str, str], ...] = (
    ("lateral analysis / shear wall / structural calculation",
     "lateral analysis / braced wall / structural calculation"),
    ("San José is in Seismic Design Category D2 — second-story additions need "
     "engineered lateral analysis, and the existing first-story walls and "
     "foundations must be checked for the added seismic mass. Missing lateral "
     "analysis is a classic multi-round correction.",
     "Austin's governing lateral load case is WIND, not seismic — the 2024 IRC "
     "as amended requires a braced wall design, and the existing first-story "
     "walls and foundation must be shown to carry the added load. Missing "
     "lateral design is a classic multi-round correction."),
    ("CRC R303.3 / CALGreen 4.506", "the adopted 2024 IRC R303.3 / 2024 UMC"),

    # Three sentences that were still `if is_san_jose else <Austin>` ternaries
    # inside f-strings and inline conditionals on 2026-08-14 — invisible to the
    # earlier sweep, which only looked at standalone `Finding(...)` sites. Two
    # of them were reaching NYC verbatim ("Austin Energy service application"
    # on a Con Edison packet, "IRC R310" in a city that adopts no IRC). Now
    # written as San José source language and answered here, per city.
    #
    # The article is inside the match on purpose: the old ternary produced
    # "needs a IRC R310".
    ("a CRC R310 emergency escape and rescue opening",
     "an IRC R310 emergency escape and rescue opening"),
    ("permit path, load calculation, PG&E coordination, CEC 230.85 disconnect",
     "load calculation, Austin Energy service application, emergency disconnect"),
    ("checks (ADU forms vs replacement parking, fire separation, egress, "
     "plumbing scope)",
     "checks (energy compliance, fire separation, egress, plumbing scope)"),
)

# Applied in order. Specific phrases first, bare prefixes last.
AUSTIN_SWAPS: tuple[tuple[str, str], ...] = _AUSTIN_AGENT_SENTENCES + (
    # ── Reviewer voice ────────────────────────────────────────────────────────
    ("a San José residential permit reviewer",
     "an Austin, TX residential permit reviewer"),
    ("a San José solar PV permit reviewer",
     "an Austin, TX solar PV permit reviewer"),
    ("San José reviewers expect", "Austin residential plan review expects"),
    ("San José Standard Plan Review expects",
     "Austin residential plan review expects"),
    ("San José Standard Plan Review", "Austin residential plan review"),
    ("San José major-remodel plan check", "Austin residential plan review"),
    # The Austin table had no portal rule at all until 2026-08-15. Latent
    # rather than live — the routing forks that name SJePlans are gated on
    # `uses_sj_permit_process` — but "SJePlans" is in CALIFORNIA_TOKENS, so
    # any future Austin-reachable sentence naming it would leak.
    ("SJePlans", "Austin Build + Connect (AB+C)"),
    ("SJPermits.org", "Austin Build + Connect (AB+C)"),
    ("SJPermits", "Austin Build + Connect (AB+C)"),

    # ── Energy: no Title 24 / CF1R in Texas ───────────────────────────────────
    ("Insulation / Title 24 notes — R-values for new walls/ceiling/floor and "
     "window U-factors or a CF1R-ADD reference (§150.2)",
     "Insulation / 2024 IECC notes — R-values for new walls/ceiling/floor and "
     "window U-factor and SHGC (Austin uses the IECC; there is no Title 24 or CF1R)"),
    ("Insulation / Title 24 notes", "Insulation / 2024 IECC notes"),
    ("Title 24", "2024 IECC"),
    ("CF1R-ALT", "2024 IECC compliance documentation"),
    ("CF1R-ADD", "2024 IECC compliance documentation"),
    ("CF1R", "2024 IECC compliance documentation"),
    ("CALGreen", "the adopted Austin energy and green building requirements"),

    # ── Lateral load: Austin is wind-governed, not seismic ────────────────────
    ("San José is Seismic Design Category D2",
     "Austin's governing lateral load is wind, not seismic — expect wind-bracing "
     "callouts rather than seismic holdowns"),
    ("Seismic Design Category D2",
     "wind as the governing lateral load (not seismic)"),
    ("SDC D2", "wind-governed bracing"),

    # ── Fire code: do NOT invent an IFC section number ────────────────────────
    ("CRC R324 / CFC 605.11",
     "IRC R324 and the adopted International Fire Code solar provisions"),
    ("CFC 605.11", "the adopted International Fire Code solar provisions"),
    ("CFC 1207", "the adopted International Fire Code energy-storage provisions"),
    ("CFC ", "the adopted International Fire Code, "),

    # ── California amendment qualifiers that do not exist in Austin ───────────
    ("(CRC R312.1 California amendment)", "(IRC R312.1)"),
    (" California amendment", ""),

    # ── Model-code prefixes: section numbers carry over unchanged ─────────────
    ("CRC R", "IRC R"),
    ("CRC 4", "IRC 4"),
    ("CEC ", "NEC "),
    ("CBC ", "IBC "),

    # ── Catch-all, MUST stay last ────────────────────────────────────────────
    # The entry agents write prose, not just citations: "Missing depth callouts
    # are a recurring San José deck correction", "San José requires the calc for
    # EVSE permits". The specific reviewer-voice rules above don't match those,
    # so a bare city name survived into Austin-facing findings. Anything more
    # specific must be added ABOVE this line or it will never fire.
    ("San José", "Austin"),
    ("San Jose", "Austin"),
)

# ── New York City ─────────────────────────────────────────────────────────────
#
# The load-bearing difference from Austin: NYC adopts no residential code. The
# NYC Building Code (2015 IBC base) governs one- and two-family dwellings, so
# there is no `R###` section to map a CRC citation onto. Rather than invent one,
# the structural rules generalise to the code by name and drop the number — the
# same discipline the Austin table already applies to CFC 605.11.
#
# The electrical rules are the exception and DO keep their numbers: the 2025 NYC
# Electrical Code is NFPA 70-2020 with NYC amendments, so 110.26 / 230.85 /
# 220.83 are the same articles. Only the code's name changes.
#
# Same entry-agent sentences as the Austin table, answered for New York City.
# NYC is neither high-seismic like San José nor wind-governed like Austin, so
# the honest replacement names the code chapter that decides it rather than
# asserting a governing load case.
_NYC_AGENT_SENTENCES: tuple[tuple[str, str], ...] = (
    ("San José is in Seismic Design Category D2 — second-story additions need "
     "engineered lateral analysis, and the existing first-story walls and "
     "foundations must be checked for the added seismic mass. Missing lateral "
     "analysis is a classic multi-round correction.",
     "The lateral design basis is set by NYC Building Code Chapter 16 — "
     "second-story additions need engineered lateral analysis, and the existing "
     "first-story walls and foundations must be shown to carry the added load. "
     "Missing lateral analysis is a classic multi-round correction."),
    ("CRC R303.3 / CALGreen 4.506",
     "the NYC Mechanical Code ventilation provisions"),

    # See the note on the Austin table. These three were live NYC leaks: the
    # electrical one named Austin Energy on a Con Edison packet, and the egress
    # one cited the IRC in the one city that adopts no residential code. The
    # NYC replacement drops the R310 section number rather than inventing an
    # NYCBC equivalent — the same discipline the "CRC R" prefix rule applies,
    # which cannot fire here because it would produce "needs a the NYC Building
    # Code requirement at 310 emergency escape".
    ("a CRC R310 emergency escape and rescue opening",
     "an emergency escape and rescue opening meeting the NYC Building Code"),
    ("permit path, load calculation, PG&E coordination, CEC 230.85 disconnect",
     "permit path, load calculation, Con Edison service coordination, "
     "Licensed Master Electrician filing, emergency disconnect"),
    ("checks (ADU forms vs replacement parking, fire separation, egress, "
     "plumbing scope)",
     "checks (ADU eligibility, fire separation, egress, plumbing scope)"),

    # Added 2026-08-15, immediately after the is_san_jose() decomposition
    # turned this check ON for NYC — correctly, because City of Yes DOES
    # require ADU owner occupancy, where Austin and San Francisco do not.
    # But enabling a correct check with untranslated text produced a fresh
    # instance of the very bug being fixed: NYC applicants were told to
    # sign "Property Owner Declaration (Form 312)", a San José form that
    # does not exist in New York, because the bare city-name catch-all
    # rewrote "San José" and left the form number alone.
    #
    # NYC's mechanism is genuinely different, not just differently named:
    # owner occupancy is a ZONING ELIGIBILITY condition demonstrated on the
    # eligibility statement, not a recorded declaration. Say that.
    ("San José ADU permits require the property owner to certify "
     "occupancy via the signed Property Owner Declaration (Form 312). "
     "Ensure this language appears on the application form.",
     "New York City requires the owner to reside at the property as a "
     "City of Yes zoning eligibility condition rather than through a "
     "declaration form. Demonstrate it on the ADU zoning eligibility "
     "statement."),
)

NYC_SWAPS: tuple[tuple[str, str], ...] = _NYC_AGENT_SENTENCES + (
    # ── Reviewer voice ────────────────────────────────────────────────────────
    ("a San José residential permit reviewer",
     "a New York City DOB plan examiner reviewing a residential alteration"),
    ("a San José solar PV permit reviewer",
     "a New York City DOB plan examiner reviewing a solar PV filing"),
    ("San José reviewers expect", "DOB plan examination expects"),
    ("San José Standard Plan Review expects", "DOB plan examination expects"),
    ("San José Standard Plan Review", "DOB plan examination in DOB NOW: Build"),
    ("San José major-remodel plan check", "DOB plan examination in DOB NOW: Build"),
    ("SJePlans", "DOB NOW: Build"),
    ("SJPermits.org", "DOB NOW: Build"),
    ("SJPermits", "DOB NOW: Build"),

    # ── Energy: NYCECC, not Title 24 ──────────────────────────────────────────
    ("Insulation / Title 24 notes — R-values for new walls/ceiling/floor and "
     "window U-factors or a CF1R-ADD reference (§150.2)",
     "Insulation / NYCECC notes — R-values for new walls/ceiling/floor and "
     "window U-factor and SHGC, shown as the tabular energy analysis the 2025 "
     "NYC Energy Conservation Code requires on the plans (there is no Title 24 "
     "or CF1R in New York City)"),
    ("Insulation / Title 24 notes", "Insulation / 2025 NYCECC notes"),
    ("Title 24", "the 2025 NYC Energy Conservation Code"),
    ("CF1R-ALT", "the tabular energy analysis required on the plans"),
    ("CF1R-ADD", "the tabular energy analysis required on the plans"),
    ("CF1R", "the tabular energy analysis required on the plans"),
    # No CALGreen analogue exists in New York City, so it is dropped rather than
    # translated — same call the Austin table makes.
    ("CALGreen", "the applicable NYC Construction Codes sustainability provisions"),

    # ── Lateral load ──────────────────────────────────────────────────────────
    #
    # Austin can say "wind, not seismic" because it genuinely is wind-governed.
    # New York City is neither a high-seismic city nor a hurricane-coast city in
    # the way that sentence implies, so asserting either would be wrong. Stay
    # neutral and point at the code chapter that decides it.
    ("San José is Seismic Design Category D2",
     "the governing lateral load is set by NYC Building Code Chapter 16 rather "
     "than by California's seismic design categories"),
    ("Seismic Design Category D2",
     "the lateral design basis set by NYC Building Code Chapter 16"),
    ("SDC D2", "the NYC Building Code Chapter 16 lateral design basis"),

    # ── Fire code ─────────────────────────────────────────────────────────────
    ("CRC R324 / CFC 605.11",
     "the 2022 NYC Fire Code rooftop access and fire-path provisions"),
    ("CFC 605.11", "the 2022 NYC Fire Code rooftop access provisions"),
    ("CFC 1207",
     "2022 NYC Fire Code §608 and FDNY rule 3 RCNY §608-01 (energy storage)"),
    ("CFC ", "the 2022 NYC Fire Code, "),

    # ── California amendment qualifiers ───────────────────────────────────────
    ("(CRC R312.1 California amendment)", "(the NYC Building Code guard provisions)"),
    (" California amendment", ""),

    # ── Structural prefixes: NYC has no IRC, so the number is dropped ─────────
    #
    # "CRC R507.9.2" must NOT become "IRC R507.9.2" here. NYC enforces the NYC
    # Building Code for R-3 as well, with its own numbering, so the honest
    # rewrite names the code and drops the section.
    ("CRC R", "the NYC Building Code requirement at "),
    ("CRC 4", "the NYC Building Code requirement at "),
    ("CBC ", "NYC Building Code "),
    # Electrical article numbers DO carry over — NFPA 70-2020 base.
    ("CEC ", "NYC Electrical Code "),

    # ── Catch-all, MUST stay last ────────────────────────────────────────────
    # See the note on the Austin table: the entry agents write prose containing
    # a bare city name, which none of the specific rules above match.
    ("San José", "New York City"),
    ("San Jose", "New York City"),
)


# ── San Francisco ─────────────────────────────────────────────────────────────
#
# The first near-identity table, and the reason `swaps_for` must never fall back
# to `_GENERIC_SWAPS` for a registered city.
#
# San Francisco enforces the California codes — CRC, CEC, CPC, CMC, CFC, Title 24
# Part 6 and CALGreen all apply, as amended by the corresponding 2025 San
# Francisco codes. So every *code* rule in the Austin and NYC tables is wrong
# here. "Title 24" must stay "Title 24" and "CRC R507.9.2" must stay
# "CRC R507.9.2", because that is genuinely the citation an SF plan checker
# enforces. `_GENERIC_SWAPS` would rewrite "Title 24" to "the adopted energy
# code" — not false, but strictly less useful than the truth, and this is the
# whole reason the generic net must not be inherited silently.
#
# What DOES change is process vocabulary. San Francisco has no SJePlans, no
# Standard Plan Review tier and no Single-Family House Permit. It has Form 3/8
# over the counter, in-house electronic plan review, and a Planning Code §311
# neighbourhood-notification clock San José has no analogue for.
SF_SWAPS: tuple[tuple[str, str], ...] = (
    # ── Reviewer voice ────────────────────────────────────────────────────────
    ("a San José residential permit reviewer",
     "a San Francisco DBI plan checker"),
    ("a San José solar PV permit reviewer",
     "a San Francisco DBI plan checker reviewing a solar PV permit"),
    ("San José reviewers expect", "San Francisco DBI plan review expects"),
    ("San José Standard Plan Review expects",
     "San Francisco DBI plan review expects"),
    ("San José Standard Plan Review", "San Francisco DBI in-house plan review"),
    ("San José major-remodel plan check", "San Francisco DBI plan review"),

    # ── Portal and forms ──────────────────────────────────────────────────────
    #
    # Not "PermitSF". As of 2026-08 that portal carries none of the permit types
    # we review; the plan-review path is still Form 3/8 or Form 1/2 into DBI's
    # electronic plan review. See the JurisdictionSpec comment.
    ("SJePlans", "DBI electronic plan review"),
    ("SJPermits.org", "the DBI Permit Center"),
    ("SJPermits", "the DBI Permit Center"),

    # ── Catch-all, MUST stay last ────────────────────────────────────────────
    # Deliberately the only unqualified rule in this table. Everything above is
    # process vocabulary; every code citation is left exactly as written,
    # because San Francisco enforces it.
    ("San José", "San Francisco"),
    ("San Jose", "San Francisco"),
)


# Applied when a jurisdiction is registered but has no table of its own. Names no
# code and no section, on purpose. See the module docstring.
_GENERIC_SWAPS: tuple[tuple[str, str], ...] = (
    ("a San José residential permit reviewer",
     "a residential permit reviewer for this jurisdiction"),
    ("a San José solar PV permit reviewer",
     "a solar PV permit reviewer for this jurisdiction"),
    ("San José reviewers expect", "plan review in this jurisdiction expects"),
    ("San José Standard Plan Review expects",
     "plan review in this jurisdiction expects"),
    ("San José Standard Plan Review", "plan review in this jurisdiction"),
    ("San José major-remodel plan check", "plan review in this jurisdiction"),
    ("SJePlans", "the local permit portal"),
    ("Insulation / Title 24 notes", "Insulation / energy-code notes"),
    ("Title 24", "the adopted energy code"),
    ("CF1R-ALT", "the adopted energy compliance documentation"),
    ("CF1R-ADD", "the adopted energy compliance documentation"),
    ("CF1R", "the adopted energy compliance documentation"),
    ("CALGreen", "the adopted green building requirements"),
    ("San José is Seismic Design Category D2",
     "the governing lateral load is set by the locally adopted building code"),
    ("Seismic Design Category D2", "the locally adopted lateral design basis"),
    ("SDC D2", "the locally adopted lateral design basis"),
    ("CRC R324 / CFC 605.11", "the adopted building and fire code provisions"),
    ("CFC 605.11", "the adopted fire code provisions"),
    ("CFC 1207", "the adopted fire code energy-storage provisions"),
    ("CFC ", "the adopted fire code, "),
    ("(CRC R312.1 California amendment)", "(the adopted guard provisions)"),
    (" California amendment", ""),
    ("CRC R", "the adopted building code requirement at "),
    ("CRC 4", "the adopted building code requirement at "),
    ("CBC ", "the adopted building code "),
    ("CEC ", "the adopted electrical code "),
    # Catch-all, MUST stay last.
    ("San José", "this jurisdiction"),
    ("San Jose", "this jurisdiction"),
)


_SWAPS_BY_JURISDICTION: dict[str, tuple[tuple[str, str], ...]] = {
    AUSTIN: AUSTIN_SWAPS,
    NYC: NYC_SWAPS,
    SAN_FRANCISCO: SF_SWAPS,
}

# Tokens that must never survive into a prompt for a jurisdiction OUTSIDE the
# California code family. Asserted by tests/test_jurisdiction_routing.py so a
# newly added prompt cannot quietly reintroduce California vocabulary.
#
# Read that qualifier carefully. This list used to be described as "non-San
# José", which stopped being the same thing when San Francisco was
# registered: SF enforces the CRC, Title 24 and CALGreen, so every token here
# is CORRECT in an SF prompt and asserting their absence would be asserting
# the bug. Callers must scope this to Austin and NYC, not to "not San José".
# `SJePlans` and `Santa Clara` are the exceptions — those are San José's own
# process and county, wrong in San Francisco too, and the SF swap table
# rewrites them.
CALIFORNIA_TOKENS: tuple[str, ...] = (
    "San José", "San Jose", "CRC R", "CRC 4", "CEC ", "CBC ",
    "Title 24", "CF1R", "CALGreen", "CFC ", "SDC D2",
    "Seismic Design Category", "SJePlans", "Santa Clara",
)


def swaps_for(jurisdiction: Optional[str]) -> tuple[tuple[str, str], ...]:
    """
    The rewrite table for a jurisdiction. Empty for San José (identity case).

    Exposed so tests can assert every registered jurisdiction has a real table
    rather than silently riding on `_GENERIC_SWAPS`.
    """
    slug = normalize_jurisdiction(jurisdiction)
    if slug is None or slug == SAN_JOSE:
        return ()
    return _SWAPS_BY_JURISDICTION.get(slug, _GENERIC_SWAPS)


def has_explicit_table(jurisdiction: Optional[str]) -> bool:
    """True iff this jurisdiction declares its own table (not the generic net)."""
    slug = normalize_jurisdiction(jurisdiction)
    return slug in _SWAPS_BY_JURISDICTION


def for_jurisdiction(prompt: str, jurisdiction: Optional[str]) -> str:
    """
    Return `prompt` in the target jurisdiction's code vocabulary.

    San José is the identity case — these prompts are written in its language,
    so it is returned untouched and existing behaviour is bit-for-bit unchanged.
    Every other jurisdiction gets its own table; see the module docstring for
    why there is no longer a shared non-San-José rewrite.
    """
    text = prompt
    for old, new in swaps_for(jurisdiction):
        text = text.replace(old, new)
    return text


def translate_findings(findings: list, jurisdiction: Optional[str]) -> list:
    """
    Rewrite the `title` and `description` of every finding into the target
    jurisdiction's code vocabulary. San José is the identity case.

    **Why this exists at the return boundary rather than at each Finding().**
    The deep-tier vision agents were fixed for this in 2026-07-29 by routing
    their system prompts through `for_jurisdiction`. The *light*-tier entry
    agents were not, and they emit code citations directly into finding text:
    `decks_agent` had twelve `Finding(...)` sites citing CRC R403.1.4, R507.9.2,
    R507.9 and R312.1 with **no jurisdiction guard at all**, and `addition_agent`
    used a binary `'CRC' if is_sj else 'IRC'` ternary that is right for Austin and
    wrong for New York City, which adopts no residential code.

    That means an Austin deck review has been quoting the California Residential
    Code to Austin applicants since the Austin expansion shipped. It went
    unnoticed because `regression_matrix.SJ_MARKERS` — the leakage check built to
    catch exactly this — did not list "crc".

    Translating once, where the findings leave the agent, is the same call this
    module already makes for prompts: twelve guarded call sites is twelve places
    to forget. Only text changes; severity, status, confidence and *which*
    findings fire are untouched, so scores cannot move.
    """
    swaps = swaps_for(jurisdiction)
    if not swaps:
        return findings
    for finding in findings:
        for key in ("title", "description"):
            value = finding.get(key)
            if isinstance(value, str) and value:
                finding[key] = for_jurisdiction(value, jurisdiction)
    return findings


def residual_california_tokens(text: str) -> list[str]:
    """California vocabulary still present — used by tests and audits."""
    return [t for t in CALIFORNIA_TOKENS if t in text]


# ── Inbound direction: what code family was the PACKET drawn for? ────────────
#
# Everything above this line runs outbound — it rewrites *our* findings so we
# never cite Title 24 at an Austin builder. Nothing was reading the other
# direction, and a generated-packet run on 2026-08-17 found the hole: a
# competent California plan set filed in Austin — CF1R energy certificate,
# seismic shear-wall and holdown schedules, 2022 CRC on the cover — scored a
# clean report with zero jurisdiction findings.
#
# The Austin addition checklist has known this the whole time. Its header reads:
#
#     NOT applicable in Austin (deliberately absent — these are San José items):
#     Title 24 / CF1R energy forms, CALGreen checklist, HERS verification,
#     seismic lateral + holdown schedules, SJePlans routing, Form 312/313.
#
# That is a comment. Comments do not fail. The same shape as the $25 price line
# and the unminted promo codes: a promise that lives in prose has nothing that
# can contradict it, so this turns the comment into a check.
#
# **Strong vs. corroborating.** A strong tell is vocabulary that exists in
# exactly one code family and cannot be innocently present — nobody writes
# "CF1R" on a Texas plan set by accident. A corroborating tell is suggestive but
# has honest non-foreign uses, so it must never fire alone: Austin really does
# have a Seismic Design Category (it is A), and a wind-braced wall really can
# use a hold-down. Requiring two corroborating tells, or one strong one, is what
# keeps this from becoming the over-eager grader the CONTROLS exist to catch.

_STRONG_CALIFORNIA_TELLS: tuple[tuple[str, str], ...] = (
    ("cf1r", "a CF1R Certificate of Compliance"),
    ("title 24", "Title 24 energy compliance"),
    ("calgreen", "a CALGreen checklist"),
    ("california residential code", "the California Residential Code"),
    ("california energy code", "the California Energy Code"),
    ("california building code", "the California Building Code"),
    ("california electrical code", "the California Electrical Code"),
    ("california energy commission", "California Energy Commission registration"),
    ("sjeplans", "SJePlans routing"),
    ("form 312", "San José Form 312"),
    ("form 313", "San José Form 313"),
)

_CORROBORATING_CALIFORNIA_TELLS: tuple[tuple[str, str], ...] = (
    # Austin is Seismic Design Category A. A packet declaring D or D2 was
    # designed for a different hazard — but "seismic design category" alone is
    # a legitimate line item on any plan set, so this needs a partner.
    ("seismic design category d", "a Seismic Design Category D declaration"),
    ("holdown schedule", "a seismic holdown schedule"),
    ("hold-down schedule", "a seismic holdown schedule"),
    ("shear wall schedule", "a shear wall schedule"),
    ("seismic base shear", "a seismic base shear calculation"),
)

_STRONG_NYC_TELLS: tuple[tuple[str, str], ...] = (
    ("dob now", "DOB NOW filing references"),
    ("appendix m", "NYC Building Code Appendix M"),
    ("nyc building code", "the NYC Building Code"),
    ("tr-1", "a TR-1 technical report"),
    ("pw1", "a PW1 application"),
)


def foreign_code_tells(
    corpus: str, jurisdiction: Optional[str]
) -> list[str]:
    """
    Vocabulary in a packet that belongs to a different jurisdiction's code family.

    Returns human-readable descriptions of what was found, empty when the packet
    reads as native. Case-insensitive; pass the raw corpus.

    Scoped by code family rather than by city, because the question is "was this
    drawn for a different code stack", not "is this Austin". San Francisco and
    San José both apply California code, so a CF1R is native there and must
    never be flagged — naming the predicate after the question is what stops
    this from being re-broadened into "not Austin" by the next reader.

    Deliberately one-directional. There is no reliable inverse tell: the CRC
    *is* the IRC with amendments, so a California packet legitimately cites IRC
    sections, and "this Austin packet appeared in San Francisco" cannot be
    detected from model-code vocabulary. Claiming otherwise would manufacture
    false alarms in the one direction where they are most expensive.
    """
    slug = normalize_jurisdiction(jurisdiction)
    if slug is None:
        return []

    haystack = corpus.lower()
    tells: list[str] = []

    # California vocabulary is foreign wherever California code does not apply.
    if not applies_california_code(slug):
        strong = [d for t, d in _STRONG_CALIFORNIA_TELLS if t in haystack]
        corroborating = [
            d for t, d in _CORROBORATING_CALIFORNIA_TELLS if t in haystack
        ]
        if strong or len(corroborating) >= 2:
            tells.extend(strong)
            tells.extend(corroborating)

    # NYC vocabulary is foreign everywhere except NYC.
    if slug != NYC:
        tells.extend(d for t, d in _STRONG_NYC_TELLS if t in haystack)

    # De-duplicate, preserving order — several tokens map to one description.
    seen: list[str] = []
    for tell in tells:
        if tell not in seen:
            seen.append(tell)
    return seen
