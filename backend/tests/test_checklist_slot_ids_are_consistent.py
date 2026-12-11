"""
The same requirement must carry the same slot id everywhere.

`CAPABILITIES` is keyed by bare slot id, with no city in the key. That makes a
spelling difference indistinguishable from a missing feature: San José's garage
conversion asked for `building_permit_application` where every other checklist
in the same city said `permit_application`, and because the registry answers
only for the latter, a slot we can fully draft was reported as "nobody produces
this" for as long as the file existed. Nothing failed. The builder simply had
one fewer document than it was capable of.

Two shapes of drift, two checks:

  1. Two ids that differ only in punctuation or case — `title_24_energy`
     against `title24_energy`. Always a mistake; there is no reading under
     which two spellings of one string are two requirements.

  2. Two ids under an identical display name. Usually a mistake, occasionally
     a real modelling difference between cities. Those get named in
     DIFFERENT_BY_DESIGN with the reason, so the exception is a decision on
     the record rather than a silent pass.

Neither check can tell you a slot id is *missing* from the registry — that is
what `docs/coverage_matrix.md` tracks. These only ensure that when a capability
does exist, spelling is not what keeps it out of reach.
"""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

import yaml

CHECKLISTS = Path(__file__).resolve().parent.parent / "data" / "checklists"

#: Distinct ids that legitimately share a display name, and why.
DIFFERENT_BY_DESIGN: dict[frozenset[str], str] = {
    frozenset({"structural_calcs", "structural_calculations"}): (
        "Not the same deliverable. Austin's `structural_calculations` is a "
        "sealed calculation package and is deliberately absent from "
        "PLAN_SHEET_TYPE_MAP because it is a document, not a drawing. San "
        "José's `structural_calcs` is mapped to the `structural` sheet type — "
        "its garage-conversion entry is 'Structural Details / Calculations' "
        "and does include drawn details. Unifying the id would force one "
        "city's scanner behaviour onto the other."
    ),
}


def _normalise(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _slots():
    """Every (city, file, id, name) across every checklist."""
    for city_dir in sorted(p for p in CHECKLISTS.iterdir() if p.is_dir()):
        for path in sorted(city_dir.glob("*.yaml")):
            loaded = yaml.safe_load(path.read_text()) or {}
            for item in loaded.get("items") or loaded.get("documents") or []:
                slot_id = item.get("id")
                if slot_id:
                    yield city_dir.name, path.name, slot_id, (item.get("name") or "").strip()


def test_no_two_ids_differ_only_by_punctuation():
    seen = defaultdict(set)
    for _city, _f, slot_id, _name in _slots():
        seen[_normalise(slot_id)].add(slot_id)

    drifted = {k: sorted(v) for k, v in seen.items() if len(v) > 1}
    assert not drifted, (
        "These are one requirement spelled several ways. A capability entry "
        "reaches exactly one spelling, so the others are unreachable:\n"
        + "\n".join(f"  {k}: {v}" for k, v in sorted(drifted.items()))
    )


def test_one_display_name_means_one_slot_id():
    by_name = defaultdict(set)
    where = defaultdict(set)
    for city, filename, slot_id, name in _slots():
        if not name:
            continue
        by_name[_normalise(name)].add(slot_id)
        where[_normalise(name)].add(f"{city}/{filename}")

    problems = []
    for key, ids in sorted(by_name.items()):
        if len(ids) < 2 or frozenset(ids) in DIFFERENT_BY_DESIGN:
            continue
        problems.append(f"  {sorted(ids)} in {sorted(where[key])}")

    assert not problems, (
        "Same requirement, different slot id. Pick the spelling the rest of "
        "the codebase already uses, or record the difference in "
        "DIFFERENT_BY_DESIGN with the reason:\n" + "\n".join(problems)
    )


def test_the_design_exceptions_are_still_real():
    """An allowlist that outlives its subject silently permits new drift."""
    live = {slot_id for _c, _f, slot_id, _n in _slots()}
    for pair, reason in DIFFERENT_BY_DESIGN.items():
        missing = pair - live
        assert not missing, (
            f"DIFFERENT_BY_DESIGN still excuses {sorted(pair)} but "
            f"{sorted(missing)} no longer appears in any checklist. Drop the "
            f"entry.\nRecorded reason: {reason}"
        )
