"""
Answering the questions the builder used to ignore.

The problem
-----------
The chat could do exactly one thing: mine a message for facts. Anything else
fell through to "I didn't catch a fact in that one" — so asking why a document
was on the list, or what a term meant, or to take something off, got a
non-answer and the same question repeated. A tester described it as talking to
a frozen chatbot, and they were right: three quarters of what somebody says to
a permit assistant is not a statement about their lot.

Worse, before `statement_sentences` landed, those turns were mined anyway, so
"Can you take the floodplain documentation off the list?" RECORDED a floodplain.
Asking about a requirement made it more required.

What this module does, and what it refuses to
---------------------------------------------
It answers **from the project's own state**. Every trigger carries a `reason`
written against that city's code; every slot carries a `description` and the
condition that put it on the list; the facts carry their provenance. That is
already a complete, sourced answer to "why do I need this" — it just had no way
to reach the user.

So the model is given that state and told to answer from it. It is explicitly
NOT asked to know anything about permits. The failure this avoids is the one
this codebase keeps finding: a fluent sentence about the wrong city's code,
indistinguishable from a right one.

Three hard rules, all enforced outside the prompt:

  1. **It cannot write facts.** This module returns prose. Nothing it produces
     reaches `FactSheet`. A model that could set `in_or_near_floodplain` by
     being persuaded is the floodplain bug with a bigger vocabulary.
  2. **It cannot remove a requirement.** "Take the tree survey off" is answered
     by explaining which fact put it there and how to correct that fact — the
     document list is derived, and editing the derivation is the only honest
     way to change it. Deleting the row would desynchronise the packet from the
     checklist the scanner grades against.
  3. **Failure is silence.** Any error, timeout, or empty response returns None
     and the deterministic reply stands. It is an addition to the turn, never
     the turn itself.
"""

from __future__ import annotations

import json
import logging
from typing import Optional

from ..core.config import settings
from .project import PermitProject

log = logging.getLogger(__name__)

MODEL = "claude-haiku-4-5-20251001"
MAX_TOKENS = 500

#: Above this, the message is a story rather than a question, and the
#: deterministic path is the better reader of it.
_MAX_CHARS = 600

_SYSTEM = """You are the assistant inside a residential permit builder. The \
user is a homeowner or small contractor assembling a permit packet for \
{city} ({permit_type}).

Answer their question USING ONLY the project state below. It is the complete \
and authoritative record for this project.

PROJECT STATE
-------------
{state}

RULES
- Answer only from the state above. If it does not contain the answer, say you \
do not have it and name what would settle it. Never supply permit knowledge \
from memory — a confident answer about the wrong city's code is worse than no \
answer.
- Never say a document has been removed, or will be. The document list is \
DERIVED from the facts. If they want something off the list, tell them which \
fact puts it there and invite them to correct that fact in plain words.
- Never state a fact about their property that is not in the state above.
- 90 words maximum. Plain English. No markdown headings, no bullet lists \
longer than three items.
- If the message is not actually a question, reply with exactly: SKIP
"""


def _state_digest(project: PermitProject) -> str:
    """
    What the model is allowed to know: this project, and nothing else.

    Deliberately verbose about REASONS. "Why do I need a tree survey" is
    answered by the trigger's own reason text, which is written per city and
    already cites the ordinance — so the useful reply is a retrieval, not a
    generation.
    """
    lines: list[str] = []

    known = [f for f in project.facts if f.is_trusted]
    if known:
        lines.append("Facts the user has stated:")
        for f in known:
            lines.append(f"  - {f.key} = {f.value}")

    assumed = [f for f in project.facts.untrusted()]
    if assumed:
        lines.append("Values the builder filled in (NOT stated by the user):")
        for f in assumed:
            lines.append(f"  - {f.key} = {f.value} ({f.source})")

    triggers = project.triggers()
    fired = [t for t in triggers if t.is_triggered]
    unknown = [t for t in triggers if t.is_unknown]
    if fired:
        lines.append("Reviews this project triggers, and why:")
        for t in fired:
            lines.append(f"  - {t.name}: {t.reason}")
    if unknown:
        lines.append("Reviews still unresolved, and what would settle them:")
        for t in unknown:
            lines.append(
                f"  - {t.name}: {t.reason} (settled by: "
                f"{', '.join(t.resolves_with) or 'no single fact'})"
            )

    required = [
        s for s in project.slots if s.applicability is Applicability.REQUIRED
    ]
    if required:
        lines.append("Documents currently required:")
        for s in required:
            note = f" — required because: {s.condition}" if s.condition else ""
            lines.append(f"  - {s.name}{note}")

    # The builder's own vocabulary, so it can define the terms IT uses.
    #
    # "What does gross floor area mean?" was answered "I don't have a
    # definition of that" — honest, and needlessly unhelpful, because the
    # question prompt for `existing_gfa_sqft` already defines it ("the heated,
    # finished area — the number on your tax record"). The definition was in
    # the product; it just was not in the digest.
    from .project import FACT_PROMPTS

    lines.append("How this builder defines the things it asks about:")
    for key, prompt in FACT_PROMPTS.items():
        lines.append(f"  - {key}: {prompt}")

    return "\n".join(lines) or "Nothing known yet."


def answer_question(project: PermitProject, user_text: str) -> Optional[str]:
    """
    A grounded answer to a user's question, or None to stay quiet.

    None on every failure path, including "the model said SKIP" — the caller
    appends this to a reply that already stands on its own.
    """
    text = (user_text or "").strip()
    if not text or len(text) > _MAX_CHARS:
        return None
    if not getattr(settings, "builder_llm_extraction", True):
        return None
    if not getattr(settings, "anthropic_api_key", ""):
        return None

    from ..agents.jurisdictions import display_name_for as city_label
    from ..core.llm import call_claude

    try:
        msg = call_claude(
            agent_name="builder_assist",
            model=MODEL,
            max_tokens=MAX_TOKENS,
            system=_SYSTEM.format(
                city=city_label(project.jurisdiction),
                permit_type=project.permit_type.replace("_", " "),
                state=_state_digest(project),
            ),
            messages=[{"role": "user", "content": text}],
        )
        out = "".join(
            getattr(block, "text", "") for block in getattr(msg, "content", [])
        ).strip()
    except Exception as exc:  # noqa: BLE001 — the chat must survive this
        log.warning("[builder] assist unavailable: %s", exc)
        return None

    if not out or out.strip().upper().startswith("SKIP"):
        return None

    # A model that starts inventing document removals is the one thing this
    # must not pass through, so it is checked rather than trusted to the prompt.
    lowered = out.lower()
    for phrase in (
        "i have removed", "i've removed", "i removed",
        "has been removed", "have been removed",
        "i have taken", "i've taken it off", "removed it from",
        "no longer required", "i deleted", "i've deleted",
    ):
        if phrase in lowered:
            log.warning("[builder] assist claimed to remove a document; dropped")
            return None

    return out


# Imported late to keep the module import graph shallow; `slots` pulls in the
# checklist reader and this module is imported by `conversation`.
from .slots import Applicability  # noqa: E402
