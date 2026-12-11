"""
AI-assisted permit builder — EXPERIMENTAL.

PermitPilot's shipping product is a *scanner*: a finished packet goes in, a list
of what is wrong comes out. This package is the inverse. It starts from an
address and a sentence about what someone wants to build, and assembles the
packet with them.

The two halves read the same source of truth. `slots.py` derives the list of
things a project needs from the very same `<jurisdiction>/<type>_checklist.yaml`
that the Missing Document Agent scores against. That is deliberate — every
correction ever made to a checklist (the post-HOME Subchapter F fix, the
per-unit FAR percentage, the tree-fencing specificity) propagates to the builder
for free, and neither side can drift from the other without the file changing
under both.

It also creates a trap worth naming up front, because it is the reason
`defects.py` exists:

    A packet built FROM the checklist and graded AGAINST the checklist will
    always pass. That measures agreement between two readings of one file, not
    correctness. Both halves share every blind spot the file has.

So the builder does not merely emit packets for the grader to score. It emits a
packet **plus a manifest of the defects it deliberately introduced**, and the
grader is scored against that manifest: a defect the grader misses is a false
negative, a finding with no matching defect is a false alarm. That is a
confusion matrix rather than a handshake, and it is the only configuration in
which running our own output through our own pipeline teaches us anything.

Scope of the first cut: Austin, TX — residential addition / alteration
(`R- 434 Addition & Alterations`). Chosen from the permit data, not by
intuition; see `docs/research/austin_permit_builder.md` §1 for why the
higher-volume `R- 435` class is the wrong target.
"""
