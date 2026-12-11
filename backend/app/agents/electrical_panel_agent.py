"""
Electrical Panel Upgrade Agent — Phase 7

San José residential electrical panel / service upgrade orchestrator. Runs
after Permit Classification when `classified_permit_type ==
"electrical_panel_upgrade"`, before the validation pipeline
(Missing Document → Field Validator).

The permit-path fork drives everything downstream: a like-for-like
replacement or ampacity upgrade in the same location is an INSTANT ONLINE
permit at SJPermits.org ("Service Change/Survey up to 400 Amps", no plans
required), while a relocation, exterior finish alteration, service over
400A, or undergrounding escalates to SJePlans plan review with a
single-line diagram + site plan.

Responsibilities:
  1. Subtype detection — relocation | service_upgrade | subpanel |
     like_for_like | unknown, plus the proposed service ampacity.
  2. Scope flags — ep_relocation, ep_ev_charger, ep_solar_interplay,
     ep_exterior_finish_change, ep_load_calc_required,
     ep_plan_review_required. Written to state so Missing Document's
     `evaluate_condition` trusts them over raw corpus keyword scans.
  3. High-rejection signal scans:
       - plan-review trigger present (relocation / exterior finish /
         >400A / undergrounding) — path escalation notice
       - EV charger driving the upgrade with no load-calc language
       - interior panel replaced with no outdoor emergency-disconnect
         language (CEC 230.85 — the most-missed 2023-cycle item)
       - solar backfeed present with no 705.12 / 120%-rule language
       - relocation without PG&E new-meter-location approval language

Writes state fields:
    ep_subtype, ep_new_service_amps, ep_relocation, ep_ev_charger,
    ep_solar_interplay, ep_exterior_finish_change, ep_load_calc_required,
    ep_plan_review_required
"""

from __future__ import annotations

import re
from typing import Any, Optional

from .code_vocabulary import translate_findings
from .jurisdictions import uses_sj_permit_process, utility_is_pge
from .state import Finding, PermitReviewState
from .tools.checklist_tools import CORPUS_CHARS_PER_PAGE


# ── subtype signals ───────────────────────────────────────────────────────────

_RELOCATION_SIGNALS = [
    r"relocat(?:e|ed|ing|ion)",
    r"move\s+(?:the\s+)?(?:panel|service|meter)",
    r"new\s+(?:panel|service|meter)\s+location",
    r"proposed\s+(?:panel|service|meter)\s+location",
]

_SERVICE_UPGRADE_SIGNALS = [
    r"service\s+upgrade",
    r"panel\s+upgrade",
    r"upgrade[^.\n]{0,40}?\d{2,3}\s*[\-]?\s*amp",
    r"\d{2,3}\s*[\-]?\s*amp[^.\n]{0,30}?\bto\s+(?:a\s+)?\d{2,3}\s*[\-]?\s*amp",
    r"ampacity\s+increase",
    r"increase\s+(?:the\s+)?service",
    r"service\s+change",
]

_SUBPANEL_SIGNALS = [
    r"sub[\s\-]?panel",
    r"sub[\s\-]?feed",
    r"feeder\s+to\s+(?:garage|adu|detached|workshop)",
]

_LIKE_FOR_LIKE_SIGNALS = [
    r"like[\s\-]for[\s\-]like",
    r"in[\s\-]kind\s+replacement",
    r"replace(?:ment)?\s+in\s+kind",
    r"same\s+location",
    r"panel\s+replacement",
    r"replace\s+(?:the\s+)?(?:main\s+)?panel",
]

# ── scope-flag signals ────────────────────────────────────────────────────────

_UNDERGROUND_SIGNALS = [
    r"underground(?:ing)?\s+(?:the\s+)?(?:service|conductors?|lateral)",
    r"service\s+lateral",
    r"overhead\s+to\s+underground",
]

_EV_SIGNALS = [
    r"\bev\b",
    r"\bevse\b",
    r"electric\s+vehicle",
    r"car\s+charger",
    r"charging\s+station",
    r"level\s*2\s+charger",
    r"wall\s+connector",
    r"625\.4",
]

_SOLAR_SIGNALS = [
    r"\bsolar\b",
    r"photovoltaic",
    r"\bpv\b",
    r"backfe[e]?d",
    r"705\.12",
    r"energy\s+storage",
    r"battery\s+storage",
    r"powerwall",
]

_EXTERIOR_FINISH_SIGNALS = [
    r"stucco\s+(?:patch|repair)",
    r"\bstucco\b",
    r"semi[\s\-]?flush",
    r"recessed\s+panel",
    r"flush[\s\-]?mount(?:ed)?",
    r"water[\s\-]?resistive\s+barrier",
    r"weather\s+barrier",
    r"\bwrb\b",
    r"siding\s+repair",
    r"r703",
]

_ADDED_LOAD_SIGNALS = [
    r"accessory\s+dwelling",
    r"\badu\b",
    r"heat\s+pump",
    r"induction\s+(?:range|cooktop)",
    r"electrification",
    r"electric\s+(?:range|dryer|water\s+heater)",
    r"hot\s+tub",
    r"\bspa\b",
    r"new\s+circuit",
    r"added?\s+load",
    r"additional\s+load",
]

# ── high-rejection signal scans ───────────────────────────────────────────────

_LOAD_CALC_SIGNALS = [
    r"load\s+calc",
    r"220\.8[37]",
    r"demand\s+calc",
    r"service\s+load",
    r"connected\s+load",
]

_EMERGENCY_DISCONNECT_SIGNALS = [
    r"emergency\s+disconnect",
    r"230\.85",
    r"outdoor\s+disconnect",
    r"meter[\s\-]?main",
]

_INTERIOR_PANEL_SIGNALS = [
    r"interior\s+panel",
    r"garage\s+panel",
    r"panel\s+(?:in|inside)\s+(?:the\s+)?(?:garage|house|hallway|closet|laundry)",
    r"panel\s+located\s+in(?:side)?\b",
]

_BACKFEED_DOC_SIGNALS = [
    r"705\.12",
    r"120\s*%",
    r"120\s+percent",
    r"\bbusbar\b",
    r"backfed\s+breaker",
]

_PGE_APPROVAL_SIGNALS = [
    r"pg\s*&\s*e",
    r"\bpge\b",
    r"your\s+projects",
    r"meter\s+release",
    r"greenbook",
    r"utility\s+(?:application|approval)",
]

# Standard residential service sizes — used to filter the amp regex so we
# don't mistake breaker or conductor callouts (15/20/30/50) for the service.
_SERVICE_AMP_SIZES = {100, 125, 150, 175, 200, 225, 320, 400, 600}

# Matches "200 amp", "200-amp", "200A", "400a" — drawings usually use the bare
# "A" suffix. False positives are filtered by _SERVICE_AMP_SIZES downstream.
_AMP_RE = re.compile(r"\b(\d{2,3})\s*[\-]?\s*a(?:mps?|mperes?)?\b")


# ── node entry point ──────────────────────────────────────────────────────────

def run(state: PermitReviewState) -> dict[str, Any]:
    log: list[str] = []
    findings: list[Finding] = []

    log.append("[electrical_panel_agent] starting")

    all_pages = state.get("all_pages", [])
    corpus = _build_corpus(all_pages, state)

    # ── 1. Subtype + ampacity detection ───────────────────────────────────────
    relocation = _any_signal(corpus, _RELOCATION_SIGNALS)
    amp_sizes = _parse_service_amps(corpus)
    new_amps = max(amp_sizes) if amp_sizes else None
    # Two distinct standard service sizes in one packet ("100 amp panel …
    # 200 amp service") is itself an ampacity-upgrade signal.
    service_upgrade = _any_signal(corpus, _SERVICE_UPGRADE_SIGNALS) or len(amp_sizes) >= 2
    subpanel = _any_signal(corpus, _SUBPANEL_SIGNALS)
    like_for_like = _any_signal(corpus, _LIKE_FOR_LIKE_SIGNALS)

    if relocation:
        subtype = "relocation"
    elif service_upgrade:
        subtype = "service_upgrade"
    elif subpanel:
        subtype = "subpanel"
    elif like_for_like:
        subtype = "like_for_like"
    else:
        subtype = "unknown"

    log.append(
        f"[electrical_panel_agent] subtype={subtype} amps={new_amps} "
        f"(relocation={relocation}, upgrade={service_upgrade}, "
        f"subpanel={subpanel}, like_for_like={like_for_like})"
    )

    # ── 2. Scope flags ────────────────────────────────────────────────────────
    ev_charger = _any_signal(corpus, _EV_SIGNALS)
    solar_interplay = _any_signal(corpus, _SOLAR_SIGNALS)
    exterior_finish = _any_signal(corpus, _EXTERIOR_FINISH_SIGNALS)
    undergrounding = _any_signal(corpus, _UNDERGROUND_SIGNALS)
    added_load = ev_charger or _any_signal(corpus, _ADDED_LOAD_SIGNALS)

    load_calc_required = added_load
    plan_review_required = (
        relocation
        or exterior_finish
        or undergrounding
        or (new_amps is not None and new_amps > 400)
    )

    log.append(
        f"[electrical_panel_agent] flags — ev={ev_charger}, "
        f"solar={solar_interplay}, exterior_finish={exterior_finish}, "
        f"underground={undergrounding}, load_calc={load_calc_required}, "
        f"plan_review={plan_review_required}"
    )

    # ── 3. Identification finding ─────────────────────────────────────────────
    findings.append(Finding(
        agent="electrical_panel_agent",
        checklist_id=None,
        title=f"Project type identified: {_subtype_label(subtype, new_amps)}",
        description=(
            "This packet was classified as an electrical panel / service "
            "upgrade. Downstream checks (permit path, load calculation, "
            "PG&E coordination, CEC 230.85 disconnect) are scoped to the "
            "detected project scope."
        ),
        severity="low",
        status="present",
        evidence=None,
        confidence=0.8 if subtype != "unknown" else 0.5,
    ))

    # ── 4. Permit-path fork ───────────────────────────────────────────────────
    # SAN JOSÉ ONLY. This fork routes between SJPermits.org's instant online
    # permit and SJePlans plan review. Austin splits on which SIDE OF THE METER
    # the work is on instead — utility side is an 'Upgrade' EP requiring an
    # ESPA, customer side is a 'Repair' EP — which austin_review covers.
    if not uses_sj_permit_process(state.get("jurisdiction")):
        log.append(
            "[electrical_panel_agent] not San José’s permit process — "
            "SJPermits/SJePlans routing fork suppressed"
        )
    elif plan_review_required:
        reasons = []
        if relocation:
            reasons.append("panel/service relocation")
        if exterior_finish:
            reasons.append("exterior finish alteration")
        if undergrounding:
            reasons.append("overhead-to-underground conversion")
        if new_amps is not None and new_amps > 400:
            reasons.append(f"service over 400A ({new_amps}A)")
        findings.append(Finding(
            agent="electrical_panel_agent",
            checklist_id=None,
            title="Plan review required — not eligible for instant online permit",
            description=(
                "This project triggers SJePlans plan review: "
                + ", ".join(reasons) + ". "
                "The instant online \"Service Change/Survey up to 400 Amps\" "
                "permit at SJPermits.org only covers like-for-like "
                "replacements in the same location. Plan-review submittals "
                "need a single-line diagram, site plan, and equipment "
                "specifications."
            ),
            severity="medium",
            status="present",
            evidence=None,
            confidence=0.75,
        ))
    elif subtype in ("like_for_like", "service_upgrade"):
        findings.append(Finding(
            agent="electrical_panel_agent",
            checklist_id=None,
            title="Eligible for instant online permit (SJPermits.org)",
            description=(
                "A like-for-like replacement or ampacity upgrade in the same "
                "location qualifies for the instant online \"Service "
                "Change/Survey up to 400 Amps\" permit — no plans required. "
                "An ampacity increase alone does not force plan review."
            ),
            severity="low",
            status="present",
            evidence=None,
            confidence=0.7,
        ))

    # ── 5. EV-driven upgrade without a load calculation ───────────────────────
    if ev_charger and not _any_signal(corpus, _LOAD_CALC_SIGNALS):
        findings.append(Finding(
            agent="electrical_panel_agent",
            checklist_id=None,
            title="EV charger scope without load-calculation language",
            description=(
                "The packet references an EV charger, but no load "
                "calculation (CEC 220.83 / 220.87) language was detected. "
                "San José requires the calc for EVSE permits when the "
                "existing panel is 125A or smaller, and inspectors may "
                "demand it on any upgrade adding load — include the "
                "connected-load table and the code section used."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.7,
        ))

    # ── 6. Interior panel without outdoor emergency disconnect ───────────────
    if (_any_signal(corpus, _INTERIOR_PANEL_SIGNALS)
            and not _any_signal(corpus, _EMERGENCY_DISCONNECT_SIGNALS)):
        findings.append(Finding(
            agent="electrical_panel_agent",
            checklist_id=None,
            title="Outdoor emergency disconnect (CEC 230.85) not addressed",
            description=(
                "The packet indicates an interior (e.g. garage) panel, but "
                "no outdoor emergency-disconnect language was detected. "
                "CEC 230.85 requires an outdoor, readily accessible "
                "emergency disconnect with the required marking whenever "
                "dwelling service equipment is replaced — for interior "
                "panels this usually means a meter-main combo or disconnect "
                "enclosure at the meter. This is the most-missed 2023-cycle "
                "item on panel-swap inspections."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.65,
        ))

    # ── 7. Solar backfeed without interconnection check ──────────────────────
    if solar_interplay and not _any_signal(corpus, _BACKFEED_DOC_SIGNALS):
        findings.append(Finding(
            agent="electrical_panel_agent",
            checklist_id=None,
            title="Solar backfeed present — 120% busbar check not shown",
            description=(
                "The packet references solar PV or storage, but no CEC "
                "705.12 / 120%-rule language was detected. Replacing a "
                "panel under an existing PV interconnection requires "
                "re-verifying that the main breaker plus the backfed PV "
                "breaker stay within 120% of the busbar rating — show the "
                "busbar rating, main breaker size, and PV breaker size."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.65,
        ))

    # ── 8. Relocation without PG&E approval language ─────────────────────────
    # SAN JOSÉ ONLY. PG&E is an investor-owned utility whose approval runs
    # beside the permit. Austin Energy is a city department whose review sits
    # inside it, via the ESPA — a different form and a different process,
    # covered by austin_review.
    if (utility_is_pge(state.get("jurisdiction"))
            and relocation
            and not _any_signal(corpus, _PGE_APPROVAL_SIGNALS)):
        findings.append(Finding(
            agent="electrical_panel_agent",
            checklist_id=None,
            title="Service relocation without PG&E coordination language",
            description=(
                "The packet describes relocating the panel or service, but "
                "no PG&E language (Your Projects application, meter "
                "release, Greenbook) was detected. PG&E must approve the "
                "new meter location before the city will finalize, and the "
                "meter center must land 48\"–75\" above grade per the "
                "Greenbook — relocations without utility sign-off stall at "
                "meter release."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.7,
        ))

    log.append(
        f"[electrical_panel_agent] complete — subtype={subtype}, "
        f"{len(findings)} findings"
    )

    return {
        "ep_subtype": subtype,
        "ep_new_service_amps": new_amps,
        "ep_relocation": relocation,
        "ep_ev_charger": ev_charger,
        "ep_solar_interplay": solar_interplay,
        "ep_exterior_finish_change": exterior_finish,
        "ep_load_calc_required": load_calc_required,
        "ep_plan_review_required": plan_review_required,
        "findings": translate_findings(findings, state.get("jurisdiction")),
        "agent_log": log,
    }


# ── helpers ───────────────────────────────────────────────────────────────────

#: How much of each page the flag scan reads.
#:
#: Was 400, hardcoded here and in six sibling agents. These agents derive the
#: flags that `evaluate_condition` treats as AUTHORITATIVE — they deliberately
#: override the corpus keyword scan, on the grounds that an agent that has
#: actually read the packet beats a loose substring match. They were reading
#: 400 characters per page against the shared corpus's 6,000, so the
#: authoritative source was fifteen times blinder than the fallback it
#: outranks, and a page's title block alone spends 135 of those characters.
#:
#: Found by grading a San José garage conversion against a known answer key:
#: the packet said "raised sleeper floor over existing slab", which is the
#: trigger for structural details, and it sits past the 400th character of its
#: page. The flag came back False, the condition resolved to does_not_apply,
#: and `structural_calcs` was dropped from the report — not reported missing,
#: not reported present, simply absent. A silently dropped requirement is the
#: worst of the three outcomes, because nothing on the page invites a second
#: look.
_PAGE_TEXT_CHARS = CORPUS_CHARS_PER_PAGE

def _build_corpus(all_pages: list[dict], state: PermitReviewState) -> str:
    page_text = " ".join((p.get("text") or "")[:_PAGE_TEXT_CHARS] for p in all_pages)
    sheet_text = " ".join(state.get("sheet_index", []))
    return (page_text + " " + sheet_text).lower()


def _any_signal(corpus: str, patterns: list[str]) -> bool:
    return any(re.search(pat, corpus) for pat in patterns)


def _parse_service_amps(corpus: str) -> set[int]:
    """
    Distinct standard service sizes mentioned in the packet. The proposed
    service is almost always the biggest figure ("100A to 200A upgrade" →
    {100, 200}); non-service sizes (15/20/30/50 branch breakers) are
    filtered out by the standard-size whitelist.
    """
    return {
        int(m.group(1)) for m in _AMP_RE.finditer(corpus)
        if int(m.group(1)) in _SERVICE_AMP_SIZES
    }


def _subtype_label(subtype: str, amps: Optional[int]) -> str:
    amp_str = f" ({amps}A service)" if amps else ""
    return {
        "relocation":      f"Panel / service relocation{amp_str}",
        "service_upgrade": f"Service ampacity upgrade{amp_str}",
        "subpanel":        f"Subpanel addition{amp_str}",
        "like_for_like":   f"Like-for-like panel replacement{amp_str}",
        "unknown":         f"Electrical panel work (scope undetermined){amp_str}",
    }.get(subtype, "Electrical panel upgrade")
