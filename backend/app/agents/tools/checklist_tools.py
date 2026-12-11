"""
Checklist matching tools for the Missing Document Agent.

Three deterministic tiers before any LLM is called:
  Tier 1 — form number match against state.detected_forms
  Tier 2 — sheet type match against state.all_pages[].sheet_type
  Tier 3 — alias keyword scan against full text corpus

Each tier returns a MatchResult that the agent merges into a Finding.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

import yaml
from langchain_core.tools import tool

from ..jurisdictions import (
    AUSTIN,
    NYC,
    SAN_FRANCISCO,
    data_dir_for,
    normalize as normalize_jurisdiction,
)
from ..workflows import checklist_filename_for

# Checklist YAMLs are namespaced by jurisdiction:
#   backend/data/checklists/<jurisdiction>/<type>_checklist.yaml
_CHECKLISTS_DIR = (
    Path(__file__).parent.parent.parent.parent  # backend root
    / "data" / "checklists"
)

# Default for unregistered permit types — keeps backwards-compatible behavior
# for any caller that doesn't pass a permit_type (most importantly the
# `load_adu_checklist` LangChain tool exported below).
_DEFAULT_CHECKLIST_FILENAME = "adu_checklist.yaml"


def checklist_path_for(
    jurisdiction: Optional[str], permit_type: Optional[str]
) -> Path:
    """
    Resolve the checklist YAML path for a (jurisdiction, permit_type).

    The jurisdiction directory is joined here rather than being baked into the
    spec's `checklist_filename`, so a WorkflowSpec physically cannot point at
    another city's checklist. An unregistered pair falls back to that
    jurisdiction's ADU checklist; `data_dir_for` falls back to San José for
    legacy rows written before jurisdiction existed.
    """
    filename = (
        checklist_filename_for(jurisdiction, permit_type)
        or _DEFAULT_CHECKLIST_FILENAME
    )
    return _CHECKLISTS_DIR / data_dir_for(jurisdiction) / filename

# Maps checklist plan_sheet items → ingestion sheet_type values
PLAN_SHEET_TYPE_MAP: dict[str, list[str]] = {
    "site_plan":          ["site_plan"],
    "floor_plan":         ["floor_plan"],
    "building_elevations": ["elevation"],
    "structural_sheets":  ["structural"],
    "mep_sheets":         ["mechanical", "electrical", "plumbing"],
    # Garage conversion checklist items (Phase 7)
    "site_plot_plan":               ["site_plan"],
    # Both halves of the split pair map to the same ingestion sheet_type.
    # Tier 2 cannot tell existing from proposed — that discrimination lives
    # in the tier-3 aliases — but it can still confirm A floor plan exists,
    # which is what keeps the proposed half from over-firing on a scanned set.
    "floor_plan_proposed":            ["floor_plan"],
    "floor_plan_existing_conditions": ["floor_plan"],
    "electrical_plan":              ["electrical"],
    "mechanical_heating_plan":      ["mechanical"],
    "plumbing_plan":                ["plumbing"],
    "structural_calcs":             ["structural"],
    # Electrical panel checklist items (Phase 7)
    "single_line_diagram":          ["electrical"],
    # Addition checklist items (Phase 7)
    "site_plan_setbacks":           ["site_plan"],
    "exterior_elevations":          ["elevation"],
    "foundation_plan":              ["structural"],
    "framing_plan":                 ["structural"],

    # ── Austin ───────────────────────────────────────────────────────────────
    # Only ids whose deliverable IS a drawing of a classifiable type. A Cost
    # Affidavit, a licence, a tabulation and an agreement are all documents,
    # and none of them is a sheet type — mapping one would make the classifier
    # confidently propose the wrong thing.
    "floor_plans":                  ["floor_plan"],
    "elevations":                   ["elevation"],
    "framing_wind_bracing":         ["structural"],
    "structural_details":           ["structural"],
    "deck_framing_foundation":      ["structural"],
    "pool_structural_plan":         ["structural"],
    "pool_electrical_plan":         ["electrical"],
    "mep_plans":                    ["mechanical", "electrical", "plumbing"],
    "mechanical_plan":              ["mechanical"],
    "panel_schedule":               ["electrical"],
    "site_plan_service_location":   ["site_plan"],
    "wire_diagram":                 ["electrical"],
    "gas_piping":                   ["plumbing"],

    # ── New York City ────────────────────────────────────────────────────────
    # NYC had NOTHING here. Its checklist ids are its own — `existing_proposed_
    # plans`, `site_survey`, `structural_plans_details` — and this map was
    # written against San José's and Austin's, so tier 2 of the scanner could
    # never match a sheet in New York and the builder's page classifier would
    # have had nothing to suggest there either. Half the launch.
    "existing_proposed_plans":      ["floor_plan", "elevation"],
    "structural_plans_details":     ["structural"],
    "structural_wind_racking":      ["structural"],
    "site_survey":                  ["site_plan"],
    "site_roof_plans_equipment":    ["site_plan"],
    "panel_schedule_riser":         ["electrical"],
}

# Corpus signals that suggest a condition likely applies
CONDITION_SIGNALS: dict[str, list[str]] = {
    # NOT a bare "302". Word boundaries stop it matching "R302", but a standalone
    # 302 is a code-section number in several unrelated systems — on the Riverside
    # ADU plan set it matched "uniform administrative code section 302.9" and
    # "ACI 302.2R-06", a concrete finishing standard, while "form 302" appeared
    # nowhere. That falsely made the Address Assignment Request a requirement.
    "new_address_needed":           ["new address", "address assignment", "form 302",
                                     "address request"],
    "detached_new_construction":    ["detached", "new construction", "new detached", "new adu"],
    # Deliberately specific — "utility" alone appears in too many non-capacity contexts
    "utility_capacity_required":    ["water flow", "sewer capacity", "water service", "water meter",
                                     "utility capacity", "flow acceptance"],
    "attached_adu":                 ["attached", "attached adu", "attached unit"],
    "hillside_or_soil_review_required": [
        "hillside", "steep slope", "hillside grading", "retaining wall", "landslide",
    ],
    "new_construction":             ["new construction", "new adu", "new detached", "new attached"],
    "structural_modifications":     ["structural", "foundation", "framing", "shear wall"],
    "mep_scope_required":           ["mechanical", "electrical", "plumbing", "hvac", "panel", "mep"],
    # ── Solar / storage conditions (Phase 7) ──────────────────────────────────
    "includes_battery_storage":     ["battery storage", "energy storage", "ess",
                                     "battery system", "stationary storage",
                                     "powerwall", "ul 9540", "bess", "battery backup"],
    "retrofit_existing_roof":       ["existing roof", "retrofit", "add solar to",
                                     "existing home", "existing dwelling",
                                     "existing structure", "existing residence"],
    # `ballast` alone matches racking specs that mention ballasted-ROOF
    # mounts (a rooftop pattern, not ground-mount) and electrical-ballast
    # boilerplate on inverter datasheets. Restrict to phrase-level matches
    # that unambiguously indicate ground-mount construction.
    "ground_mount_installation":    ["ground mount", "ground-mount", "pole mount",
                                     "ballasted foundation", "ballasted mount",
                                     "ballasted array", "ground-mounted array",
                                     "helical pile", "driven pile"],
    "concurrent_reroof":            ["reroof", "re-roof", "roof replacement",
                                     "roof tear off", "tear-off", "new roof"],
    # Default for SJ residential solar — almost all are grid-tied. Keyword
    # signals confirm explicit interconnection scope.
    "grid_tied_system":             ["grid tied", "grid-tied", "grid connected",
                                     "grid-connected", "nem", "net energy metering",
                                     "interconnection", "pg&e"],
    # ── Kitchen / bath remodel conditions (Phase 7) ───────────────────────────
    "kb_fixture_relocation":        ["relocate", "relocated", "relocating",
                                     "new location", "move sink", "move toilet",
                                     "moved fixture", "add fixture", "added fixture",
                                     "new fixture location", "fixture relocation",
                                     "relocate plumbing", "reroute plumbing",
                                     "new island sink", "adding a shower",
                                     "second sink", "additional fixture"],
    "kb_window_door_change":        ["new window", "enlarge window", "enlarged window",
                                     "window opening", "new opening", "infill window",
                                     "window relocation", "relocate window",
                                     "new door opening", "widen opening",
                                     "window schedule", "door schedule",
                                     "egress window", "replace window frame"],
    "kb_gas_work":                  ["gas line", "gas piping", "gas range",
                                     "gas cooktop", "new gas", "relocate gas",
                                     "extend gas", "gas isometric", "fuel gas",
                                     "gas outlet", "gas stub"],
    # ── Decks conditions (Phase 7) ────────────────────────────────────────────
    "deck_has_stairs":              ["stair", "stairs", "stringer", "tread",
                                     "riser", "handrail", "stair detail"],
    "deck_guards_required":         ["guardrail", "guard rail", "baluster",
                                     "42\" guard", "42 in guard", "r312",
                                     "above grade", "elevated deck"],
    "deck_attached_to_dwelling":    ["ledger", "ledger board", "band joist",
                                     "rim joist", "attached deck",
                                     "deck attached", "ledger attachment"],
    "deck_needs_engineering":       ["structural calc", "p.e. stamp", "pe stamp",
                                     "engineer stamp", "stamped by",
                                     "elevated deck", "hot tub", "spa", "pool deck"],
    "deck_wui_zone":                ["wui", "wildland urban", "wildland-urban",
                                     "very high fire", "vhfhsz", "r337",
                                     "chapter 7a", "ignition resistant",
                                     "ignition-resistant", "sfm 12-7a"],
    # ── Garage conversion conditions (Phase 7) ────────────────────────────────
    # No bare "adu" — it substring-matches "graduate"/"adult" (same class of
    # bug as the "ess" ⊂ "address" incident).
    "gc_is_adu":                    ["accessory dwelling", "adu universal",
                                     "form 312", "granny flat", "in-law unit",
                                     "junior accessory", "jadu", "kitchenette",
                                     "second dwelling unit"],
    "gc_non_adu":                   ["family room", "bedroom", "home office",
                                     "rec room", "recreation room", "game room",
                                     "media room", "den", "gym"],
    "gc_fire_separation_required":  ["garage to remain", "remaining garage",
                                     "partial conversion", "accessory dwelling",
                                     "dwelling unit separation"],
    "gc_garage_door_infill_required": ["garage door infill", "door infill",
                                        "garage door opening", "infill detail",
                                        "framed opening"],
    "gc_has_bedroom":               ["bedroom", "sleeping room", "guest room"],
    "gc_new_plumbing":              ["bathroom", "shower", "toilet", "kitchenette",
                                     "kitchen", "laundry", "wet bar", "lavatory",
                                     "water closet"],
    "gc_structural_modifications":  ["shear wall", "structural calc", "bearing wall",
                                     "raised floor", "sleepers", "new opening",
                                     "engineer"],
    # ── Electrical panel conditions (Phase 7) ─────────────────────────────────
    # Fallback corpus scans only — the electrical_panel_agent's state flags
    # short-circuit these for electrical_panel_upgrade packets.
    "ep_load_calc_required":        ["ev charger", "evse", "electric vehicle",
                                     "heat pump", "induction", "added load",
                                     "additional load", "new circuit",
                                     "accessory dwelling", "electrification"],
    "ep_plan_review_required":      ["relocation", "relocate", "underground service",
                                     "service lateral", "overhead to underground",
                                     "600 amp", "exterior finish"],
    "ep_relocation":                ["relocation", "relocate", "new panel location",
                                     "new service location", "proposed location",
                                     "move panel", "move the panel"],
    "ep_ev_charger":                ["ev charger", "evse", "electric vehicle",
                                     "charging station", "level 2 charger",
                                     "wall connector"],
    "ep_solar_interplay":           ["solar", "photovoltaic", "backfeed", "backfed",
                                     "705.12", "pv breaker", "powerwall",
                                     "energy storage", "battery storage"],
    "ep_exterior_finish_change":    ["stucco", "semi-flush", "semi flush",
                                     "flush mount", "flush-mount",
                                     "water-resistive barrier", "weather barrier",
                                     "wrb", "siding repair"],
    # ── Addition conditions (Phase 7) ─────────────────────────────────────────
    # Fallback corpus scans only — the addition_agent's state flags
    # short-circuit these for addition packets.
    "add_structural_calcs_required": ["structural calc", "lateral analysis",
                                      "shear wall", "second story",
                                      "second-story", "engineered",
                                      "stamped calculations", "holdown",
                                      "hold-down"],
    "add_sfhp_required":            ["single-family house permit",
                                     "single family house permit", "sfhp",
                                     "third story", "historic resource",
                                     "riparian", "planning permit",
                                     "planning approval"],
    "add_sprinklers_triggered":     ["fire sprinkler", "nfpa 13d", "13d",
                                     "sprinklered", "sprinkler system",
                                     "sprinkler plan"],
    "add_new_bedroom":              ["bedroom", "sleeping room", "guest room",
                                     "master suite", "primary suite"],
    "add_new_plumbing":             ["bathroom", "bath addition", "kitchen",
                                     "laundry", "toilet", "shower", "lavatory",
                                     "water closet", "gas piping"],
    # ── Austin conditions (jurisdiction expansion, 2026-07-28) ────────────────
    # Corpus fallbacks only — austin_review's atx_* state flags are
    # authoritative and short-circuit these. No bare short tokens: "far"
    # substring-matches "farther"/"warfare", and "atx" appears in vendor
    # boilerplate, so every signal here is a phrase or a word-boundary token.
    "atx_subject_to_subchapter_f":  ["subchapter f", "mcmansion", "mc mansion",
                                     "floor to area ratio", "floor-to-area ratio",
                                     "gross floor area", "tent envelope",
                                     "building coverage", "impervious cover",
                                     "impervious coverage"],
    # Austin issues ONE permit for "Pool and/or Uncovered Deck", so the deck
    # checklist carries the pool sheets. They used to be `required: always`,
    # which asked a homeowner building a deck for a pool safety barrier and an
    # equipotential bonding grid. Barriers and bonding are ISPSC Ch. 3 / NEC
    # pool provisions; a deck with no pool has neither.
    #
    # No bare "pool": it substring-matches "pooled", and "pool deck" is a deck
    # term that appears in deck-only sets.
    "atx_pool_in_scope":            ["swimming pool", "pool shell",
                                     "pool structure", "spa", "hot tub",
                                     "pool barrier", "pool fence",
                                     "pool equipment", "pump motor",
                                     "bonding grid", "equipotential",
                                     "ispsc", "depth marking"],
    "atx_protected_tree_present":   ["protected tree", "heritage tree",
                                     "critical root zone", "tree survey",
                                     "tree protection", "city arborist",
                                     "root zone", "tree ordinance",
                                     "caliper", "diameter at breast height",
                                     "dbh"],
    "atx_exterior_envelope_change": ["exterior wall", "new structure",
                                     "exterior modification", "building footprint",
                                     "new construction", "addition",
                                     "exterior elevation change"],
    "atx_trade_permits_required":   ["trade permit", "electrical permit",
                                     "plumbing permit", "mechanical permit",
                                     "hvac permit", "licensed electrician",
                                     "licensed plumber", "fire sprinkler permit"],
    "atx_structure_45_years_or_older": ["historic", "historic district",
                                        "historic landmark", "year built",
                                        "historic review", "preservation",
                                        "contributing structure"],
    "atx_ess_present":              ["energy storage", "battery storage",
                                     "battery backup", "powerwall", "ess",
                                     "kwh storage", "storage capacity"],
    # Austin Energy's transformer capacity review, which is NOT the battery
    # question — that one is DG Plan Review and keeps `atx_ess_present`. This
    # fires at 25 kW-ac combined, on the Downtown Network, or with a
    # grid-parallel generator.
    "atx_transformer_capacity_review": ["transformer capacity",
                                     "downtown network", "spinning generator",
                                     "25 kw", "25kw", "dg planning application",
                                     "grid parallel", "grid-parallel"],
    "atx_requires_building_permit": ["ground mount", "ground-mount",
                                     "solar shingle", "solar shingles",
                                     "building integrated photovoltaic",
                                     "bipv", "engineer stamped",
                                     "engineer-stamped"],
    "atx_in_floodplain_or_erosion_zone": ["floodplain", "flood plain",
                                     "flood hazard", "erosion hazard",
                                     "fema", "firm panel"],
    "atx_utility_side_work":        ["utility side", "service lateral",
                                     "weatherhead", "service drop",
                                     "meter can", "meter socket",
                                     "overhead to underground",
                                     "service upgrade", "espa"],
    # ── NYC conditions (jurisdiction expansion, 2026-08-13) ───────────────────
    # Corpus fallbacks only — nyc_review's nyc_* state flags are authoritative
    # and short-circuit these. Note these signals detect the *scope that
    # triggers a gate*, not evidence the gate was satisfied: "plumbing" means
    # an LMP filing is needed, and whether one exists is the flag's job.
    "nyc_plumbing_scope":           ["plumbing", "water closet", "lavatory",
                                     "fixture schedule", "riser diagram",
                                     "waste and vent", "gas piping", "fuel gas",
                                     "sanitary", "water supply"],
    "nyc_electrical_scope":         ["electrical", "panel schedule",
                                     "branch circuit", "service entrance",
                                     "load calculation", "single line diagram",
                                     "one line diagram", "receptacle"],
    "nyc_asbestos_investigation_required": ["asbestos", "acp-5", "acp5",
                                            "acp-7", "acp7",
                                            "certified asbestos investigator",
                                            "asbestos-containing",
                                            "asbestos containing"],
    "nyc_landmark_or_historic":     ["landmark", "landmarks preservation",
                                     "historic district",
                                     "certificate of appropriateness",
                                     "certificate of no effect",
                                     "permit for minor work",
                                     "designated landmark"],
    "nyc_occupied_during_construction": ["tenant protection",
                                         "occupied during construction",
                                         "occupied dwelling",
                                         "notice to occupants",
                                         "occupied building", "occupied unit"],
    "nyc_coop_or_condo":            ["co-op", "coop", "condominium",
                                      "condo", "alteration agreement",
                                      "board approval", "managing agent"],
    "nyc_co_change":                ["certificate of occupancy", "change of use",
                                     "change in use", "change of occupancy",
                                     "new dwelling unit", "use group",
                                     "additional story"],
    "nyc_flood_zone":               ["floodplain", "flood plain", "firm panel",
                                     "base flood elevation",
                                     "design flood elevation",
                                     "substantial improvement", "appendix g",
                                     "flood hazard", "special flood hazard area"],
    "nyc_ess_present":              ["energy storage", "battery storage",
                                     "battery backup", "powerwall",
                                     "ul 9540", "storage capacity",
                                     "certificate of approval"],
    "nyc_cellar_conflict":          ["cellar"],
    "nyc_rdp_identified":           ["registered architect",
                                     "professional engineer",
                                     "registered design professional",
                                     "applicant of record", "signed and sealed",
                                     "licensed architect", "licensed engineer"],
    # ── SF conditions (jurisdiction expansion, 2026-08-15) ───────────────────
    # Corpus fallbacks only — sf_review's sf_* flags are authoritative and
    # short-circuit these. As with the NYC block these detect the SCOPE that
    # triggers a control, not evidence the control was satisfied: "demolition"
    # means §317 needs answering, and whether it was answered is the flag's job.
    "sf_section_311_exposure":      ["horizontal addition", "vertical addition",
                                     "rear addition", "story addition",
                                     "roof deck", "new deck", "bay window",
                                     "detached adu", "building expansion",
                                     "exterior dimensions"],
    "sf_historic_resource":         ["article 10", "article 11", "landmark",
                                     "historic district", "historic resource",
                                     "conservation district", "contributory",
                                     "certificate of appropriateness"],
    "sf_unit_loss_scope":           ["demolition", "demolish", "unit merger",
                                     "merger of dwelling", "unauthorized unit",
                                     "unauthorized dwelling unit",
                                     "removal of dwelling", "section 317",
                                     "tantamount to demolition"],
    "sf_adu_state_program":         ["state adu", "government code 66323",
                                     "66323", "ministerial approval",
                                     "streamlined adu"],
    "sf_adu_local_program":         ["local adu", "section 207.1",
                                     "notice of addition", "costa-hawkins",
                                     "costa hawkins", "rent board"],
    "sf_agent_filed":               ["authorization of agent",
                                     "agent authorization", "authorized agent",
                                     "letter of authorization"],
    "sf_site_permit_path":          ["site permit", "form 1/2", "addenda",
                                     "addendum"],
}


# ── public tools ─────────────────────────────────────────────────────────────

@tool
def load_adu_checklist() -> list[dict]:
    """Load and return all ADU checklist items from the YAML source."""
    return _load_checklist()


@tool
def match_by_form_number(form_number: str, detected_forms: list[str]) -> dict:
    """
    Check whether a form number is present in the detected_forms list from ingestion.
    Returns {"matched": bool, "evidence": str | None, "confidence": float}.
    """
    if not form_number:
        return {"matched": False, "evidence": None, "confidence": 0.0}
    norm = form_number.strip()
    for found in detected_forms:
        if norm == found.strip():
            return {
                "matched": True,
                "evidence": f"Form {norm} detected by ingestion agent",
                "confidence": 0.95,
            }
    return {"matched": False, "evidence": None, "confidence": 0.0}


#: Titles that announce a page listing the set rather than drawing part of it.
_INDEX_PAGE_TITLES = (
    "drawing index", "sheet index", "index of drawings", "index of sheets",
    "drawing list", "sheet list", "table of contents", "cover sheet",
    "title sheet",
)


def _is_index_page(page: dict) -> bool:
    """
    A page that is a drawing index, not a drawing.

    Both halves are required. A title alone is not enough — "COVER SHEET AND
    SITE PLAN" is a real and common sheet in small residential sets, and
    skipping it would report a site plan missing that is plainly there. The
    page must also carry an actual index listing.
    """
    title = (page.get("sheet_title") or "").lower()
    if not any(marker in title for marker in _INDEX_PAGE_TITLES):
        return False
    return bool(_index_regions((page.get("text") or "").lower()))


@tool
def match_by_sheet_type(checklist_id: str, all_pages: list[dict]) -> dict:
    """
    Check whether any page was classified as the expected sheet type for
    this checklist item. Returns {"matched": bool, "evidence": str | None,
    "confidence": float}.
    """
    expected_types = PLAN_SHEET_TYPE_MAP.get(checklist_id, [])
    if not expected_types:
        return {"matched": False, "evidence": None, "confidence": 0.0}

    # An index page is evidence of INTENT, not of presence.
    #
    # The cover sheet lists every drawing the set was meant to contain, so the
    # page classifier reads a structural sheet, a mechanical sheet and an
    # egress schedule on it and reports the page as carrying several drawings.
    # This tier then credited the cover for each of them at 0.85 — a packet
    # was told its structural details were PRESENT, with "COVER SHEET AND
    # DRAWING INDEX" quoted back as the evidence, while the S-sheet named in
    # that index was not in the file.
    #
    # Skipped rather than downgraded, and only for pages that are BOTH titled
    # like an index and carrying an index listing. Small residential sets
    # genuinely do put the site plan on the cover, and a blanket skip would
    # trade this false alarm for a missed detection on exactly the packets
    # this product is for. A skipped page still reaches the alias tier and the
    # model, either of which can confirm from the page's own content.
    for page in all_pages:
        if _is_index_page(page):
            continue
        # Read every type on the page, not only the dominant one.
        #
        # This checked `sheet_type`, a single string, so a sheet carrying the
        # site plan AND the floor plans AND a foundation detail matched only
        # whichever one the classifier named first — and the packet was told
        # its site plan was missing while the site plan was on the sheet. Small
        # residential sets put everything on one or two pages, which is exactly
        # the packet this product is for.
        #
        # `sheet_type` is still read, so a page classified before `sheet_types`
        # existed still matches.
        types = page.get("sheet_types") or []
        candidates = {str(t).lower() for t in types}
        primary = (page.get("sheet_type") or "").lower()
        if primary:
            candidates.add(primary)

        hit = next((t for t in expected_types if t in candidates), None)
        if hit:
            fn = page.get("filename", "")
            pn = page.get("page_number", "")
            title = page.get("sheet_title") or hit
            shared = len(candidates - {"unknown"}) > 1
            return {
                "matched": True,
                "evidence": (
                    f"'{title}' detected in {fn} p.{pn}"
                    + (" (sheet carries several drawings)" if shared else " sheet")
                ),
                "confidence": 0.85,
            }
    return {"matched": False, "evidence": None, "confidence": 0.0}


#: Words that turn a document's name into a POINTER to it.
#:
#: A drawing sheet says "SUBMITTED WITH PERMIT APPLICATION" in its title block
#: and "BUILDING PERMIT APPLICATION NO. ____" beside a blank field. Both name
#: the document. Neither is the document. Counting them as evidence reported a
#: permit application the applicant had never filled in — and they would have
#: found that out at intake.
#:
#: This is the same distinction the outreach copy guard needed: a disclosure
#: and a claim look identical to a substring search, and only context separates
#: them.
_REFERENCE_BEFORE = (
    "submitted with", "submit with", "see ", "refer to", "per ", "attach",
    "attached to", "included with", "include with", "accompanies",
    "accompanying", "along with", "together with", "as shown on",
    "as noted on", "filed with", "file with", "provided with",
)

#: A label followed by a field is a form's blank, not a form.
_REFERENCE_AFTER = ("no.", "number", "#", "no:", "num.")

#: Naming a document as an OBLIGATION is not producing it.
#:
#: A San Francisco ADU program declaration — a correct, well-written sheet —
#: states the consequences of electing the Local program: "the unit is subject
#: to San Francisco rent control through a Costa-Hawkins regulatory
#: agreement", "Planning Code Section 311 neighbourhood notification applies",
#: "a Notice of Addition of ADU(s) must be provided to residents". The alias
#: scan read all three as the documents themselves, and none of them was in
#: the packet.
#:
#: That is the worst possible direction for this to fail in, because the
#: better an applicant documents what they still owe, the more credit they get
#: for not having done it. One sheet listing three obligations produced three
#: false positives.
#:
#: Split from `_REFERENCE_BEFORE` because these sit on the other side of the
#: name: "…notification APPLIES", "…agreement IS REQUIRED". Phrases that sit
#: before it ("subject to", "requires a") go in the BEFORE list.
_OBLIGATION_AFTER = (
    "applies", "apply", "applied", "is required", "are required",
    "will be required", "must be", "shall be", "would be required",
    "is needed", "will need", "must accompany", "is triggered",
    "will trigger", "triggers",
)

_OBLIGATION_BEFORE = (
    "subject to", "requires a", "requires an", "require a", "require an",
    "required to obtain", "will need a", "will need an", "must obtain",
    "must provide a", "must provide an", "consequences of",
)


#: Words that turn a mention into a DENIAL of the thing named.
#:
#: A New York plan sheet reads "NO HISTORIC DISTRICT OR INDIVIDUAL LANDMARK PER
#: OWNER". The alias "landmark" is in there, so the scanner reported the
#: Landmarks Preservation Commission approval as PRESENT — off a sentence whose
#: entire purpose was to say the property is not landmarked. It then warned in
#: the same report that LPC approval was required, which is a packet
#: contradicting itself in front of the applicant.
#:
#: Same shape as `_REFERENCE_BEFORE` one step further out: a pointer is not the
#: document, and a denial is not the document either.
_DENIAL_BEFORE = (
    "no ", "not ", "none", "without", "outside", "n/a", "na ", "exempt",
    "excluded", "excluding", "does not", "do not", "is not", "are not",
    "isn't", "aren't", "never", "nor ",
)

#: How far back a denial reaches. A denial governs the phrase it introduces and
#: the short list after it — "no historic district or individual landmark" —
#: not the whole paragraph.
_DENIAL_WINDOW = 60


def _is_denied(corpus_lower: str, begin: int) -> bool:
    """Does a denial govern the mention starting here?"""
    before = corpus_lower[max(0, begin - _DENIAL_WINDOW):begin]
    return any(marker in before for marker in _DENIAL_BEFORE)


def _is_reference(corpus_lower: str, begin: int, end: int) -> bool:
    """Is this mention pointing AT the document rather than being it?"""
    before = corpus_lower[max(0, begin - 28):begin]
    after = corpus_lower[end:end + 10].lstrip(" :")
    if any(before.rstrip().endswith(p.strip()) for p in _REFERENCE_BEFORE):
        return True
    if any(p in before for p in _REFERENCE_BEFORE):
        return True
    if _is_obligation(corpus_lower, begin, end):
        return True
    return any(after.startswith(p) for p in _REFERENCE_AFTER)


def _sentence_bounds(corpus_lower: str, at: int) -> tuple[int, int]:
    """
    The sentence containing `at`, bounded by a full stop OR a newline.

    Newline counts because a sheet TITLE is its own line and rarely ends in a
    full stop. Without it, "GREEN BUILDING COMPLIANCE CHECKLIST\\nthese
    measures are required" would read as one sentence and the title — which is
    the document — would be suppressed by the body's obligation wording.
    """
    start = max(
        corpus_lower.rfind(".", 0, at) + 1,
        corpus_lower.rfind("\n", 0, at) + 1,
    )
    stop_candidates = [
        i for i in (corpus_lower.find(".", at), corpus_lower.find("\n", at))
        if i != -1
    ]
    stop = min(stop_candidates) if stop_candidates else len(corpus_lower)
    return start, stop


def _is_obligation(corpus_lower: str, begin: int, end: int) -> bool:
    """
    Is this mention saying the document is OWED rather than attached?

    Scoped to the sentence rather than to a character window. The window was
    the first attempt and it was too small for the sentences this actually
    appears in — "Planning Code Section 311 neighbourhood notification
    applies, with a 30-day public review period" puts 28 characters between
    the name and the verb, and "subject to San Francisco rent control through
    a Costa-Hawkins regulatory agreement" puts 47 before it. Widening the
    window far enough to catch those would reach into neighbouring sentences,
    which is the failure in the other direction.

    The two directions get different boundaries, and the asymmetry is the
    point. Looking BACKWARD, a newline is not a boundary: prose wraps, and
    "…is subject to San Francisco rent control through a\\nCosta-Hawkins
    regulatory agreement" is one sentence split by the PDF's line breaks.
    Looking FORWARD it is a boundary, because that is what protects a sheet
    TITLE from its own body — "GREEN BUILDING COMPLIANCE CHECKLIST\\nthese
    measures are required" must credit the title, and a title never carries
    the obligation wording itself.
    """
    _, stop = _sentence_bounds(corpus_lower, begin)
    lead_start = corpus_lower.rfind(".", 0, begin) + 1
    lead = corpus_lower[lead_start:begin]
    trail = corpus_lower[end:stop]
    if any(p in lead for p in _OBLIGATION_BEFORE):
        return True
    return any(p in trail for p in _OBLIGATION_AFTER)


#: Headings that introduce a LIST of sheets rather than a sheet.
_INDEX_HEADINGS = (
    "drawing index", "sheet index", "index of drawings", "index of sheets",
    "drawing list", "sheet list", "list of drawings", "table of contents",
)

#: A sheet designator: A-100, S1, M-2.1, G-004, T100.
_SHEET_NO = re.compile(r"^[a-z]{1,3}[-–.]?\s?\d{1,4}(?:\.\d+)?[a-z]?$")

#: How far an index run may extend before we stop believing it is one.
_INDEX_MAX_CHARS = 2600


def _index_regions(corpus_lower: str) -> list[tuple[int, int]]:
    """
    Character ranges occupied by a drawing index.

    A DRAWING INDEX lists every sheet the set was supposed to contain, and
    sets routinely ship with sheets the index still names — a sheet gets cut
    late and nobody revises the cover. The alias scan read those lines as the
    sheets themselves, so a packet was told it had a garage-door infill detail
    and a mechanical plan that were not in the file. Both are exactly the
    documents whose absence a plan checker rejects on, and both were reported
    PRESENT with the index line quoted back as the evidence.

    This is the third shape of the same mistake `_is_reference` and
    `_is_denied` already guard: a pointer is not the document, a denial is not
    the document, and a LISTING is not the document either.

    Bounded by the index's own CADENCE — sheet number, title, sheet number,
    title — rather than by a fixed window or by "short line". The permissive
    version accepted any line under 72 characters that did not end in
    punctuation, which is also what a title block looks like: the run swallowed
    the next two pages, and the permit application on page 2 stopped matching
    its own aliases. That failure is invisible from the outside, because
    another tier happened to catch the document anyway.

    So a title line only counts when a sheet designator came immediately
    before it, and two lines that fit neither slot end the run — which is
    exactly where the next page's title block begins.
    """
    regions: list[tuple[int, int]] = []
    for heading in _INDEX_HEADINGS:
        at = corpus_lower.find(heading)
        while at != -1:
            cursor = at + len(heading)
            limit = min(len(corpus_lower), cursor + _INDEX_MAX_CHARS)
            strikes = 0
            end = cursor
            after_sheet_no = False
            while cursor < limit:
                nl = corpus_lower.find("\n", cursor)
                if nl == -1 or nl > limit:
                    nl = limit
                line = corpus_lower[cursor:nl].strip(" \t.·—-")
                if not line:
                    cursor = nl + 1
                    continue
                if _SHEET_NO.match(line):
                    strikes = 0
                    after_sheet_no = True
                    end = nl
                elif after_sheet_no and len(line) <= 72:
                    strikes = 0
                    after_sheet_no = False
                    end = nl
                else:
                    after_sheet_no = False
                    strikes += 1
                    if strikes >= 2:
                        break
                cursor = nl + 1
            if end > at:
                regions.append((at, end))
            at = corpus_lower.find(heading, at + 1)
    return regions


def _in_index(regions: list[tuple[int, int]], begin: int) -> bool:
    return any(start <= begin < stop for start, stop in regions)


@tool
def match_by_aliases(aliases: list[str], corpus: str) -> dict:
    """
    Keyword-scan a text corpus for any alias of a checklist item.
    Returns {"matched": bool, "matched_alias": str | None, "confidence": float}.
    """
    corpus_lower = corpus.lower()
    index_regions = _index_regions(corpus_lower)

    # Distinct PLACES in the text, not distinct alias strings.
    #
    # Confidence rose with the number of aliases that matched, on the theory
    # that more hits mean more corroboration. But a document's aliases are
    # near-synonyms, and several of them are substring-extensions of each
    # other: "permit application" and "building permit application" match the
    # SAME characters. One mention in a title block therefore scored as two
    # independent pieces of evidence — 0.65, over the 0.60 threshold — and a
    # drawing sheet reading "SUBMITTED WITH PERMIT APPLICATION" was reported as
    # the permit application being PRESENT.
    #
    # That is the worst direction for this to fail in. A document wrongly
    # marked missing costs the user a look; one wrongly marked present is a
    # form they never filled in, which they find out about at intake. And the
    # bug got WORSE the more aliases a checklist entry had — the richer the
    # vocabulary, the easier the false positive.
    spans: list[tuple[int, int]] = []
    first_alias: Optional[str] = None
    for alias in aliases:
        needle = alias.lower()
        if not needle:
            continue
        start = corpus_lower.find(needle)
        while start != -1:
            spans.append((start, start + len(needle)))
            if first_alias is None:
                first_alias = alias
            start = corpus_lower.find(needle, start + 1)

    if not spans:
        return {"matched": False, "matched_alias": None, "confidence": 0.0}

    spans.sort()
    distinct = 0
    reach = -1
    for begin, end in spans:
        if begin >= reach:          # a place we have not already counted
            if (
                not _is_reference(corpus_lower, begin, end)
                and not _is_denied(corpus_lower, begin)
                and not _in_index(index_regions, begin)
            ):
                distinct += 1
            reach = end
        else:
            reach = max(reach, end)

    if distinct == 0:
        # Every mention was a pointer to the document, a denial of it, or a
        # line in the drawing index — none of which is the document.
        return {"matched": False, "matched_alias": None, "confidence": 0.0,
                "distinct_mentions": 0}

    confidence = min(0.45 + distinct * 0.10, 0.75)
    return {
        "matched": True,
        "matched_alias": first_alias,
        "confidence": confidence,
        "distinct_mentions": distinct,
    }


# ── condition evaluation ──────────────────────────────────────────────────────

def evaluate_condition(
    condition: str,
    classified_permit_type: str,
    corpus: str,
    jurisdiction: Optional[str] = None,
    adu_subtype: Optional[str] = None,
    solar_subtype: Optional[str] = None,
    solar_includes_storage: Optional[bool] = None,
    kb_subtype: Optional[str] = None,
    kb_structural_change: Optional[bool] = None,
    kb_fixture_relocation: Optional[bool] = None,
    kb_window_door_change: Optional[bool] = None,
    kb_gas_work: Optional[bool] = None,
    deck_subtype: Optional[str] = None,
    deck_elevated: Optional[bool] = None,
    deck_energy_scope: Optional[bool] = None,
    deck_attached_to_dwelling: Optional[bool] = None,
    deck_has_stairs: Optional[bool] = None,
    deck_pool_spa: Optional[bool] = None,
    deck_wui_zone: Optional[bool] = None,
    deck_needs_engineering: Optional[bool] = None,
    gc_is_adu: Optional[bool] = None,
    gc_partial_garage_remains: Optional[bool] = None,
    gc_has_bedroom: Optional[bool] = None,
    gc_new_plumbing: Optional[bool] = None,
    gc_structural_modifications: Optional[bool] = None,
    ep_relocation: Optional[bool] = None,
    ep_ev_charger: Optional[bool] = None,
    ep_solar_interplay: Optional[bool] = None,
    ep_exterior_finish_change: Optional[bool] = None,
    ep_load_calc_required: Optional[bool] = None,
    ep_plan_review_required: Optional[bool] = None,
    add_structural_calcs_required: Optional[bool] = None,
    add_sfhp_required: Optional[bool] = None,
    add_sprinklers_triggered: Optional[bool] = None,
    add_new_bedroom: Optional[bool] = None,
    add_new_plumbing: Optional[bool] = None,
    atx_subject_to_subchapter_f: Optional[bool] = None,
    atx_protected_tree_present: Optional[bool] = None,
    atx_exterior_envelope_change: Optional[bool] = None,
    atx_trade_permits_required: Optional[bool] = None,
    atx_structure_45_years_or_older: Optional[bool] = None,
    atx_ess_present: Optional[bool] = None,
    atx_requires_building_permit: Optional[bool] = None,
    atx_utility_side_work: Optional[bool] = None,
    atx_in_floodplain_or_erosion_zone: Optional[bool] = None,
    nyc_rdp_identified: Optional[bool] = None,
    nyc_plumbing_scope: Optional[bool] = None,
    nyc_electrical_scope: Optional[bool] = None,
    nyc_asbestos_investigation_required: Optional[bool] = None,
    nyc_landmark_or_historic: Optional[bool] = None,
    nyc_occupied_during_construction: Optional[bool] = None,
    nyc_coop_or_condo: Optional[bool] = None,
    nyc_co_change: Optional[bool] = None,
    nyc_flood_zone: Optional[bool] = None,
    nyc_ess_present: Optional[bool] = None,
    nyc_cellar_conflict: Optional[bool] = None,
    sf_section_311_exposure: Optional[bool] = None,
    sf_historic_resource: Optional[bool] = None,
    sf_unit_loss_scope: Optional[bool] = None,
    sf_adu_state_program: Optional[bool] = None,
    sf_adu_local_program: Optional[bool] = None,
    sf_agent_filed: Optional[bool] = None,
    sf_site_permit_path: Optional[bool] = None,
) -> str:
    """
    Evaluate whether a conditional checklist item's condition applies.
    Returns: "applies" | "does_not_apply" | "unknown"

    Type-derived conditions consult authoritative state fields populated by
    type-specialist agents (solar_subtype, adu_subtype, etc.) BEFORE falling
    back to corpus keyword scans. Corpus signals false-positive on product
    datasheets that reference alternate install scenarios (e.g. a rooftop
    racking spec sheet mentioning "ground mount" as an alternative use).

    `jurisdiction` selects which condition family is authoritative. The
    `atx_*` flags come from `austin_review` and only ever appear in Austin
    checklists; the unprefixed and `gc_*`/`ep_*`/`add_*` families come from the
    shared scope-detection agents. A condition key that isn't recognized for
    the active jurisdiction falls through to "unknown", which risk_scoring
    weights far below a genuine miss.
    """
    corpus_lower = corpus.lower()

    # ── Austin-authoritative conditions ───────────────────────────────────────
    # Checked first and returned unconditionally: these keys only exist in
    # Austin checklists, and austin_review is the only writer of the flags.
    # No atx_* key is a substring of another.
    if _is_austin(jurisdiction):
        for key, flag in (
            ("atx_subject_to_subchapter_f",     atx_subject_to_subchapter_f),
            ("atx_protected_tree_present",      atx_protected_tree_present),
            ("atx_exterior_envelope_change",    atx_exterior_envelope_change),
            ("atx_trade_permits_required",      atx_trade_permits_required),
            ("atx_structure_45_years_or_older", atx_structure_45_years_or_older),
            ("atx_ess_present",                 atx_ess_present),
            ("atx_requires_building_permit",    atx_requires_building_permit),
            ("atx_utility_side_work",           atx_utility_side_work),
            ("atx_in_floodplain_or_erosion_zone", atx_in_floodplain_or_erosion_zone),
        ):
            if key in condition:
                if flag is True:
                    return "applies"
                if flag is False:
                    return "does_not_apply"
                # Flag undetermined — try the corpus, else unknown.
                return "applies" if _any_signal(key, corpus_lower) else "unknown"

        # Austin abolished off-street parking minimums in late 2023, so the
        # San José replacement-parking conditional can never apply here. The
        # Austin checklists don't carry this condition, but guard anyway: if
        # one ever inherits it, silently answering "unknown" would leave a
        # phantom item on the report instead of correctly dropping it.
        if "gc_non_adu" in condition:
            return "does_not_apply"

    # ── NYC-authoritative conditions ──────────────────────────────────────────
    # Same contract as the Austin block: these keys only appear in NYC
    # checklists, nyc_review is the only writer of the flags, and no nyc_* key
    # is a substring of another (pinned by test_no_nyc_condition_key_is_a_substring_of_another).
    if _is_nyc(jurisdiction):
        for key, flag in (
            ("nyc_rdp_identified",                  nyc_rdp_identified),
            ("nyc_plumbing_scope",                  nyc_plumbing_scope),
            ("nyc_electrical_scope",                nyc_electrical_scope),
            ("nyc_asbestos_investigation_required", nyc_asbestos_investigation_required),
            ("nyc_landmark_or_historic",            nyc_landmark_or_historic),
            ("nyc_occupied_during_construction",    nyc_occupied_during_construction),
            ("nyc_coop_or_condo",                   nyc_coop_or_condo),
            ("nyc_co_change",                       nyc_co_change),
            ("nyc_flood_zone",                      nyc_flood_zone),
            ("nyc_ess_present",                     nyc_ess_present),
            ("nyc_cellar_conflict",                 nyc_cellar_conflict),
        ):
            if key in condition:
                if flag is True:
                    return "applies"
                if flag is False:
                    return "does_not_apply"
                return "applies" if _any_signal(key, corpus_lower) else "unknown"

        # City of Yes exempted conversions and ADUs from parking mandates
        # citywide, so San José's replacement-parking conditional can never
        # apply to a NYC garage conversion either. Same guard, different reason:
        # Austin abolished minimums outright, NYC kept them in three transit
        # zones and carved out this use. The outcome coincides; the reasoning
        # must not be copied, because for a NYC *addition* parking may still
        # bind depending on the zone.
        if "gc_non_adu" in condition:
            return "does_not_apply"

    # ── SF-authoritative conditions ───────────────────────────────────────────
    # Same contract as the Austin and NYC blocks: these keys appear only in SF
    # checklists, sf_review is the only writer, and no sf_* key is a substring
    # of another (pinned by test_no_sf_condition_key_is_a_substring_of_another).
    if _is_sf(jurisdiction):
        for key, flag in (
            ("sf_section_311_exposure", sf_section_311_exposure),
            ("sf_historic_resource",    sf_historic_resource),
            ("sf_unit_loss_scope",      sf_unit_loss_scope),
            ("sf_adu_state_program",    sf_adu_state_program),
            ("sf_adu_local_program",    sf_adu_local_program),
            ("sf_agent_filed",          sf_agent_filed),
            ("sf_site_permit_path",     sf_site_permit_path),
        ):
            if key in condition:
                if flag is True:
                    return "applies"
                if flag is False:
                    return "does_not_apply"
                return "applies" if _any_signal(key, corpus_lower) else "unknown"

        # San Francisco abolished parking minimums citywide effective January
        # 2019, so San José's replacement-parking conditional cannot apply to
        # an SF garage conversion. THIRD city, THIRD reason, same outcome —
        # Austin abolished minimums outright, NYC kept three transit zones and
        # carved out this use, SF abolished them a different year under a
        # different ordinance. Do not collapse these into "not San José": the
        # reasoning is what tells you whether a NEW city inherits the answer.
        if "gc_non_adu" in condition:
            return "does_not_apply"

    # ── Type-derived conditions (state-authoritative) ──────────────────────────
    # For solar_storage, the Solar Agent already classifies subtype and storage
    # presence. Trust those over corpus keyword scans.
    if classified_permit_type == "solar_storage":
        if "ground_mount_installation" in condition:
            if solar_subtype == "ground_mount":
                return "applies"
            if solar_subtype in ("rooftop_pv", "combined_pv_ess", "storage_only"):
                return "does_not_apply"
            # Subtype undetermined — fall back to corpus
        if "includes_battery_storage" in condition:
            if solar_includes_storage is True:
                return "applies"
            if solar_subtype in ("rooftop_pv", "ground_mount") and not solar_includes_storage:
                return "does_not_apply"
            # else fall back to corpus

    # For decks, the Decks Agent has already classified subtype + flagged
    # ledger / elevated / stairs / pool_spa / WUI. Those flags are
    # authoritative — they win over corpus heuristics where the corpus
    # signals can cross-match (e.g. "ledger" appearing on a freestanding-
    # deck packet's hardware spec sheet).
    if classified_permit_type == "decks":
        if "deck_attached_to_dwelling" in condition:
            if deck_attached_to_dwelling is True or deck_subtype == "attached_dwelling":
                return "applies"
            if deck_subtype == "freestanding":
                return "does_not_apply"
        if "deck_has_stairs" in condition:
            if deck_has_stairs is True:
                return "applies"
            if deck_has_stairs is False:
                return "does_not_apply"
        # San Francisco names this condition `deck_elevated`; San José names
        # the same question `deck_guards_required`. Only San José's name had a
        # branch, so SF's guard-and-stair item could never resolve either way
        # and fell to the model on every deck packet — including ones whose
        # own section sheet says the deck is under 30 inches and has no
        # stairs. Same rule, because it is the same question: CRC R312.1 wants
        # a guard above 30 inches, and R311.7 wants a handrail on a stair.
        if "deck_elevated" in condition or "deck_guards_required" in condition:
            # Guards required if elevated >30" OR there's a stair flight
            if deck_elevated is True or deck_has_stairs is True:
                return "applies"
            if deck_elevated is False and deck_has_stairs is False:
                return "does_not_apply"
        if "deck_needs_engineering" in condition:
            if deck_needs_engineering is True:
                return "applies"
            if deck_needs_engineering is False:
                return "does_not_apply"
        if "deck_energy_scope" in condition:
            # Title 24 Part 6 describes conditioned space, and an uncovered
            # deck has none. Only a roof deck over conditioned space (an
            # envelope alteration) or permanently installed outdoor lighting
            # (CEC §150.0(k)) puts a deck in Part 6 scope.
            #
            # UNKNOWN rather than does_not_apply when the agent saw neither
            # signal: "Deck / Roof Deck" is one checklist, a set that never
            # says which it is leaves the question genuinely open, and this
            # is the direction where a wrong answer costs a correction rather
            # than an unnecessary document.
            if deck_energy_scope is True:
                return "applies"
            if deck_energy_scope is False:
                return "does_not_apply"
            return "unknown"
        if "deck_wui_zone" in condition:
            if deck_wui_zone is True:
                return "applies"
            # Without an explicit WUI signal the safe outcome is "unknown" —
            # we cannot detect WUI mapping from text alone, and a deck
            # packet outside the WUI shouldn't carry R337 callouts.
            return "unknown"

    # For garage conversions, the Garage Conversion Agent has already
    # detected the conversion use (ADU vs non-ADU habitable space) and the
    # scope flags. Its flags are authoritative — the ADU/non-ADU fork in
    # particular drives opposite requirements (ADU forms vs replacement
    # parking) and must not be decided by loose corpus keywords.
    # NOTE: "gc_non_adu" is checked before "gc_is_adu" only by virtue of
    # being a distinct key — neither is a substring of the other.
    if classified_permit_type == "garage_conversion":
        if "gc_non_adu" in condition:
            if gc_is_adu is True:
                return "does_not_apply"
            if gc_is_adu is False:
                return "applies"
            return "unknown"
        if "gc_is_adu" in condition:
            if gc_is_adu is True:
                return "applies"
            if gc_is_adu is False:
                return "does_not_apply"
            return "unknown"
        if "gc_fire_separation_required" in condition:
            if gc_partial_garage_remains is True or gc_is_adu is True:
                return "applies"
            if gc_partial_garage_remains is False and gc_is_adu is False:
                return "does_not_apply"
            return "unknown"
        if "gc_garage_door_infill_required" in condition:
            # A full garage conversion closes the vehicle opening; a partial
            # conversion that retains usable garage area retains the opening.
            if gc_partial_garage_remains is True:
                return "does_not_apply"
            if gc_partial_garage_remains is False:
                return "applies"
            return "unknown"
        if "gc_has_bedroom" in condition:
            if gc_has_bedroom is True:
                return "applies"
            if gc_has_bedroom is False:
                return "does_not_apply"
            return "unknown"
        if "gc_new_plumbing" in condition:
            if gc_new_plumbing is True:
                return "applies"
            if gc_new_plumbing is False:
                return "does_not_apply"
            return "unknown"
        if "gc_structural_modifications" in condition:
            if gc_structural_modifications is True:
                return "applies"
            if gc_structural_modifications is False:
                return "does_not_apply"
            return "unknown"

    # For electrical panel upgrades, the Electrical Panel Agent has already
    # detected the subtype, ampacity, and scope flags. Its flags are
    # authoritative — the permit-path fork (instant online vs SJePlans)
    # and the load-calc trigger must not be decided by loose corpus
    # keywords ("solar" on an unrelated flyer page, "stucco" in a general
    # notes block). No ep_* key is a substring of another.
    if classified_permit_type == "electrical_panel_upgrade":
        for key, flag in (
            ("ep_load_calc_required",     ep_load_calc_required),
            ("ep_plan_review_required",   ep_plan_review_required),
            ("ep_relocation",             ep_relocation),
            ("ep_ev_charger",             ep_ev_charger),
            ("ep_solar_interplay",        ep_solar_interplay),
            ("ep_exterior_finish_change", ep_exterior_finish_change),
        ):
            if key in condition:
                if flag is True:
                    return "applies"
                if flag is False:
                    return "does_not_apply"
                return "unknown"

    # For additions, the Addition Agent has already classified the subtype
    # and parsed square footage. Its flags are authoritative — the sprinkler
    # trigger in particular is a computed threshold (total > 3,600 sq ft)
    # that loose corpus keywords ("sprinkler" in a general-notes block)
    # would decide wrongly. The agent leaves a flag None when it genuinely
    # couldn't tell, which falls through to the corpus scan below.
    # No add_* key is a substring of another.
    if classified_permit_type == "addition":
        for key, flag in (
            ("add_structural_calcs_required", add_structural_calcs_required),
            ("add_sfhp_required",             add_sfhp_required),
            ("add_sprinklers_triggered",      add_sprinklers_triggered),
            ("add_new_bedroom",               add_new_bedroom),
            ("add_new_plumbing",              add_new_plumbing),
        ):
            if key in condition:
                if flag is True:
                    return "applies"
                if flag is False:
                    return "does_not_apply"
                break  # None → fall through to corpus scan

    # For kitchen/bath remodels, the Kitchen/Bath Agent already scanned the
    # packet for scope flags. A positive flag is authoritative; a None/False
    # flag falls through to the corpus scan (the agent's signal lists and
    # CONDITION_SIGNALS differ slightly, and "unknown" is the safe outcome).
    if classified_permit_type in ("kitchen_remodel", "bathroom_remodel"):
        if "structural_modifications" in condition and kb_structural_change is True:
            return "applies"
        if "kb_fixture_relocation" in condition and kb_fixture_relocation is True:
            return "applies"
        if "kb_window_door_change" in condition and kb_window_door_change is True:
            return "applies"
        if "kb_gas_work" in condition:
            if kb_gas_work is True:
                return "applies"
            # Bathrooms have no gas appliances in scope — without any gas
            # signal, the gas-line diagram simply doesn't apply.
            if kb_subtype == "bathroom" and not _any_signal("kb_gas_work", corpus_lower):
                return "does_not_apply"

    # Directly evaluable from classified permit type
    if condition == "permit_type == 'jadu'":
        return "applies" if classified_permit_type == "jadu" else "does_not_apply"

    if condition == "attached_adu or garage_conversion":
        if classified_permit_type == "garage_conversion":
            return "applies"
        if classified_permit_type == "adu":
            # If adu_agent confirmed detached, fire separation doesn't apply
            if adu_subtype == "detached":
                return "does_not_apply"
            if adu_subtype in ("attached",):
                return "applies"
            # Fall back to corpus signal
            if _any_signal("attached_adu", corpus_lower):
                return "applies"
            return "unknown"
        return "does_not_apply"

    if condition == "detached_new_construction":
        if classified_permit_type in ("adu", "garage_conversion"):
            return "applies" if _any_signal("detached_new_construction", corpus_lower) else "unknown"
        return "does_not_apply"

    # Conditions that require corpus signal
    for key, cond_fragment in [
        ("new_address_needed",              "new_address_needed"),
        ("utility_capacity_required",       "utility_capacity_required"),
        ("hillside_or_soil_review_required","hillside_or_soil_review_required"),
        ("new_construction",               "new_construction"),
        ("structural_modifications",        "structural_modifications"),
        ("mep_scope_required",              "mep_scope_required"),
        # Solar / storage conditions (Phase 7)
        ("includes_battery_storage",        "includes_battery_storage"),
        ("retrofit_existing_roof",          "retrofit_existing_roof"),
        ("ground_mount_installation",       "ground_mount_installation"),
        ("concurrent_reroof",               "concurrent_reroof"),
        ("grid_tied_system",                "grid_tied_system"),
        # Kitchen / bath remodel conditions (Phase 7)
        ("kb_fixture_relocation",           "kb_fixture_relocation"),
        ("kb_window_door_change",           "kb_window_door_change"),
        ("kb_gas_work",                     "kb_gas_work"),
        # Deck conditions (Phase 7) — fallback corpus scan when state-flag
        # short-circuit above didn't fire (i.e. on non-deck permit types
        # that happen to mention these signals)
        ("deck_has_stairs",                 "deck_has_stairs"),
        ("deck_guards_required",            "deck_guards_required"),
        ("deck_attached_to_dwelling",       "deck_attached_to_dwelling"),
        ("deck_needs_engineering",          "deck_needs_engineering"),
        ("deck_wui_zone",                   "deck_wui_zone"),
        # Garage conversion conditions (Phase 7) — fallback corpus scan when
        # the state-flag short-circuit above didn't fire. gc_non_adu and
        # gc_is_adu are listed before the generic keys so their more
        # specific fragments match first.
        ("gc_non_adu",                      "gc_non_adu"),
        ("gc_is_adu",                       "gc_is_adu"),
        ("gc_fire_separation_required",     "gc_fire_separation_required"),
        ("gc_garage_door_infill_required", "gc_garage_door_infill_required"),
        ("gc_has_bedroom",                  "gc_has_bedroom"),
        ("gc_new_plumbing",                 "gc_new_plumbing"),
        ("gc_structural_modifications",     "gc_structural_modifications"),
        # Electrical panel conditions (Phase 7) — fallback corpus scan when
        # the state-flag short-circuit above didn't fire
        ("ep_load_calc_required",           "ep_load_calc_required"),
        ("ep_plan_review_required",         "ep_plan_review_required"),
        ("ep_relocation",                   "ep_relocation"),
        ("ep_ev_charger",                   "ep_ev_charger"),
        ("ep_solar_interplay",              "ep_solar_interplay"),
        ("ep_exterior_finish_change",       "ep_exterior_finish_change"),
        # Addition conditions (Phase 7) — fallback corpus scan when the
        # state-flag short-circuit above didn't fire
        ("add_structural_calcs_required",   "add_structural_calcs_required"),
        ("add_sfhp_required",               "add_sfhp_required"),
        ("add_sprinklers_triggered",        "add_sprinklers_triggered"),
        ("add_new_bedroom",                 "add_new_bedroom"),
        ("add_new_plumbing",                "add_new_plumbing"),
    ]:
        if key in condition:
            return "applies" if _any_signal(key, corpus_lower) else "unknown"

    return "unknown"


# ── corpus builder ────────────────────────────────────────────────────────────

# Per-page cap on text folded into the alias-matching corpus.
#
# This was 800, which silently blinded the checker on large-format architectural
# sheets. A real 22"x34" Austin sheet extracts 4,000-6,000 characters, and the
# things we look for — the impervious-cover legend, the FAR tabulation, the IECC
# envelope table — are laid out in the margins and land *last* in extraction
# order. On a real filed Austin plan set every single occurrence of "impervious",
# "iecc" and "energy" fell beyond 800 chars, so the report claimed a tabulation
# printed on the site plan was missing.
#
# The corpus feeds only deterministic substring matching (match_by_aliases and
# evaluate_condition) — never an LLM prompt — so a larger cap costs memory, not
# tokens. It is still capped rather than unbounded because an alias appearing
# anywhere marks a document present, and a false "present" is worse for this
# product than a false "missing": it tells someone to submit a packet that will
# get returned.
CORPUS_CHARS_PER_PAGE = 6000


def build_corpus(all_pages: list[dict], sheet_index: list[str]) -> str:
    """Build a single lowercase text corpus from all page texts and sheet titles."""
    parts = list(sheet_index)
    for page in all_pages:
        text = page.get("text") or ""
        if page.get("sheet_title"):
            parts.append(page["sheet_title"])
        parts.append(text[:CORPUS_CHARS_PER_PAGE])
    return " ".join(parts).lower()


# ── internal helpers ──────────────────────────────────────────────────────────

def _load_checklist(
    jurisdiction: Optional[str] = None, permit_type: Optional[str] = None
) -> list[dict]:
    """
    Load the checklist YAML for a (jurisdiction, permit_type) and return its
    `documents` list. An unregistered pair falls back to that jurisdiction's
    ADU checklist; a missing jurisdiction falls back to San José.
    """
    path = checklist_path_for(jurisdiction, permit_type)
    if not path.exists():
        raise FileNotFoundError(
            f"Checklist not found for jurisdiction={jurisdiction!r} "
            f"permit_type={permit_type!r}: {path}"
        )
    return yaml.safe_load(path.read_text())["documents"]


def _is_austin(jurisdiction: Optional[str]) -> bool:
    """
    True iff the active jurisdiction is Austin.

    A missing jurisdiction is NOT Austin — legacy reviews written before the
    field existed are San José by definition, so the safe fallback is the
    original behavior.
    """
    return normalize_jurisdiction(jurisdiction) == AUSTIN


def _is_sf(jurisdiction: Optional[str]) -> bool:
    """
    True iff the active jurisdiction is San Francisco.

    Same contract as `_is_austin` and `_is_nyc`: a missing jurisdiction is
    NOT San Francisco, because legacy reviews predate the field and are San
    José by definition. Note this is a legitimate city-named predicate — the
    question genuinely is "is this that city's checklist", not "does this
    city happen to have some rule". See jurisdictions.py for the distinction.
    """
    return normalize_jurisdiction(jurisdiction) == SAN_FRANCISCO


def _is_nyc(jurisdiction: Optional[str]) -> bool:
    """
    True iff the active jurisdiction is New York City.

    Same contract as `_is_austin`: a missing jurisdiction is NOT NYC, because
    legacy reviews predate the field and are San José by definition.
    """
    return normalize_jurisdiction(jurisdiction) == NYC


def _any_signal(condition_key: str, corpus_lower: str) -> bool:
    """
    True iff any signal for `condition_key` appears in the corpus.

    Multi-word phrases use plain substring matching — the spaces in the
    phrase act as implicit word boundaries (e.g. "battery storage" can't
    falsely match anything).

    Single-token signals require regex word-boundary matching. Without
    this, 3-letter tokens cause persistent false positives — e.g.
      "ess"  matches inside  "address" / "access" / "NEMA"
      "nem"  matches inside  "nema" (NEMA 3R is on every solar packet)
    causing the `includes_battery_storage` and `grid_tied_system`
    conditions to falsely fire on PV-only packets.
    """
    signals = CONDITION_SIGNALS.get(condition_key, [])
    for s in signals:
        if " " in s:
            if s in corpus_lower:
                return True
        else:
            if re.search(r"\b" + re.escape(s) + r"\b", corpus_lower):
                return True
    return False
