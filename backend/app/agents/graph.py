"""
PermitPilot LangGraph — main graph definition.

Node execution order:

  Light scan (scan_type="light"):
    ingestion → classification ──→ adu_agent → missing_document → field_validator
      → zoning → risk_scoring → report_generation
               └──→ unsupported_type → report_generation

  Deep scan (scan_type="deep"):
    ingestion → classification ──→ adu_agent → missing_document → field_validator
      → zoning → site_plan → plan_consistency → policy_retrieval → risk_scoring → report_generation
               └──→ unsupported_type → report_generation
"""

from __future__ import annotations

from langgraph.graph import END, StateGraph

from .state import PermitReviewState
from . import ingestion as ingestion_agent
from . import classification as classification_agent
from . import missing_document as missing_document_agent
from . import field_validator as field_validator_agent
from . import report_generation as report_generation_agent
from . import adu_agent as adu_agent_module
from . import solar_agent as solar_agent_module
from . import solar_site_plan as solar_site_plan_agent
from . import kitchen_bath_agent as kitchen_bath_agent_module
from . import kitchen_bath_plan as kitchen_bath_plan_agent
from . import decks_agent as decks_agent_module
from . import decks_plan as decks_plan_agent
from . import garage_conversion_agent as garage_conversion_agent_module
from . import garage_conv_plan as garage_conv_plan_agent
from . import electrical_panel_agent as electrical_panel_agent_module
from . import electrical_panel_plan as electrical_panel_plan_agent
from . import addition_agent as addition_agent_module
from . import addition_plan as addition_plan_agent
from . import austin_review as austin_review_agent
from . import nyc_review as nyc_review_agent
from . import sf_review as sf_review_agent
from . import zoning as zoning_agent
from . import site_plan as site_plan_agent
from . import plan_consistency as plan_consistency_agent
from . import policy_retrieval as policy_retrieval_agent
from . import risk_scoring as risk_scoring_agent
from . import jurisdictions
from . import workflows

# Map of LangGraph node name → callable. New permit-type agents register
# themselves here so build_graph can wire them automatically based on the
# workflow registry. (The shared post-entry validation pipeline lives below
# and is not type-specific yet — Phase 7 may introduce per-type pipelines.)
_WORKFLOW_ENTRY_NODES: dict[str, callable] = {}


def register_workflow_entry(node_name: str, fn) -> None:
    """
    Register a type-specialist agent's node function. Called from this module
    for built-in agents; future agents (e.g. solar_agent) just call this once.
    """
    _WORKFLOW_ENTRY_NODES[node_name] = fn


# ── node functions ────────────────────────────────────────────────────────────

def ingestion_node(state: PermitReviewState) -> dict:
    return ingestion_agent.run(state)


def classification_node(state: PermitReviewState) -> dict:
    return classification_agent.run(state)


def missing_document_node(state: PermitReviewState) -> dict:
    return missing_document_agent.run(state)


def austin_review_node(state: PermitReviewState) -> dict:
    return austin_review_agent.run(state)


def nyc_review_node(state: PermitReviewState) -> dict:
    return nyc_review_agent.run(state)


def sf_review_node(state: PermitReviewState) -> dict:
    return sf_review_agent.run(state)


# Jurisdictions that detour through a cross-cutting review node before the
# shared checklist pass. Keyed by slug so adding a fourth city is a one-line
# change here rather than another `elif` — and so the absence of an entry is
# what makes San José go straight through, rather than a hardcoded branch.
_JURISDICTION_REVIEW_NODES: dict[str, str] = {
    jurisdictions.AUSTIN: "austin_review",
    jurisdictions.NYC: "nyc_review",
    jurisdictions.SAN_FRANCISCO: "sf_review",
}


def route_after_entry(state: PermitReviewState) -> str:
    """
    Conditional edge out of every workflow-entry node.

    Austin packets detour through `austin_review`, which layers on the city's
    cross-cutting review disciplines (tree ordinance, Subchapter F envelope,
    Austin Energy service application, historic threshold). NYC packets detour
    through `nyc_review`, which covers its filing gates (Registered Design
    Professional, Licensed Master Plumber / Electrician, DEP asbestos, LPC,
    Tenant Protection Plan, Appendix G flood). San Francisco packets detour
    through `sf_review`, which covers a surface that is neither a document
    list nor a filing gate but a discretionary clock — Planning Code §311
    notification, Discretionary Review exposure, §317 unit loss, Article
    10/11 historic review and the State-vs-Local ADU fork. San José packets
    go straight to `missing_document` — the path they have always taken,
    unchanged.
    """
    slug = jurisdictions.normalize(state.get("jurisdiction"))
    return _JURISDICTION_REVIEW_NODES.get(slug or "", "missing_document")


def adu_agent_node(state: PermitReviewState) -> dict:
    return adu_agent_module.run(state)


def solar_agent_node(state: PermitReviewState) -> dict:
    return solar_agent_module.run(state)


def kitchen_bath_agent_node(state: PermitReviewState) -> dict:
    return kitchen_bath_agent_module.run(state)


def decks_agent_node(state: PermitReviewState) -> dict:
    return decks_agent_module.run(state)


def garage_conversion_agent_node(state: PermitReviewState) -> dict:
    return garage_conversion_agent_module.run(state)


def electrical_panel_agent_node(state: PermitReviewState) -> dict:
    return electrical_panel_agent_module.run(state)


def addition_agent_node(state: PermitReviewState) -> dict:
    return addition_agent_module.run(state)


# Wire the type-specialist agents into the workflow-entry registry. New
# permit-type agents follow the same pattern (one register call per entry node).
register_workflow_entry("adu_agent", adu_agent_node)
register_workflow_entry("solar_agent", solar_agent_node)
register_workflow_entry("kitchen_bath_agent", kitchen_bath_agent_node)
register_workflow_entry("decks_agent", decks_agent_node)
register_workflow_entry("garage_conversion_agent", garage_conversion_agent_node)
register_workflow_entry("electrical_panel_agent", electrical_panel_agent_node)
register_workflow_entry("addition_agent", addition_agent_node)


def field_validator_node(state: PermitReviewState) -> dict:
    return field_validator_agent.run(state)


def zoning_node(state: PermitReviewState) -> dict:
    return zoning_agent.run(state)


def site_plan_node(state: PermitReviewState) -> dict:
    return site_plan_agent.run(state)


def solar_site_plan_node(state: PermitReviewState) -> dict:
    return solar_site_plan_agent.run(state)


def kitchen_bath_plan_node(state: PermitReviewState) -> dict:
    return kitchen_bath_plan_agent.run(state)


def decks_plan_node(state: PermitReviewState) -> dict:
    return decks_plan_agent.run(state)


def garage_conv_plan_node(state: PermitReviewState) -> dict:
    return garage_conv_plan_agent.run(state)


def electrical_panel_plan_node(state: PermitReviewState) -> dict:
    return electrical_panel_plan_agent.run(state)


def addition_plan_node(state: PermitReviewState) -> dict:
    return addition_plan_agent.run(state)


def plan_consistency_node(state: PermitReviewState) -> dict:
    return plan_consistency_agent.run(state)


def policy_retrieval_node(state: PermitReviewState) -> dict:
    return policy_retrieval_agent.run(state)


def risk_scoring_node(state: PermitReviewState) -> dict:
    return risk_scoring_agent.run(state)


def report_generation_node(state: PermitReviewState) -> dict:
    return report_generation_agent.run(state)


def route_after_zoning(state: PermitReviewState) -> str:
    """
    Route after the zoning node (or its skip).

    Light scans always exit straight to risk_scoring.
    Deep scans dispatch by permit type:
      - solar_storage                      -> solar_site_plan   (solar vision checks)
      - kitchen_remodel / bathroom_remodel -> kitchen_bath_plan (remodel floor-plan vision)
      - decks                              -> decks_plan        (deck framing/detail vision)
      - garage_conversion                  -> garage_conv_plan  (conversion floor-plan vision)
      - electrical_panel_upgrade           -> electrical_panel_plan (service spec/plan vision)
      - addition                           -> addition_plan     (addition plan-set vision)
      - everything else                    -> site_plan         (ADU vision checks)
    """
    if state.get("scan_type") != "deep":
        return "risk_scoring"
    permit_type = state.get("classified_permit_type")
    if permit_type == "solar_storage":
        return "solar_site_plan"
    if permit_type in ("kitchen_remodel", "bathroom_remodel"):
        return "kitchen_bath_plan"
    if permit_type == "decks":
        return "decks_plan"
    if permit_type == "garage_conversion":
        return "garage_conv_plan"
    if permit_type == "electrical_panel_upgrade":
        return "electrical_panel_plan"
    if permit_type == "addition":
        return "addition_plan"
    return "site_plan"


def _stub_node(name: str):
    """Passthrough for not-yet-implemented nodes."""
    def node(state: PermitReviewState) -> dict:
        return {"agent_log": [f"[{name}] stub — not yet implemented"]}
    node.__name__ = name
    return node


def unsupported_type_node(state: PermitReviewState) -> dict:
    """
    Graceful handler for permit types without a registered workflow.
    Writes a single finding so the report can surface a clear message,
    listing the types we currently support.
    """
    permit_type = state.get("classified_permit_type", "unknown")
    jurisdiction = state.get("jurisdiction")
    label = jurisdictions.display_name_for(jurisdiction)
    supported = workflows.supported_permit_types(jurisdiction)

    # Distinguish "we don't do this type anywhere" from "we don't do it HERE".
    # The second case is the interesting one: `jadu` is a real, supported San
    # José type but has no Austin analog, and a user who picked the wrong city
    # needs to be told that rather than being told the type doesn't exist.
    elsewhere = sorted({
        w.jurisdiction for w in workflows.iter_workflow_specs()
        if w.permit_type == permit_type
        and w.jurisdiction != jurisdictions.normalize(jurisdiction)
    })
    if elsewhere:
        other_labels = ", ".join(jurisdictions.display_name_for(j) for j in elsewhere)
        description = (
            f"Permit type '{permit_type}' is not offered in {label}. "
            f"PermitPilot does review it in: {other_labels}. "
            f"In {label} we currently review: {', '.join(supported)}."
        )
    else:
        description = (
            f"Permit type '{permit_type}' is not yet supported. "
            f"In {label}, PermitPilot currently reviews: {', '.join(supported)}."
        )

    return {
        "findings": [{
            "agent": "classification",
            "checklist_id": None,
            "title": f"Unsupported permit type in {label}",
            "description": description,
            "severity": "high",
            "status": "ambiguous",
            "evidence": None,
            "confidence": 1.0,
        }],
        "agent_log": [
            f"[unsupported_type] ({jurisdiction}, {permit_type}) has no handler yet"
        ],
    }


# ── graph definition ──────────────────────────────────────────────────────────

def build_graph() -> StateGraph:
    graph = StateGraph(PermitReviewState)

    # ── ingestion + classification ────────────────────────────────────────────
    graph.add_node("ingestion", ingestion_node)
    graph.add_node("classification", classification_node)
    graph.add_node("unsupported_type", unsupported_type_node)

    # ── workflow-entry nodes (registered via register_workflow_entry) ────────
    # The classification router picks which one to enter based on permit_type.
    # New permit types are wired in by their agent module calling
    # register_workflow_entry() at import time.
    for node_name, node_fn in _WORKFLOW_ENTRY_NODES.items():
        graph.add_node(node_name, node_fn)

    # ── shared validation + scoring pipeline ──────────────────────────────────
    # All workflow-entry nodes feed into this shared sequence.
    graph.add_node("missing_document", missing_document_node)
    graph.add_node("austin_review", austin_review_node)
    graph.add_node("nyc_review", nyc_review_node)
    graph.add_node("sf_review", sf_review_node)
    graph.add_node("field_validator", field_validator_node)
    graph.add_node("zoning", zoning_node)
    graph.add_node("site_plan", site_plan_node)
    graph.add_node("solar_site_plan", solar_site_plan_node)
    graph.add_node("kitchen_bath_plan", kitchen_bath_plan_node)
    graph.add_node("decks_plan", decks_plan_node)
    graph.add_node("garage_conv_plan", garage_conv_plan_node)
    graph.add_node("electrical_panel_plan", electrical_panel_plan_node)
    graph.add_node("addition_plan", addition_plan_node)
    graph.add_node("plan_consistency", plan_consistency_node)
    graph.add_node("policy_retrieval", policy_retrieval_node)
    graph.add_node("risk_scoring", risk_scoring_node)
    graph.add_node("report_generation", report_generation_node)

    # ── edges ──────────────────────────────────────────────────────────────────
    graph.set_entry_point("ingestion")
    graph.add_edge("ingestion", "classification")

    # Conditional routing after classification — edge map is derived from the
    # workflow registry, so adding a new permit type only requires registering
    # the workflow + its entry node.
    graph.add_conditional_edges(
        "classification",
        classification_agent.route_after_classification,
        workflows.route_map(),
    )

    # Every workflow-entry node feeds the shared validation pipeline, via the
    # jurisdiction's cross-cutting review detour when there is one. The edge map
    # is derived from _JURISDICTION_REVIEW_NODES so a node registered there is
    # automatically reachable — a mismatch between the router's return value and
    # this map is a silent dead end, which is exactly the bug worth designing out.
    _review_edge_map = {node: node for node in _JURISDICTION_REVIEW_NODES.values()}
    _review_edge_map["missing_document"] = "missing_document"
    for entry_node in _WORKFLOW_ENTRY_NODES:
        graph.add_conditional_edges(entry_node, route_after_entry, _review_edge_map)
    for review_node in _JURISDICTION_REVIEW_NODES.values():
        graph.add_edge(review_node, "missing_document")

    graph.add_edge("missing_document", "field_validator")
    graph.add_edge("field_validator", "zoning")

    # Light scan exits to risk_scoring; deep dispatches by permit type to
    # either the ADU site_plan agent or the solar_site_plan agent.
    graph.add_conditional_edges(
        "zoning",
        route_after_zoning,
        {
            "risk_scoring":      "risk_scoring",
            "site_plan":         "site_plan",
            "solar_site_plan":   "solar_site_plan",
            "kitchen_bath_plan": "kitchen_bath_plan",
            "decks_plan":        "decks_plan",
            "garage_conv_plan":  "garage_conv_plan",
            "electrical_panel_plan": "electrical_panel_plan",
            "addition_plan":     "addition_plan",
        },
    )

    # Deep-scan ADU path
    graph.add_edge("site_plan", "plan_consistency")
    graph.add_edge("plan_consistency", "policy_retrieval")
    graph.add_edge("policy_retrieval", "risk_scoring")

    # Deep-scan solar path — skips plan_consistency (sheet conventions
    # don't match: PV 1.0/3.0/4.0 vs ADU title/floor/site/elevation).
    # Goes straight from the solar site/roof analysis into the (solar-
    # corpus) policy retrieval.
    graph.add_edge("solar_site_plan", "policy_retrieval")

    # Deep-scan kitchen/bath path — also skips plan_consistency (remodel
    # packets rarely carry the ADU sheet set it cross-checks). Floor-plan
    # vision analysis feeds the kitchen/bath policy corpus retrieval.
    graph.add_edge("kitchen_bath_plan", "policy_retrieval")

    # Deep-scan decks path — also skips plan_consistency (deck sheet
    # conventions don't match the ADU title/floor/site/elevation cross-
    # check). Deck framing / detail / foundation vision analysis feeds
    # the decks policy corpus retrieval. Unlike kitchen/bath and rooftop
    # solar, zoning runs upstream because decks DO change setbacks +
    # lot-coverage compliance.
    graph.add_edge("decks_plan", "policy_retrieval")

    # Deep-scan garage-conversion path — also skips plan_consistency
    # (conversion packets are small plan sets, not the ADU sheet suite it
    # cross-checks). Conversion floor-plan vision analysis feeds the
    # garage-conversion policy corpus retrieval. Zoning runs upstream
    # because non-ADU conversions trigger replacement-parking review.
    graph.add_edge("garage_conv_plan", "policy_retrieval")

    # Deep-scan electrical-panel path — also skips plan_consistency (panel
    # packets are an equipment spec + one-line, not the ADU sheet suite it
    # cross-checks). Service spec/plan vision analysis feeds the
    # electrical-panel policy corpus retrieval. Zoning is skipped upstream
    # (registry) — service equipment changes nothing on the lot.
    graph.add_edge("electrical_panel_plan", "policy_retrieval")

    # Deep-scan addition path — also skips plan_consistency (the ADU
    # cross-check's sheet conventions don't map onto addition sets; the
    # addition_plan agent covers existing/proposed + structural elements
    # directly). Zoning runs upstream because additions change setbacks,
    # lot coverage, height, and FAR.
    graph.add_edge("addition_plan", "policy_retrieval")

    # Both paths converge here
    graph.add_edge("risk_scoring", "report_generation")
    graph.add_edge("report_generation", END)

    # Unsupported type goes straight to report with the single finding
    graph.add_edge("unsupported_type", "report_generation")

    return graph


# Compiled graph — import this in API handlers and workers
compiled_graph = build_graph().compile()
