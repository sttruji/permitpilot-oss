"""
Field Validator Agent — Phase 1

LangGraph node that extracts key fields from every page of the permit
packet and cross-checks them for consistency across documents.

Three passes:
  Pass 1 — Regex extraction: address, APN, sqft, dates, signatures.
            Runs per-page, zero API cost, instant.
  Pass 2 — LLM extraction: owner name, applicant, contractor, ADU type.
            One Claude Sonnet call targeting form/title pages only.
  Pass 3 — Cross-check: group by field type, normalise, compare.
            Produces a Finding per inconsistency and per missing required field.

Extracted fields are written to state.extracted_fields for use by the
Report Generation Agent.

See docs/agents/field_validator.md for full design notes.
"""

from __future__ import annotations

import json
from typing import Any, Optional

from .jurisdictions import extracts_parcel_id
from .state import Finding, PermitReviewState
from .tools.extraction_tools import (
    _normalise_value,
    cross_check_field,
    extract_addresses,
    extract_apn,
    extract_dates,
    extract_nlp_fields,
    extract_signature_presence,
    extract_sqft,
)

# Pages with these sheet types carry form/applicant fields — prioritised for LLM
_LLM_PRIORITY_SHEET_TYPES = {
    "form", "cover_page", "title_sheet", "checklist",
}

# Max pages sent to LLM for NLP extraction
_LLM_MAX_PAGES = 12
_LLM_MAX_CHARS = 600


# ── Permit-type profiles ──────────────────────────────────────────────────────
#
# What a packet *must* contain and how aggressively to flag cross-page
# inconsistencies varies sharply by permit type. ADU packets require a
# matched address + APN + sqft + signed Form 312, where any inconsistency
# is a real blocker. Solar packets are different: address still matters,
# but they typically don't carry an APN, the "square footage" idea
# doesn't apply, and the vendor datasheet pages (LG / SolarEdge / Unirac)
# routinely list manufacturer business addresses that the address
# cross-check used to score as "property address inconsistency".
#
# Adding a new permit type is one entry in _PROFILES — the rest of the
# agent stays type-agnostic.

_PROFILES: dict[str, dict] = {
    "adu": {
        "required_fields": {
            "address":    {"severity": "high",     "label": "Property address"},
            "apn":        {"severity": "high",     "label": "Assessors Parcel Number (APN)"},
            "sqft":       {"severity": "high",     "label": "ADU square footage"},
            "owner_name": {"severity": "high",     "label": "Property owner name"},
            "signature":  {"severity": "critical", "label": "Owner/applicant signature"},
        },
        "inconsistency_severity": {
            "address":    "critical",
            "apn":        "critical",
            "sqft":       "high",
            "owner_name": "high",
            "applicant":  "medium",
            "contractor": "medium",
            "adu_type":   "high",
        },
        "address_trusted_sheet_types": {
            "form", "cover_page", "title_sheet", "site_plan",
        },
        "run_signature_present_finding": True,
        # Fields surfaced in the report's Packet Details field summary.
        # Extraction itself stays type-agnostic; this filters what the
        # user sees so e.g. adu_description never shows on a solar report.
        "summary_fields": {
            "address", "apn", "sqft", "date", "signature",
            "owner_name", "applicant", "contractor",
            "adu_type", "adu_description",
        },
    },
    "solar_storage": {
        # Solar permits don't require APN, the "sqft" notion doesn't apply,
        # and the Form-312-equivalent for residential PV is a much weaker
        # owner-acknowledgement signal — handled by missing_document, not
        # surfaced as a critical field_validator blocker here.
        "required_fields": {
            "address":    {"severity": "medium", "label": "Property address"},
            "owner_name": {"severity": "medium", "label": "Property owner name"},
        },
        "inconsistency_severity": {
            # Address mismatch still surfaces, but not as a critical blocker —
            # datasheets routinely list manufacturer business addresses.
            "address":    "high",
            "owner_name": "medium",
            "applicant":  "low",
            "contractor": "low",
        },
        # Tighter scope — drop `form` from the trusted set because the
        # ingestion classifier puts most spec / datasheet pages into the
        # `form` bucket on solar packets, polluting the address pool with
        # manufacturer addresses.
        "address_trusted_sheet_types": {
            "cover_page", "title_sheet", "site_plan",
        },
        "run_signature_present_finding": False,
        # No apn/sqft/signature/adu_* — none of these carry meaning for a
        # PV packet and they previously leaked into the Packet Details tab.
        "summary_fields": {
            "address", "date", "owner_name", "applicant", "contractor",
        },
    },
    "decks": {
        # Decks must tie to a property (the deck packet's site plan + setbacks
        # are the whole zoning argument), and the application needs an owner
        # / contractor signature, but there's no APN, no sqft declaration
        # like ADUs (deck area is on the site plan, not in fields), and no
        # plumbing/gas to introduce extraneous addresses.
        "required_fields": {
            "address":    {"severity": "high",   "label": "Property address"},
            "owner_name": {"severity": "medium", "label": "Property owner name"},
            "signature":  {"severity": "high",   "label": "Owner/contractor signature"},
        },
        "inconsistency_severity": {
            "address":    "high",
            "owner_name": "medium",
            "applicant":  "low",
            "contractor": "low",
        },
        # Address must come from packet-authored sheets. Drop hardware
        # spec/cut sheets — Simpson and DeckMaster list manufacturer
        # business addresses that would otherwise pollute the pool.
        "address_trusted_sheet_types": {
            "form", "cover_page", "title_sheet", "site_plan",
        },
        "run_signature_present_finding": True,
        # No apn / sqft / adu_* — none of these apply to deck packets.
        "summary_fields": {
            "address", "date", "signature",
            "owner_name", "applicant", "contractor",
        },
    },
    "kitchen_remodel": {
        # Interior remodels don't carry an APN or a new-sqft declaration, but
        # the application must tie to one property and be signed by the owner
        # or contractor of record (that signature is what routes minor vs
        # major review).
        "required_fields": {
            "address":    {"severity": "high",   "label": "Property address"},
            "owner_name": {"severity": "medium", "label": "Property owner name"},
            "signature":  {"severity": "high",   "label": "Owner/contractor signature"},
        },
        "inconsistency_severity": {
            "address":    "high",
            "owner_name": "medium",
            "applicant":  "low",
            "contractor": "low",
        },
        # Appliance spec sheets (range hoods, dishwashers) list manufacturer
        # addresses; keep the pool to packet-authored sheets.
        "address_trusted_sheet_types": {
            "form", "cover_page", "title_sheet", "floor_plan", "site_plan",
        },
        "run_signature_present_finding": True,
        # Signature stays (it routes minor vs major review); no apn/sqft/adu_*.
        "summary_fields": {
            "address", "date", "signature",
            "owner_name", "applicant", "contractor",
        },
    },
}

_PROFILES["garage_conversion"] = {
    # First-class profile (2026-07-01; previously aliased the ADU profile).
    # A conversion must tie to one property and state the converted area
    # (first sheet lists existing house / garage / total sq ft), but there
    # is no APN requirement and no Form-312 signature blocker unless the
    # conversion is an ADU — that fork is handled by the checklist
    # conditionals, not by field severities here.
    "required_fields": {
        "address":    {"severity": "high",   "label": "Property address"},
        "sqft":       {"severity": "medium", "label": "Converted area (sq ft)"},
        "owner_name": {"severity": "medium", "label": "Property owner name"},
        "signature":  {"severity": "high",   "label": "Owner/contractor signature"},
    },
    "inconsistency_severity": {
        "address":    "high",
        "sqft":       "medium",
        "owner_name": "medium",
        "applicant":  "low",
        "contractor": "low",
    },
    "address_trusted_sheet_types": {
        "form", "cover_page", "title_sheet", "site_plan", "floor_plan",
    },
    "run_signature_present_finding": True,
    # No apn / adu_* — APN isn't required for a conversion permit, and the
    # adu_type/adu_description fields belong to the ADU workflow's report.
    "summary_fields": {
        "address", "sqft", "date", "signature",
        "owner_name", "applicant", "contractor",
    },
}

_PROFILES["electrical_panel_upgrade"] = {
    # Panel upgrades are mostly instant-online permits — the packet is an
    # equipment spec + maybe a one-line and site plan, not a signed paper
    # application. Address ties the permit to the parcel (and to the PG&E
    # application); no APN, no sqft, and no wet-signature blocker.
    "required_fields": {
        "address":    {"severity": "high",   "label": "Property address"},
        "owner_name": {"severity": "medium", "label": "Property owner name"},
    },
    "inconsistency_severity": {
        "address":    "high",
        "owner_name": "medium",
        "applicant":  "low",
        "contractor": "low",
    },
    # Panel cut sheets list manufacturer addresses (Square D, Eaton, Siemens)
    # — keep the address pool to packet-authored sheets.
    "address_trusted_sheet_types": {
        "form", "cover_page", "title_sheet", "site_plan",
    },
    "run_signature_present_finding": False,
    # No apn / sqft / signature / adu_* — none carry meaning for a service
    # change packet and they'd leak into the Packet Details tab.
    "summary_fields": {
        "address", "date", "owner_name", "applicant", "contractor",
    },
}

_PROFILES["addition"] = {
    # Additions go through full plan review (or OTC under 500 sq ft) — the
    # packet ties to one property and must state the addition's square
    # footage (drives the OTC/plan-review fork AND the 3,600 sq ft sprinkler
    # threshold). No APN requirement; signature matters at intake.
    "required_fields": {
        "address":    {"severity": "high",   "label": "Property address"},
        "sqft":       {"severity": "medium", "label": "Addition area (sq ft)"},
        "owner_name": {"severity": "medium", "label": "Property owner name"},
        "signature":  {"severity": "high",   "label": "Owner/contractor signature"},
    },
    "inconsistency_severity": {
        "address":    "high",
        "sqft":       "medium",
        "owner_name": "medium",
        "applicant":  "low",
        "contractor": "low",
    },
    "address_trusted_sheet_types": {
        "form", "cover_page", "title_sheet", "site_plan", "floor_plan",
    },
    "run_signature_present_finding": True,
    # No apn / adu_* — they'd leak into the Packet Details tab.
    "summary_fields": {
        "address", "sqft", "date", "signature",
        "owner_name", "applicant", "contractor",
    },
}

# JADU shares the ADU field-validator profile.
_PROFILES["jadu"] = _PROFILES["adu"]
# Bathroom remodels share the kitchen profile — same form, same field rules.
_PROFILES["bathroom_remodel"] = _PROFILES["kitchen_remodel"]

_DEFAULT_PROFILE = _PROFILES["adu"]


# Fields whose very *name* is jurisdiction-specific. An Assessor's Parcel
# Number is a California county identifier: New York City identifies a property
# by Borough–Block–Lot and Austin by a Travis County (TCAD) property ID, and
# neither issues anything called an APN.
#
# `_PROFILES` is keyed on permit type alone, so before this the ADU profile
# demanded an APN everywhere — Austin ADU reports have carried "Assessors Parcel
# Number (APN) not found" since the Austin expansion, and the first synthetic NYC
# ADU packet surfaced the same finding on a Queens property. That is a confident
# request for a document the applicant's jurisdiction does not issue.
#
# Dropped rather than translated: we have no extractor for a BBL or a TCAD ID, so
# asking for one by name would move the wrong request rather than remove it.
_SAN_JOSE_ONLY_FIELDS = frozenset({"apn"})


def _profile_for(permit_type: str | None, jurisdiction: str | None = None) -> dict:
    """
    The field profile for a permit type, with California-only fields removed
    outside San José.

    A legacy NULL jurisdiction counts as San José — those reviews predate the
    field and their original behaviour is the safe default.
    """
    profile = _PROFILES.get(permit_type or "", _DEFAULT_PROFILE)
    if extracts_parcel_id(jurisdiction):
        return profile

    trimmed = dict(profile)
    trimmed["required_fields"] = {
        k: v for k, v in profile["required_fields"].items()
        if k not in _SAN_JOSE_ONLY_FIELDS
    }
    trimmed["inconsistency_severity"] = {
        k: v for k, v in profile["inconsistency_severity"].items()
        if k not in _SAN_JOSE_ONLY_FIELDS
    }
    trimmed["summary_fields"] = set(profile.get("summary_fields", set())) - _SAN_JOSE_ONLY_FIELDS
    return trimmed


# ── node entry point ──────────────────────────────────────────────────────────

def _to_int(value: Any) -> Optional[int]:
    """A field occurrence's value as an int, or None if it is not a number."""
    try:
        return int(float(str(value).replace(",", "")))
    except (TypeError, ValueError):
        return None


#: Which builder fact answers each required field, when there is a builder.
#:
#: The applicant's testimony does NOT put the value on the drawing — that is
#: the difference between this and `missing_document`, where a person saying
#: "this file is the structural set" settles whether the file is in the
#: packet. A person saying "the address is 41-27 Sample Crescent" does not put
#: it in the title block, and the city will bounce the sheet either way. So the
#: finding stays, and its severity stays.
#:
#: What changes is that the report stops pretending we do not know. "Property
#: address could not be extracted from any page — verify the field is present
#: and legible" was shown to an applicant who had typed the address into the
#: intake minutes earlier, on the same screen, and it reads as the product not
#: listening. Naming the value turns a vague instruction into a specific one.
#:
#: Several fact keys per field because the LABEL the checklist puts on the area
#: differs by permit type while the fact does not: NYC calls it "Converted area
#: (sq ft)" on a garage conversion and the builder records it as
#: `added_gfa_sqft`, the same key an addition uses. Deliberately not inventing
#: a `converted_area_sqft` key to match the label — a key with no writer reads
#: as an unanswered question forever, which is how three condition flags in
#: this codebase sat consulted-but-unsettable. First key stated wins.
_STATED_FIELD_FACTS: dict[str, tuple[str, ...]] = {
    "address": ("address",),
    "sqft": ("added_gfa_sqft", "total_gfa_sqft"),
}


def _stated_field_value(field_name: str, stated: dict) -> Optional[str]:
    """What the applicant told the builder this field is, rendered for prose."""
    for key in _STATED_FIELD_FACTS.get(field_name, ()):
        value = stated.get(key)
        if value in (None, ""):
            continue
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return f"{value:,.0f} sq ft"
        return str(value)
    return None


#: Intake areas worth comparing against the numbers printed on the drawings.
_STATED_AREAS = ("added_gfa_sqft", "existing_gfa_sqft", "lot_area_sqft",
                 "total_gfa_sqft", "building_footprint_sqft")

#: How far a drawing's figure may sit from a stated one and still be the same
#: number. Rounding between a tax record and a title block is normal; 5% is
#: not, and 1,520 against a stated 1,438 is 5.7%.
_AREA_TOLERANCE = 0.05

#: How close a drawn figure must be to a stated one to be a claim ABOUT it.
#:
#: Outside this, the two numbers are different quantities and the drawing
#: simply does not print the one you stated — which is ordinary. Inside it and
#: outside `_AREA_TOLERANCE`, they are the same quantity with two answers,
#: which is the thing worth saying.
_SAME_QUANTITY_BAND = 0.40


def _reconcile_with_intake(
    known: dict, all_fields: dict, log: list[str]
) -> list[Finding]:
    """
    Say so when the drawings describe a different project from the intake.

    Everything else the builder feeds the scanner is used to SUPPRESS: a stated
    "no landmark" stops a landmark finding, a confirmed association stops a
    missing-document finding. Nothing used the intake to CONTRADICT, and a
    tester proved what that costs — an Austin packet whose intake said 2814
    Sample Ridge Drive, 1,438 sq ft existing, 308 sq ft addition, no bedroom,
    scanned against a drawing set for 1712 Mockingbird Bend, 1,520 existing,
    384 addition, with a new primary bedroom. Neither the light nor the deep
    scan mentioned any of it, and Packet Details called the address and the
    square footage "consistent".

    Consistent is the wrong word for it. Every value on those sheets agreed
    with every other value on those sheets — they were simply somebody else's
    sheets, and the one party who could have noticed was the intake nobody
    asked.

    Deliberately narrow. Only ADDRESS and AREA, because those are the two the
    scanner extracts as structured values and can compare without judgement.
    An address that does not match is close to certain to be the wrong drawing
    set; an area that matches nothing stated is at minimum a number somebody
    has to reconcile before filing.
    """
    findings: list[Finding] = []

    # ── address ───────────────────────────────────────────────────────────────
    stated_address = known.get("address")
    found_addresses = [
        str(o.get("value", "")) for o in (all_fields.get("address") or [])
    ]
    if stated_address and found_addresses:
        want = _normalise_value("address", str(stated_address))
        seen = {_normalise_value("address", a) for a in found_addresses}
        # Containment either way: a title block may carry the full deed line
        # while the intake holds the street address, or the reverse.
        if not any(want in s or s in want for s in seen):
            shown = ", ".join(sorted(set(found_addresses))[:3])
            findings.append(Finding(
                agent="field_validator",
                checklist_id=None,
                title="Drawings are for a different address than the project",
                description=(
                    f"You told the builder this project is at {stated_address}, "
                    f"and the uploaded drawings carry {shown}. One of the two "
                    f"is wrong. If these are the drawings for a different "
                    f"property, nothing else in this report applies to your "
                    f"project."
                ),
                severity="critical",
                status="inconsistent",
                evidence=f"intake: {stated_address} / drawings: {shown}",
                confidence=0.9,
            ))
            log.append(
                f"[field_validator] intake address {stated_address!r} matches "
                f"none of {sorted(set(found_addresses))}"
            )

    # ── area ──────────────────────────────────────────────────────────────────
    stated_areas = {
        key: float(known[key]) for key in _STATED_AREAS
        if isinstance(known.get(key), (int, float))
        and not isinstance(known.get(key), bool)
    }
    found_areas = [
        v for v in (_to_int(o.get("value")) for o in (all_fields.get("sqft") or []))
        if v
    ]
    if stated_areas and found_areas:
        # Compared per STATED quantity, not as two pools.
        #
        # Pooling them lets one coincidence silence a real disagreement: on the
        # reported packet the lot happened to match (7,200 drawn against 7,100
        # stated) while the existing area and the addition both did not, and a
        # rule that needed every drawn figure to be unmatched said nothing at
        # all.
        #
        # Absence is not disagreement either. A drawing that simply never
        # prints the lot area is normal and is not a finding — so a stated
        # figure only counts as contradicted when the sheets carry a number of
        # the SAME ORDER that is nonetheless outside tolerance. 1,520 against a
        # stated 1,438 is that; silence is not.
        # A drawn figure that matches SOME stated quantity is accounted for,
        # and cannot be evidence against a different one.
        #
        # Without this the derived total contradicts the existing area it was
        # derived from: a tester stated 1,438 existing and a 308 addition, the
        # drawings printed 1,746 — exactly 1,438 + 308 — and the report said
        # "existing gfa: you said 1,438, drawings say 1,746". 1,746 is 21% from
        # 1,438, inside the same-quantity band, so it looked like a
        # disagreement. It is the total, and we computed it ourselves.
        explained = {
            v for v in found_areas
            if any(
                abs(v - stated) <= max(1.0, stated * _AREA_TOLERANCE)
                for stated in stated_areas.values()
            )
        }

        conflicts: list[str] = []
        for key, stated in sorted(stated_areas.items()):
            near = [
                v for v in found_areas
                if v not in explained
                and abs(v - stated) <= stated * _SAME_QUANTITY_BAND
            ]
            if not near:
                continue
            label = key.replace("_sqft", "").replace("_", " ")
            drawn = ", ".join(f"{v:,}" for v in sorted(set(near))[:3])
            conflicts.append(f"{label}: you said {stated:,.0f}, drawings say {drawn}")

        if conflicts:
            joined = "; ".join(conflicts)
            findings.append(Finding(
                agent="field_validator",
                checklist_id=None,
                title="Drawing areas do not match the areas you stated",
                description=(
                    f"{joined}. Zoning reads the drawings, so whichever figure "
                    f"is right, these have to agree before you file — and if "
                    f"the drawings are for a different project, the rest of "
                    f"this report is measuring the wrong one."
                ),
                severity="high",
                status="inconsistent",
                evidence=joined,
                confidence=0.8,
            ))
            log.append(f"[field_validator] intake/drawing area conflict — {joined}")

    return findings


def _missing_field_description(
    field_name: str, label: str, stated: Optional[str] = None
) -> str:
    """
    Why a required field is missing, in terms the applicant can act on.

    The generic wording — "could not be extracted from any page in the packet.
    Verify the field is present and legible" — implies the scan may simply have
    failed to read it. For a signature that is usually not what happened: the
    builder's own drafted application is unsigned by design, so a tester saw the
    product detect the application it had generated and then report no
    signature, which reads as the product contradicting itself.

    It is not contradicting itself. An unsigned application is a real gap, and
    saying so plainly is more useful than inviting somebody to go looking for a
    field that is genuinely not there.
    """
    if field_name == "signature":
        return (
            f"No {label.lower()} was found on any page. A drafted or otherwise "
            "unsigned application is not wrong — it is unfinished. Whoever is "
            "named as the applicant has to sign it before it is filed."
        )
    if stated:
        return (
            f"{label} does not appear on any page of the packet. You told the "
            f"builder it is {stated}, so this is not a question of finding out "
            f"— it is a question of getting it onto the sheets. Add it to the "
            f"title block and the application, or check it is legible if you "
            f"believe it is already there."
        )
    return (
        f"{label} could not be extracted from any page in the packet. "
        "Verify the field is present and legible."
    )


def run(state: PermitReviewState) -> dict[str, Any]:
    log: list[str] = []
    errors: list[str] = []
    findings: list[Finding] = []

    log.append("[field_validator] starting")

    all_pages = state.get("all_pages", [])
    if not all_pages:
        log.append("[field_validator] no pages — skipping")
        return {"findings": [], "extracted_fields": {}, "agent_log": log}

    # Field extraction reads the APPLICANT's pages, not ours.
    #
    # The builder's accepted sheets are a restatement of the intake, so pulling
    # measurements off them and then comparing those against that same intake
    # is circular — it can agree with itself, or it can manufacture a
    # contradiction out of a rendering quirk, and it did the second. The
    # zoning tabulation prints "Item / Proposed / Allowed / Status" as a column
    # header above its rows; a nearest-marker reader takes "Allowed" to be
    # labelling the first figure after it, so the sheet's own proposed 2,300
    # was classified as an allowance and its 2,800 allowance as a project area.
    # A correct Austin packet was told its addition area was
    # "620 vs 2300 vs 2800", and the readiness score moved on the strength of
    # our own typesetting.
    #
    # They stay in `all_pages` for everyone else — `missing_document` must
    # still see the application sheet it is looking for.
    generated = set(state.get("builder_generated_files") or [])
    if generated:
        before = len(all_pages)
        all_pages = [p for p in all_pages if p.get("filename") not in generated]
        log.append(
            f"[field_validator] ignoring {before - len(all_pages)} page(s) the "
            f"builder generated — our own sheets are not evidence about the "
            f"applicant's drawings"
        )
        if not all_pages:
            log.append("[field_validator] only generated pages — skipping")
            return {"findings": [], "extracted_fields": {}, "agent_log": log}

    permit_type = state.get("classified_permit_type") or state.get("permit_type")
    jurisdiction = state.get("jurisdiction")
    profile = _profile_for(permit_type, jurisdiction)
    required_fields = profile["required_fields"]
    inconsistency_severity = profile["inconsistency_severity"]
    address_trusted_sheet_types = profile["address_trusted_sheet_types"]
    log.append(
        f"[field_validator] profile={permit_type or 'default'} "
        f"jurisdiction={jurisdiction or '(legacy)'} "
        f"required_fields={list(required_fields)}"
    )

    # ── Pass 1: regex extraction across all pages ─────────────────────────────
    regex_fields: dict[str, list[dict]] = {
        "address": [], "apn": [], "sqft": [], "date": [], "signature": [],
    }

    for page in all_pages:
        text = page.get("text") or ""
        fn = page.get("filename", "")
        pn = page.get("page_number", 0)
        if not text.strip():
            continue

        if (page.get("sheet_type") or "unknown") in address_trusted_sheet_types:
            regex_fields["address"].extend(
                extract_addresses.invoke({"text": text, "filename": fn, "page_number": pn})
            )
        regex_fields["apn"].extend(
            extract_apn.invoke({"text": text, "filename": fn, "page_number": pn})
        )
        regex_fields["sqft"].extend(
            extract_sqft.invoke({"text": text, "filename": fn, "page_number": pn})
        )
        regex_fields["date"].extend(
            extract_dates.invoke({"text": text, "filename": fn, "page_number": pn})
        )
        regex_fields["signature"].extend(
            extract_signature_presence.invoke({"text": text, "filename": fn, "page_number": pn})
        )

    log.append(
        f"[field_validator] regex pass — "
        f"addresses={len(regex_fields['address'])}, "
        f"apns={len(regex_fields['apn'])}, "
        f"sqft={len(regex_fields['sqft'])}, "
        f"signatures={len(regex_fields['signature'])}"
    )

    # ── Pass 2: LLM extraction for NLP-hard fields ────────────────────────────
    llm_fields: dict[str, list[dict]] = {
        k: [] for k in ("owner_name", "applicant", "contractor", "adu_type", "adu_description")
    }
    try:
        target_pages = _select_llm_pages(all_pages)
        log.append(f"[field_validator] LLM extraction on {len(target_pages)} pages")
        pages_json = json.dumps([
            {
                "filename": p.get("filename", ""),
                "page_number": p.get("page_number", 0),
                "text": (p.get("text") or "")[:_LLM_MAX_CHARS],
            }
            for p in target_pages
        ])
        llm_fields = extract_nlp_fields.invoke({"pages_json": pages_json, "review_id": state.get("review_id")})
        log.append(
            f"[field_validator] LLM pass — "
            f"owners={len(llm_fields.get('owner_name', []))}, "
            f"applicants={len(llm_fields.get('applicant', []))}, "
            f"contractors={len(llm_fields.get('contractor', []))}"
        )
    except Exception as exc:
        errors.append(f"LLM extraction failed: {exc}")
        log.append(f"[field_validator] LLM error: {exc}")

    # ── Merge all extracted fields ────────────────────────────────────────────
    all_fields: dict[str, list[dict]] = {**regex_fields, **llm_fields}

    # A number the applicant already identified as something else is not the
    # project area.
    #
    # `extract_sqft` classifies figures by the label next to them, which works
    # when the drawing keeps them together. OCR does not always: on a real
    # Austin sheet "LOT AREA:" and its 7,800 ended up in different fragments,
    # so the lot arrived unlabelled and looked like the ADU. The builder knows
    # it is the lot, because somebody typed it.
    #
    # Only ever removes, never adds — an uploaded packet with no builder behind
    # it is unaffected, and a stated figure is not treated as evidence the
    # drawing contains one.
    known = state.get("builder_conditions") or {}
    not_the_work = {
        int(known[key]) for key in ("lot_area_sqft", "existing_gfa_sqft")
        if isinstance(known.get(key), (int, float))
    }
    if not_the_work and all_fields.get("sqft"):
        before = len(all_fields["sqft"])
        all_fields["sqft"] = [
            o for o in all_fields["sqft"]
            if _to_int(o.get("value")) not in not_the_work
        ]
        dropped = before - len(all_fields["sqft"])
        if dropped:
            log.append(
                f"[field_validator] dropped {dropped} sq ft occurrence(s) the "
                f"applicant stated are lot or existing area"
            )

    # ── Pass 2b: the drawings against the intake ─────────────────────────────
    #
    # Run BEFORE the internal cross-check, because a packet can be perfectly
    # self-consistent and still be the wrong packet — which is exactly what a
    # tester produced, and Packet Details called it "consistent".
    findings.extend(_reconcile_with_intake(known, all_fields, log))

    # ── Pass 3: cross-check each field ───────────────────────────────────────
    check_results: dict[str, dict] = {}
    for field_name, occurrences in all_fields.items():
        check_results[field_name] = cross_check_field(field_name, occurrences)
        for note in check_results[field_name].get("dropped", []):
            log.append(f"[field_validator] ignored {field_name} value — {note}")

    # A project with more than one dwelling unit legitimately has more than one
    # floor area, so "1274 vs 470 vs 1017" on a three-unit HOME project is the
    # correct state of the world, not a conflict. Telling the applicant "all
    # documents must use the same value" there is actively wrong advice.
    # austin_review runs upstream (austin_review → missing_document →
    # field_validator) and has already detected the unit count.
    multi_unit = bool(state.get("atx_multi_unit"))
    if multi_unit:
        for area_field in ("sqft", "adu_sqft", "addition_sqft"):
            if area_field in check_results and not check_results[area_field]["consistent"]:
                check_results[area_field]["consistent"] = True
                log.append(
                    f"[field_validator] {area_field} varies across documents but the "
                    "packet describes multiple dwelling units — not reported as an "
                    "inconsistency"
                )

    # ── Build Findings ────────────────────────────────────────────────────────

    # 1. Inconsistency findings — only for fields the active profile cares about
    for field_name, result in check_results.items():
        if field_name not in inconsistency_severity:
            continue  # field is extracted but not surfaced for this permit type
        if not result["consistent"] and len(result["unique_values"]) > 1:
            severity = inconsistency_severity[field_name]
            label = required_fields.get(field_name, {}).get("label", field_name)
            values_str = " vs. ".join(f'"{v}"' for v in result["unique_values"][:3])
            sources = _format_sources(result["occurrences"])

            findings.append(Finding(
                agent="field_validator",
                checklist_id=None,
                title=f"{label} inconsistency",
                description=(
                    f"Found conflicting {label.lower()} values across documents: "
                    f"{values_str}. "
                    "All documents in the packet must use the same value."
                ),
                severity=severity,
                status="inconsistent",
                evidence=sources,
                confidence=0.9,
            ))
            log.append(f"[field_validator] inconsistency: {field_name} — {values_str}")

    # 2. Missing required field findings — per the active permit-type profile
    for field_name, meta in required_fields.items():
        occurrences = all_fields.get(field_name, [])
        if not occurrences:
            # `known` is the builder intake, already loaded above for the
            # sq-ft filter. Severity is deliberately unchanged: knowing the
            # value does not put it on the drawing, and the city bounces the
            # sheet either way. Only the wording changes, from "go and find
            # out" to "here is what it is, put it on the sheet".
            stated = _stated_field_value(field_name, known)
            findings.append(Finding(
                agent="field_validator",
                checklist_id=None,
                title=(
                    f"{meta['label']} missing from the drawings"
                    if stated else f"{meta['label']} not found"
                ),
                description=_missing_field_description(
                    field_name, meta["label"], stated
                ),
                severity=meta["severity"],
                status="missing",
                evidence=None,
                confidence=0.7,
            ))
            log.append(
                f"[field_validator] missing: {field_name}"
                + (f" (applicant stated {stated})" if stated else "")
            )

    # 3. Signature presence confirmation (ADU-style packets only — for solar
    # the presence of a "signature line" doesn't carry the same meaning).
    if profile.get("run_signature_present_finding"):
        sig_occurrences = all_fields.get("signature", [])
        if sig_occurrences:
            findings.append(Finding(
                agent="field_validator",
                checklist_id=None,
                title="Signature fields detected",
                description=(
                    f"Signature fields found on {len(sig_occurrences)} page(s). "
                    "Verify all required forms are fully signed before submission."
                ),
                severity="low",
                status="present",
                evidence=_format_sources(sig_occurrences[:4]),
                confidence=0.8,
            ))

    log.append(
        f"[field_validator] complete — "
        f"{sum(1 for f in findings if f['status'] == 'inconsistent')} inconsistencies, "
        f"{sum(1 for f in findings if f['status'] == 'missing')} missing fields"
    )

    summary_fields = profile["summary_fields"]
    return {
        "findings": findings,
        "extracted_fields": {
            field: result for field, result in check_results.items()
            if field in summary_fields
        },
        "agent_log": log,
        "errors": errors,
    }


# ── helpers ───────────────────────────────────────────────────────────────────

def _select_llm_pages(all_pages: list[dict]) -> list[dict]:
    """
    Select the most information-dense pages for LLM extraction.
    Prioritises form/title/cover pages; fills remaining budget with text-rich pages.
    """
    priority = [
        p for p in all_pages
        if (p.get("sheet_type") or "") in _LLM_PRIORITY_SHEET_TYPES
    ]
    others = [
        p for p in all_pages
        if (p.get("sheet_type") or "") not in _LLM_PRIORITY_SHEET_TYPES
        and len((p.get("text") or "").strip()) > 100
    ]
    others.sort(key=lambda p: len(p.get("text") or ""), reverse=True)

    selected = priority[:_LLM_MAX_PAGES]
    remaining = _LLM_MAX_PAGES - len(selected)
    if remaining > 0:
        selected.extend(others[:remaining])
    return selected


def _format_sources(occurrences: list[dict]) -> str:
    """Format a brief source citation from a list of occurrences."""
    seen: set[str] = set()
    parts: list[str] = []
    for o in occurrences:
        key = f"{o.get('filename')} p.{o.get('page_number')}"
        if key not in seen:
            seen.add(key)
            val = o.get("value", "")[:40]
            parts.append(f'{key}: "{val}"')
        if len(parts) >= 3:
            break
    return "; ".join(parts)
