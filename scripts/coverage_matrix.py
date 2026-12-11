#!/usr/bin/env python3
"""
What do we actually cover, per city, per permit type?

Writes `docs/coverage_matrix.md`. Run it after any change to a checklist, a
workflow spec, the capability registry or a jurisdiction's builder rules.

READ-ONLY with respect to the product: it imports the backend, calls into it
and writes one documentation file. It touches no database and no network.

Why a generator instead of a hand-written table
-----------------------------------------------
The matrix is a progress tracker — the point is to watch these numbers move as
coverage fills in. A table typed by hand is correct on the day it is written
and quietly wrong forever after, because nothing fails when someone adds a slot
and forgets the doc. `test_coverage_matrix_is_current` fails instead.

Why it counts by calling
------------------------
`len(CAPABILITIES)` is not coverage. The registry is keyed by bare slot id, so
an entry only applies to a city that happens to spell the slot the same way.
San Francisco writes `title24_energy_compliance`, San José writes both
`title_24_energy` and `title24_energy`; one registry entry reaches exactly one
of those. The only honest count comes from enumerating the slots a real pair
produces and asking, per slot, whether anything answers for it. So every number
below comes from `build_slots(jurisdiction, permit_type)`.

The columns
-----------
    items       requirements in the scanner's checklist for the pair
    queries     policy questions the scanner retrieves against
    zoning      whether the zoning pipeline node runs or is skipped
    chunks      size of the corpus this pair retrieves from

    slots       requirements the builder enumerates
    unlisted    slots with NO entry in CAPABILITIES — nobody is named as the
                producer, so the builder can neither draft them nor tell you
                who does. The honest reading of this column is "unreachable".
    draftable   slots in DRAFTABLE_SLOT_IDS — we generate something
    as-is       of those, the ones with satisfies_requirement=True: the output
                is the deliverable and closes the requirement
    brief       of those, satisfies_requirement=False: real work that still
                needs a licensed producer before it can be filed

`as-is` is the column that matters for automation depth. A city can offer more
permit types than another and still file nothing straight through.

Not covered here
----------------
The Engineering Studio lives on its own branch and has no per-permit-type
behaviour to tabulate — its only per-type logic is the admission gate, so its
availability is exactly the builder's offered matrix. It is tracked separately.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))
# The backend resolves its data files relative to the working directory.
os.chdir(ROOT / "backend")

import yaml  # noqa: E402

from app.agents import jurisdictions as jx  # noqa: E402
from app.agents import workflows as wf  # noqa: E402
from app.agents.tools.checklist_tools import checklist_path_for  # noqa: E402
from app.builder import drafts, slots as S  # noqa: E402
from app.builder.jurisdictions import (  # noqa: E402
    LAUNCH_JURISDICTIONS,
    builder_permit_types,
)

DOC = ROOT / "docs" / "coverage_matrix.md"
EMBEDDINGS = Path("data/embeddings")

CITY_NAMES = {
    "austin": "Austin",
    "nyc": "New York City",
    "san_francisco": "San Francisco",
    "san_jose": "San José",
}


def scanner_facts(city: str, permit_type: str) -> dict:
    """Checklist size, retrieval breadth and which pipeline nodes run."""
    spec = wf.get_workflow(city, permit_type)
    path = Path(checklist_path_for(city, permit_type))
    items = 0
    if path.exists():
        loaded = yaml.safe_load(path.read_text()) or {}
        items = len(loaded.get("items") or loaded.get("documents") or [])

    chunks = 0
    corpus = spec.policy_corpus_filename
    if corpus:
        blob = EMBEDDINGS / city / corpus
        if blob.exists():
            import json

            try:
                chunks = len(json.loads(blob.read_text()))
            except (ValueError, OSError):
                chunks = 0

    skipped = set(spec.skip_pipeline_nodes or ())
    return {
        "items": items,
        "queries": len(spec.policy_queries or ()),
        "zoning": "skipped" if "zoning" in skipped else "runs",
        "chunks": chunks,
        "corpus": corpus or "—",
        "checklist": path.name,
    }


def builder_facts(city: str, permit_type: str) -> dict | None:
    """
    None when the city has no builder rules for this type.

    Everything else is counted by walking the slots the pair actually produces,
    never by counting registry keys.
    """
    if permit_type not in builder_permit_types(city):
        return None

    cap = drafts.CAPABILITIES
    all_slots = S.build_slots(city, permit_type)
    unlisted = [s.id for s in all_slots if s.id not in cap]
    listed = [s for s in all_slots if s.id in cap]
    draftable = [s for s in listed if s.id in S.DRAFTABLE_SLOT_IDS]

    producers = Counter()
    for slot in listed:
        if slot.id in S.DRAFTABLE_SLOT_IDS:
            continue
        producers[str(cap[slot.id].producer).split(".")[-1]] += 1

    return {
        "slots": len(all_slots),
        "unlisted": unlisted,
        "draftable": len(draftable),
        "as_is": sum(1 for s in draftable if cap[s.id].satisfies_requirement),
        "brief": sum(1 for s in draftable if not cap[s.id].satisfies_requirement),
        "producers": producers,
    }


def render() -> str:
    out: list[str] = []
    w = out.append

    w("# Coverage matrix")
    w("")
    w(f"Generated by `scripts/coverage_matrix.py` on {date.today().isoformat()}. ")
    w("Do not edit by hand — rerun the script.")
    w("")
    w("Every count comes from calling `build_slots(jurisdiction, permit_type)` and")
    w("joining against `CAPABILITIES`, never from counting registry keys. See the")
    w("script's docstring for why that distinction matters and what each column means.")
    w("")
    w(f"Builder launch gate: `{', '.join(sorted(LAUNCH_JURISDICTIONS))}`. ")
    w("Cities outside it may have builder rules that no user can reach.")
    w("")

    totals = Counter()
    for city in sorted(jx.all_slugs()):
        offered = set(builder_permit_types(city))
        launched = city in LAUNCH_JURISDICTIONS
        w(f"## {CITY_NAMES.get(city, city)}")
        w("")
        status = "builder live" if launched else "builder rules exist but are gated off"
        w(f"Scanner live · {status}.")
        w("")
        w("| Permit type | Items | Queries | Zoning | Chunks "
          "| Slots | Unlisted | Draftable | As-is | Brief |")
        w("|---|---:|---:|---|---:|---:|---:|---:|---:|---:|")

        # Builder pairs first, deepest support at the top, then scanner-only.
        types = sorted(
            wf.supported_permit_types(city),
            key=lambda t: (t not in offered, -(builder_facts(city, t) or {}).get("as_is", 0), t),
        )
        for permit_type in types:
            sc = scanner_facts(city, permit_type)
            bd = builder_facts(city, permit_type)
            head = (
                f"| `{permit_type}` | {sc['items']} | {sc['queries']} "
                f"| {sc['zoning']} | {sc['chunks']} "
            )
            if bd is None:
                w(head + "| — | — | — | — | — |")
            else:
                w(
                    head
                    + f"| {bd['slots']} | {len(bd['unlisted'])} | {bd['draftable']} "
                    f"| {bd['as_is']} | {bd['brief']} |"
                )
                totals["slots"] += bd["slots"]
                totals["unlisted"] += len(bd["unlisted"])
                totals["as_is"] += bd["as_is"]
                totals["brief"] += bd["brief"]
        w("")

        gaps = {
            t: builder_facts(city, t)["unlisted"]
            for t in sorted(offered)
            if builder_facts(city, t) and builder_facts(city, t)["unlisted"]
        }
        if gaps:
            w("Unlisted slots — no `CAPABILITIES` entry, so the builder can neither")
            w("draft them nor name who does:")
            w("")
            for permit_type, ids in gaps.items():
                w(f"- `{permit_type}` ({len(ids)}): " + ", ".join(f"`{i}`" for i in ids))
            w("")

    w("## Totals across offered pairs")
    w("")
    w(f"- Slots enumerated: **{totals['slots']}**")
    w(f"- Unlisted (unreachable): **{totals['unlisted']}**")
    w(f"- Filed as produced: **{totals['as_is']}**")
    w(f"- Drafted but still needing a licensed producer: **{totals['brief']}**")
    w("")
    return "\n".join(out) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument(
        "--check",
        action="store_true",
        help="exit non-zero if the committed doc is out of date; write nothing",
    )
    args = ap.parse_args()

    fresh = render()
    if args.check:
        current = DOC.read_text() if DOC.exists() else ""
        # The generated-on line moves every day; it is not coverage drift.
        strip = lambda s: [l for l in s.splitlines() if not l.startswith("Generated by")]
        if strip(current) != strip(fresh):
            print(f"{DOC.relative_to(ROOT)} is out of date — rerun scripts/coverage_matrix.py")
            return 1
        print(f"{DOC.relative_to(ROOT)} is current")
        return 0

    DOC.parent.mkdir(parents=True, exist_ok=True)
    DOC.write_text(fresh)
    print(f"wrote {DOC.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
