"""
Which city's rules a builder project runs under.

The problem this exists to stop
-------------------------------
`triggers.py` and `envelope.py` were written for Austin and contained no
reference to a jurisdiction at all. `build_slots()` DID read the right
checklist per city, so the document list changed correctly — which made the
gap invisible, because the visible half looked right. Creating the same
project in four cities produced:

    austin           slots=16  triggers=11
    san_jose         slots=17  triggers=11   <- Austin Energy, Austin Water
    san_francisco    slots=14  triggers=11   <- Austin Energy, Austin Water
    nyc              slots=16  triggers=11   <- Austin Energy, Austin Water

A San José homeowner would be told to file an Austin Energy Building Service
Planning Application. The only reason this never shipped is that the frontend
hardcodes `create('austin', 'addition')`, so nothing else was ever constructed.

Why a registry rather than a default
------------------------------------
The obvious shape is `RULES.get(jurisdiction, AUSTIN)`. That is the shape that
already burned this codebase twice — the outreach campaign default that sent
twenty Austin builders Title 24 guides for a code Texas has never adopted, and
the synthesis prompt that named San José on Austin packets. A default is the
right shape for a preference and the wrong shape for a fact.

So an unregistered jurisdiction raises. A city with no rules written yet must
fail where the mistake is (creating the project) rather than silently produce
Austin's answers wearing that city's name. `supported_jurisdictions()` is what
callers use to offer only what actually exists.

The same mistake, one axis over
-------------------------------
The city axis is now gated. The PERMIT TYPE axis had the identical hole, and it
hid in the identical way. `checklist_path_for()` falls back to that city's ADU
checklist for any unregistered pair — deliberate and correct in the scanner,
where the workflow registry gates the call site, and unguarded in the builder,
which reuses the helper without that gate. So every pair "worked":

    nyc / interior_remodel   -> nyc/adu_checklist.yaml
    austin / pool_deck       -> austin/adu_checklist.yaml

`nyc/interior_remodel` is a variant in the conversation matrix. It had been
building an ADU document list for a Staten Island kitchen job for as long as it
has existed, and the matrix passed the whole time, because the matrix grades
facts and reviews rather than the slot list. The packet demanded an ADU Zoning
Eligibility Statement and a Basement vs. Cellar Determination, and never asked
for the Home Improvement Contractor licence a NYC remodel actually needs.

Then there is a second, subtler reason a pair can be wrong even WITH a real
checklist: `permit_type` reaches `build_slots()` and nothing else.
`evaluate_triggers()` and `compute_envelope()` never receive it, so every permit
type in a city gets that city's whole review queue. For an Austin bathroom
remodel adding zero square feet, the builder says:

    triggered  austin_energy  "An addition modifies the exterior ..."
    triggered  austin_water   "Tap review runs on every addition ..."
    triggered  zoning         "Every addition changes gross floor area ..."

Three reviews asserted as required, on reasoning about an addition, for a job
that adds nothing. It is the same failure as the Austin-prose leak across
cities, rotated onto the permit-type axis, and it is invisible for the same
reason as last time: the slot count DOES change (16 -> 12), so the visible half
looks right.

Which types are safe is therefore a per-city question about whether that city's
review prose is true for that scope, not a global one. San Francisco and New
York resolve a zero-area job correctly and word their reviews neutrally
("Every residential building permit is routed to Planning"); Austin does not.
So each rules module declares its own scope with `register_permit_types`, and
`builder_permit_types()` intersects that declaration with the pairs that have a
real checklist. Two independent facts that have to agree — a check, not a
fallback.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

#: Canonical slugs, mirrored from app/agents/jurisdictions.py.
KNOWN_SLUGS = frozenset({"austin", "san_jose", "nyc", "san_francisco"})

#: Cities the builder is OFFERED in, as distinct from the ones it has rules for.
#:
#: Two different questions that have been one variable up to now. "Do we have
#: correct rules for this city" is answered by the registries below and is a
#: property of the code. "Do we put this city in front of a paying homeowner
#: yet" is a judgement about how much of that city has been exercised end to
#: end, and for launch the answer is Austin and New York — the two whose
#: conversation matrices, checklists and reviews have been driven through by a
#: tester repeatedly. San Francisco and San José keep their rules, their
#: registrations and their place in every cross-city test; they are simply not
#: on the menu.
#:
#: Deliberately not read from the environment. The two nearest precedents in
#: this codebase for a behaviour flag — `dev_mode` derived from an empty Stripe
#: key, Haiku assist derived from the presence of an API key — are both silent,
#: and both cost an afternoon of "why is it not doing the thing". A frozenset
#: with a name is greppable, testable, and one line to widen.
LAUNCH_JURISDICTIONS = frozenset({"austin", "nyc"})


class UnsupportedJurisdiction(ValueError):
    """
    Raised when a project asks for a city the builder has no rules for.

    Deliberately not a subclass of anything the API swallows. A 500 here is
    correct and recoverable; a packet built from another city's code is
    neither, because nothing downstream can tell it is wrong.
    """

    def __init__(self, jurisdiction: str, what: str) -> None:
        known = ", ".join(sorted(supported_jurisdictions(what))) or "none"
        super().__init__(
            f"The permit builder has no {what} rules for {jurisdiction!r}. "
            f"Registered: {known}. Add a rules module and register it in "
            f"app/builder/jurisdictions.py — do NOT fall back to another "
            f"city's code."
        )
        self.jurisdiction = jurisdiction


class UnsupportedPermitType(ValueError):
    """
    Raised when a city is supported but this permit type is not offered in it.

    Separate from `UnsupportedJurisdiction` because the caller's remedy is
    different — the city is fine and a different permit type will work — and
    because the API answers them with different status codes.
    """

    def __init__(self, jurisdiction: str, permit_type: str) -> None:
        offered = ", ".join(builder_permit_types(jurisdiction)) or "none"
        super().__init__(
            f"The permit builder does not offer {permit_type!r} in "
            f"{jurisdiction!r}. Offered there: {offered}. Falling back to "
            f"another permit type's checklist would build the wrong document "
            f"list under the right city's name."
        )
        self.jurisdiction = jurisdiction
        self.permit_type = permit_type


class NotYetLaunched(UnsupportedJurisdiction):
    """
    Raised when a city has correct rules but is not on the menu yet.

    A subclass of `UnsupportedJurisdiction` so that every caller which already
    refuses an unserviceable city refuses this one the same way — the API's
    create route turns both into the same 400. It is a separate class because
    the two are not the same fact and a reader deserves to be told which one
    they hit: one means "nobody wrote this city's code", the other means "we
    wrote it and are holding it back".
    """

    def __init__(self, jurisdiction: str) -> None:
        offered = ", ".join(sorted(offered_jurisdictions())) or "none"
        ValueError.__init__(
            self,
            f"The permit builder is not open in {jurisdiction!r} yet. "
            f"Currently offered: {offered}."
        )
        self.jurisdiction = jurisdiction


@dataclass(frozen=True)
class EnvelopeRules:
    """
    The zoning arithmetic that varies between cities.

    Only the NUMBERS and their citation live here. The arithmetic itself —
    which checks exist, how headroom is reported, how an unknown is carried —
    is shared, because a homeowner comparing two cities should get the same
    shape of answer with different limits in it.

    `far_by_units` is a mapping rather than a single ratio because every city
    in scope changes the allowance when a lot goes multi-unit, and reading a
    one-unit number for a two-unit project is precisely the Subchapter F
    mistake that BOA case C15-2026-0005 corrected.
    """

    #: Human name for the controlling rule, used in prose the user reads.
    basis: str
    #: Citation for `basis`, so a number on screen can be traced to a code.
    citation: str
    far_by_units: dict[int, float]
    building_coverage: Optional[float]
    impervious_cover: Optional[float]
    #: Floor under the FAR allowance, where the city grants one.
    min_gfa_allowance_sqft: Optional[float] = None
    #: Total conditioned area at which a fire review attaches, if any.
    fire_review_sqft_threshold: Optional[float] = None
    #: Most units this ruleset can describe. Above it, the answer is "ask".
    max_units: int = 3

    def far_for(self, unit_count: int) -> Optional[float]:
        """The FAR ratio for this unit count, or None when out of range."""
        return self.far_by_units.get(int(unit_count or 1))


#: jurisdiction -> EnvelopeRules. Populated by `register_envelope`.
_ENVELOPE: dict[str, EnvelopeRules] = {}

#: jurisdiction -> callable(facts, today) -> tuple[ReviewTrigger, ...]
_TRIGGERS: dict[str, Callable] = {}

#: jurisdiction -> permit types this city's reviews are honestly written for.
_PERMIT_TYPES: dict[str, tuple[str, ...]] = {}

#: jurisdiction -> one sourced sentence about what an incomplete packet costs.
_INTAKE_NOTES: dict[str, str] = {}


def register_envelope(jurisdiction: str, rules: EnvelopeRules) -> None:
    _require_known(jurisdiction)
    _ENVELOPE[jurisdiction] = rules


def register_triggers(jurisdiction: str, evaluator: Callable) -> None:
    _require_known(jurisdiction)
    _TRIGGERS[jurisdiction] = evaluator


def register_permit_types(jurisdiction: str, permit_types: tuple[str, ...]) -> None:
    """
    Declare the permit types this city's reviews and envelope actually describe.

    This is a claim about PROSE, not about files. A pair with a perfectly good
    checklist still does not belong here if the city's review reasons would be
    false for it — an Austin bathroom remodel told "every addition changes gross
    floor area" is worse than one told nothing, because the user cannot tell a
    fabricated requirement from a real one.

    Declaring a type does not by itself make it offerable; it has to have a real
    checklist too. See `builder_permit_types`.
    """
    _require_known(jurisdiction)
    _PERMIT_TYPES[jurisdiction] = tuple(permit_types)


#: Modules whose import registers rules. Import order must not decide whether
#: a city is supported.
_RULE_MODULES = ("envelope", "triggers", "rules")
_loaded = False


def _ensure_loaded() -> None:
    """
    Import every rules module once, so registration cannot depend on luck.

    Registration by import side effect is convenient and quietly conditional:
    `supported_jurisdictions()` returned an empty set the first time it was
    called from a caller that had imported triggers but not envelope, which
    reads as "this city is unsupported" rather than "nobody imported the
    file". Pulling the imports in here makes the answer the same no matter
    who asks first.
    """
    global _loaded
    if _loaded:
        return
    _loaded = True  # set first: a partial import must not retry forever
    import importlib

    for name in _RULE_MODULES:
        importlib.import_module(f".{name}", __package__)


def envelope_rules(jurisdiction: str) -> EnvelopeRules:
    _ensure_loaded()
    try:
        return _ENVELOPE[jurisdiction]
    except KeyError:
        raise UnsupportedJurisdiction(jurisdiction, "zoning envelope") from None


def trigger_evaluator(jurisdiction: str) -> Callable:
    _ensure_loaded()
    try:
        return _TRIGGERS[jurisdiction]
    except KeyError:
        raise UnsupportedJurisdiction(jurisdiction, "review trigger") from None


def supported_jurisdictions(what: str = "both") -> frozenset[str]:
    """
    Cities the builder can actually serve.

    "both" is the honest answer for the UI: a city with reviews but no envelope
    would produce a project that cannot report whether it fits, which is not a
    product, so it is not offered.
    """
    _ensure_loaded()
    if what == "zoning envelope":
        return frozenset(_ENVELOPE)
    if what == "review trigger":
        return frozenset(_TRIGGERS)
    return frozenset(_ENVELOPE) & frozenset(_TRIGGERS)


def offered_jurisdictions() -> frozenset[str]:
    """
    Cities a homeowner can actually start a project in today.

    `supported_jurisdictions()` intersected with `LAUNCH_JURISDICTIONS`, and an
    intersection rather than the constant on its own: holding a city back must
    never be able to ADD one. If San Francisco's triggers stopped registering
    tomorrow, widening the launch list would not resurrect it.
    """
    return supported_jurisdictions() & LAUNCH_JURISDICTIONS


def require_offered_pair(jurisdiction: str, permit_type: str) -> None:
    """
    Raise unless this pair is both serviceable and open for business.

    Deliberately separate from `require_supported_pair`, which stays a
    statement about the RULES. Every cross-city test in the suite sweeps
    `supported_jurisdictions()` — the leak sweeps, the opening-message check,
    the handoff check — and folding launch scope into that gate would quietly
    stop testing San Francisco and San José on the day we stopped offering
    them, which is the day their coverage matters most.

    So the product gate lives at the product boundary (the create route) and
    the rules gate lives under it, and both read one constant.
    """
    require_supported_pair(jurisdiction, permit_type)
    if jurisdiction not in LAUNCH_JURISDICTIONS:
        raise NotYetLaunched(jurisdiction)


def register_intake_note(jurisdiction: str, note: str) -> None:
    """
    Declare what this city does with an incomplete submittal.

    Optional, and absent by default, because it is a claim about a specific
    city's process that has to be sourced before it can be shown. The packet
    panel asserted "Austin rejects partial submittals at intake rather than
    correcting them in review" on every project in every city — true, sourced
    in Austin's checklist header, and an invented process fact everywhere else.

    A city with nothing registered here shows no sentence rather than a
    generic one. Same rule as a missing envelope limit: no rule, no claim.
    """
    _require_known(jurisdiction)
    _INTAKE_NOTES[jurisdiction] = note


def intake_note(jurisdiction: str) -> Optional[str]:
    """The sourced intake sentence for this city, or None if none is written."""
    _ensure_loaded()
    return _INTAKE_NOTES.get(jurisdiction)


def _has_own_checklist(jurisdiction: str, permit_type: str) -> bool:
    """
    True when this pair resolves to a checklist of its OWN.

    Imported here rather than at module scope: `app.agents.workflows` is a
    heavy import and this module is imported by every rules module, which the
    workflow registry has no business pulling in.
    """
    from ..agents.workflows import get_workflow

    return get_workflow(jurisdiction, permit_type) is not None


def builder_permit_types(jurisdiction: str) -> tuple[str, ...]:
    """
    Permit types the builder can honestly serve in this city, sorted.

    The intersection of two independent statements: what the city's rules
    module claims its reviews describe, and what the workflow registry has a
    real checklist for. Either alone is a single point of forgetting.

    An empty tuple is a legitimate answer for a city with rules but no declared
    scope — it means "not offered yet", which is what the UI should show.
    """
    _ensure_loaded()
    if jurisdiction not in supported_jurisdictions():
        return ()
    return tuple(
        pt
        for pt in sorted(_PERMIT_TYPES.get(jurisdiction, ()))
        if _has_own_checklist(jurisdiction, pt)
    )


def require_supported_pair(jurisdiction: str, permit_type: str) -> None:
    """
    Raise unless the builder can serve this exact pair. Returns None on success.

    Called before anything reads a checklist, so the failure lands where the
    mistake is. Without it the ADU fallback makes every pair succeed, and
    `load_checklist`'s FileNotFoundError guard is unreachable code.
    """
    _ensure_loaded()
    if jurisdiction not in supported_jurisdictions():
        raise UnsupportedJurisdiction(jurisdiction, "both")
    if permit_type not in builder_permit_types(jurisdiction):
        raise UnsupportedPermitType(jurisdiction, permit_type)


def builder_options() -> tuple[dict[str, object], ...]:
    """
    Every (city, permit type) the builder offers, with labels, for the UI.

    Built from the gate rather than beside it. A second hand-written list in
    the frontend would be a second place to forget, and the two would drift the
    first time a city gained a permit type. Same reason this reads
    `offered_jurisdictions()` rather than filtering in the selector: a city held
    back from the menu has to be held back from creation by the same fact, or
    the two disagree and a deep link creates what the dropdown refuses.
    """
    from ..agents.jurisdictions import display_name_for as city_label
    from ..agents.workflows import display_name_for as type_label

    options: list[dict[str, object]] = []
    for slug in sorted(offered_jurisdictions()):
        permit_types = builder_permit_types(slug)
        if not permit_types:
            continue
        options.append(
            {
                "jurisdiction": slug,
                "label": city_label(slug),
                "permit_types": [
                    {"id": pt, "label": type_label(slug, pt) or pt}
                    for pt in permit_types
                ],
            }
        )
    return tuple(options)


def _require_known(jurisdiction: str) -> None:
    if jurisdiction not in KNOWN_SLUGS:
        raise ValueError(
            f"{jurisdiction!r} is not a known jurisdiction slug. "
            f"Known: {', '.join(sorted(KNOWN_SLUGS))}"
        )
