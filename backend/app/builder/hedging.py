"""
Telling "I don't know" apart from "no", for every extractor.

This lived inside the regex extractor until a second extractor arrived and made
the same mistake in a different way, which is the usual sign that a rule
belongs to the problem rather than to one implementation of it.

The regex version read topic words anywhere in the message, so "no idea about
the floodplain honestly" set `in_or_near_floodplain = True`. The model version
does not do that — asked the same sentence it correctly returns nothing — but
it made the subtler version of the error: given "not sure if that oak is big
enough to matter" it recorded `trees_on_or_adjacent_site = True`, because an
oak is undeniably present.

That reading is wrong for a reason worth naming. The fact is not "is there a
tree". Its prompt asks whether there is a trunk 19 inches or more across,
because that is the threshold the tree ordinance turns on. The speaker is
uncertain about exactly that threshold, so the honest answer is UNKNOWN. A
model asked to extract will resolve "is there an X" when the field actually
means "is there an X that qualifies", and span grounding cannot catch it —
the quote is genuinely in the text.

So the guard is structural rather than a plea in a prompt: if the clause a
value was read from admits ignorance, the value is dropped, whichever extractor
produced it.
"""

from __future__ import annotations

import re

#: Phrases that mean "I do not know", not "no".
#:
#: Every one of these contains either a token the negation lists read as a
#: denial, or a topic word the positive lists read as an assertion.
#: Deferral to a professional is a statement of ignorance.
#:
#: "The engineer should determine final spans, beam sizes, and WHETHER anything
#: falls outside the prescriptive tables" was read as a claim that the spans
#: ARE outside them — an embedded question mined as an assertion, which is the
#: same shape as the interrogative bug, one grammatical level down. The speaker
#: is not telling you the answer; they are telling you who will decide it.
#:
#: Bare "whether" is too broad, and there is a test that proves it: New York's
#: rambling homeowner writes "I genuinely cannot tell WHETHER those are the same
#: thing said twice", which is confusion about the PROCESS while stating their
#: scope in the same breath. Suppressing that clause drops the kitchen and bath
#: and drops the Licensed Master Plumber and Electrician gates from YES to
#: UNKNOWN — in a city where a homeowner may not self-file that work at all.
#:
#: So "whether" only defers when a deferral verb governs it. The uncertainty
#: has to be assigned to somebody, not merely felt.
_DEFERRAL_MARKERS: tuple[str, ...] = (
    "determine whether",
    "determines whether",
    "confirm whether",
    "confirms whether",
    "decide whether",
    "decides whether",
    "verify whether",
    "verifies whether",
    "assess whether",
    "evaluate whether",
    "should determine",
    "will determine",
    "needs to determine",
    "need to determine",
    "to be determined",
    "tbd",
    "pending the engineer",
    "pending an engineer",
    "engineer will confirm",
    "engineer should confirm",
    "up to the engineer",
    "up to the architect",
    "the engineer will",
    "the architect will",
)

IGNORANCE_MARKERS: tuple[str, ...] = _DEFERRAL_MARKERS + (
    "no idea",
    "not sure",
    "unsure",
    "no clue",
    "don't know",
    "dont know",
    "do not know",
    "not certain",
    "uncertain",
    "hard to say",
    "couldn't tell you",
    "couldnt tell you",
    "have to check",
    "need to check",
    "would have to look",
    "i'd have to",
    "id have to",
    "not really sure",
    "who knows",
    "beats me",
    "big enough to matter",
    "if that counts",
    "if that qualifies",
    "not positive",
    "can't remember",
    "cant remember",
    "don't recall",
    "dont recall",
    # Declining to assert is not asserting the opposite.
    #
    # "I do not know. I am not saying that a load-bearing wall will be removed.
    # The licensed structural engineer must determine that." — a careful person
    # explicitly refusing to make a claim, and it was recorded as "no
    # load-bearing walls removed". That is a structural answer with a permit
    # consequence, invented out of somebody saying they would not give one.
    #
    # The negator in "not saying" governs the SAYING, which is exactly the
    # `_PRESERVING_VERB` shape one level up: the speaker is describing their own
    # speech act, not the wall.
    "not saying",
    "not claiming",
    "not asserting",
    "not telling you",
    "am not stating",
    "cannot confirm",
    "can't confirm",
    "cant confirm",
    # Found by watching somebody answer the Wildland-Urban Interface question.
    # A homeowner asked whether their lot abuts a greenbelt does not write a
    # sentence — they write one word, and these are the words.
    "not a clue",
    "how would i know",
    "how should i know",
    "no way to know",
    "dunno",
    # An explicitly deferred answer. A tester wrote "its load-bearing status is
    # UNKNOWN PENDING ENGINEER VERIFICATION" and the fact was recorded TRUE —
    # the phrase "load-bearing" matched and the word saying nobody knows yet
    # was not a marker. That put "removing a load-bearing wall" on the packet,
    # which is the difference between a permit that needs sealed structural
    # calculations and one that does not.
    "unknown",
    "not known",
    "to be determined",
    "tbd",
    "pending",
    "yet to be",
    "not yet established",
    "awaiting",
    "needs verification",
    "needs to be verified",
    "needs confirming",
    # A homeowner can name a nearby feature while explicitly saying they have
    # not done the measurement or map lookup that answers the thresholded
    # permit question. The qualification commonly follows "but", so these
    # also make `asserting_clauses` retract the apparent answer before it.
    "have not checked floodpro",
    "haven't checked floodpro",
    "havent checked floodpro",
    "have not checked the flood map",
    "haven't checked the flood map",
    "havent checked the flood map",
    "have not measured its trunk",
    "haven't measured its trunk",
    "havent measured its trunk",
    "have not measured the trunk",
    "haven't measured the trunk",
    "havent measured the trunk",
)

#: Short tokens matched as WORDS rather than substrings.
#:
#: The markers above are substring-matched, which is safe for phrases and
#: dangerous for three-letter tokens. Kept separate rather than loosening the
#: main test, because that test also decides whether a fact gets recorded and a
#: false positive there silently discards something the user actually stated.
_SHORT_IGNORANCE = re.compile(r"\b(?:idk|iunno|nfi)\b")

#: Phrases that mean "I do not know" ONLY when the message is nothing else.
#:
#: These were briefly added to IGNORANCE_MARKERS and immediately broke a real
#: scenario. New York's rambling homeowner writes:
#:
#:     "...I genuinely CANNOT TELL whether those are the same thing said twice
#:     or two separate things I have to pay for separately, anyway it's a gut
#:     kitchen and bath..."
#:
#: That is confusion about PROCESS — permits versus DOB NOW filings — wrapped
#: around a sentence that goes on to state the scope. Treating it as ignorance
#: suppressed the kitchen and the bathroom, and the Licensed Master Plumber and
#: Electrician gates fell from YES to UNKNOWN. In a city where a homeowner may
#: not self-file that work under any circumstances, a wrong UNKNOWN strands the
#: job.
#:
#: So they are kept for the REPLY, which only needs to decide whether to offer
#: help, and kept out of extraction, where a false positive silently discards
#: something the user actually said. The two questions are not the same
#: question and the costs of being wrong are not symmetric.
_SOFT_ADMISSION: tuple[str, ...] = (
    "unclear",
    "cannot tell",
    "can't tell",
    "cant tell",
    "need to look",
    "have to look",
    "will have to check",
    "not something i know",
    "no clue",
)

#: A message that is ONLY punctuation — "?" on its own is a shrug.
#:
#: "?" was briefly a soft-admission marker, which made every short question a
#: shrug: "What does gross floor area mean?" was answered "that one is
#: genuinely hard to know". A question mark is what a question ends with, so it
#: cannot also be what an admission is made of.
_ONLY_PUNCTUATION = re.compile(r"^[\s?.!¯\\_/()°ツ-]+$")

#: Above this many words, a message is telling a story rather than declining to
#: answer, and the soft phrases stop being evidence of anything.
_BARE_ADMISSION_MAX_WORDS = 12

#: Weaker hedges that suppress a NUMBER but not the qualitative fact.
#:
#: The distinction is real and it cost a passing test to find. "maybe 5,000 sq
#: ft" is the speaker guessing at a quantity, and a guess stored as
#: `Provenance.USER` is indistinguishable downstream from a surveyed figure. But
#: "the creek's maybe 60 feet off the rear line" hedges the DISTANCE while
#: asserting the creek without any doubt at all — and the creek is what the
#: erosion-hazard review turns on, not the 60.
#:
#: Treating these as full ignorance suppressed the creek too, and Austin's ADU
#: scenario went from correctly firing erosion_hazard to UNKNOWN. So they gate
#: measurements only; a boolean in the same clause still stands.
UNCERTAINTY_MARKERS: tuple[str, ...] = (
    "maybe",
    "might be",
    "could be",
    "i guess",
    "guessing",
    "somewhere in the region",
    "ballpark",
    "or so",
    "give or take",
)

#: Clause boundaries. "but" is included because it is the usual hinge between
#: an admission and a statement — "no idea about the floodplain BUT there is no
#: creek" — and splitting there is what lets the second half survive.
#
# A comma between two digits is a thousands separator, not a clause boundary,
# and a full stop between two digits is a decimal point. Splitting on them tore
# "our lot is roughly 7,405 sq ft" into "our lot is roughly 7" and "405 sq ft",
# so the number stopped being extractable the moment clause scoping reached the
# numeric patterns — and only for people who write their numbers the normal
# way.
_CLAUSE_SPLIT = re.compile(
    r"(?<!\d)[,.](?!\d)|[;!?]|\bbut\b|\bthough\b|\bhowever\b"
)


#: A clause that is only a list item — no verb of its own.
#:
#: "No driveway, sidewalk, curb, or other right-of-way work is included."
#: splits into four clauses, and the "no" that governs all of them lands in the
#: first. Clause three is the bare word "curb"; clause four is "or other
#: right-of-way work is included", which matched `driveway_or_rowwork` with no
#: negator in sight and recorded TRUE against a sentence that denied it four
#: times over. Reported by a tester who then wrote "Correction: there is NO ..."
#: and watched that fail too.
#:
#: Clause splitting is what makes hedges and negations scoped, and widening it
#: would undo that. So instead: a leading negation CARRIES into following
#: clauses for as long as they read as continuations of the same list.
#: A trailing list item, which may carry the predicate: "OR other ROW work is
#: included". Recognised by the coordinating conjunction that opens it.
_LIST_TAIL = re.compile(r"^(?:or|and|nor)\b[\w\s/-]{0,60}$")

#: A bare middle item: "sidewalk", "curb". A noun phrase, nothing else.
#:
#: Kept to three words and no verb, because the alternative is guessing. Two
#: tests caught the carry running off the end of the list when it was looser:
#: "no creek, not in the floodplain" became a double negative and asserted the
#: floodplain, and "no new bedroom, adding a bedroom upstairs" — somebody
#: correcting themselves — had the correction denied. Both are the same failure
#: this change exists to fix, produced by the fix.
_LIST_ITEM_CORE = r"(?:any\s+|other\s+)?[\w/-]+(?:\s+[\w/-]+){0,2}"

#: One bare item, or several joined by a conjunction.
#:
#: The three-word cap is what keeps this from swallowing sentences, but a list's
#: FINAL element routinely pairs two nouns — "no A, B, standpipe or sprinkler
#: work" — and four words failed the cap, so the carry stopped one item short
#: and that item read as an assertion. Allowing conjunction-joined items keeps
#: the cap on each piece while letting the last element be a pair. A verb still
#: ends the list, which is the guard that does the real work.
_LIST_ITEM = re.compile(
    rf"^{_LIST_ITEM_CORE}(?:\s*,?\s*(?:or|and|nor)\s+{_LIST_ITEM_CORE})*$"
)

#: A verb makes a clause an assertion of its own, not an item in somebody
#: else's list.
_HAS_VERB = re.compile(
    r"\b(?:is|are|was|were|will|would|has|have|had|do|does|did|"
    r"add|adds|adding|remove|removes|removing|build|building|put|putting|"
    r"replace|replacing|install|installing|open|opening|need|needs)\b"
)

# Homeowners often put the negator after a coordinator ("and no driveway") or
# after a grammatical lead-in ("there is no driveway"). `_NEGATORS.match`
# cannot see either form, so the following bare list items lost the denial.
_LIST_HEAD_NEGATOR = re.compile(
    r"^(?:(?:correction|clarification):?\s+)?"
    r"(?:(?:there\s+(?:is|are)|(?:and|or|nor))\s+)?(?P<neg>no|without)\b"
)

#: A clause consisting of a bare denial and nothing else.
#:
#: This is somebody answering a yes/no question — "No", "Nope", "No it isn't" —
#: and it must not become the head of a list carry. See `carry_list_negation`.
_BARE_NEGATOR = re.compile(
    r"(?:no|nope|nah|not really|no it (?:is|does)n'?t|no we (?:are|'re)n'?t|"
    r"negative)",
    re.IGNORECASE,
)


#: A clause that is nothing but a measurement.
#:
#: English attaches a size to a noun with a comma at least as often as with a
#: verb — "a one-story 10-by-14-foot rear bump-out, exactly 140 square feet",
#: "a detached backyard cottage for my mother, roughly 20 by 32 feet, about 640
#: square feet". Both testers opened exactly like that, and comma splitting cut
#: each figure away from the noun it measures, so the patterns that look for a
#: size beside a structure had nothing to look at. Both were told their number
#: "did not land", and both had to restate it in a short sentence of its own.
#:
#: This is the appositive twin of `carry_list_negation`, which re-attaches a
#: denial to the list items the same comma split it from.
_BARE_MEASUREMENT = re.compile(
    # "…, which is 308 square feet" and "…, so 576 sq ft" are the same
    # apposition with a connector on the front. Without them the restatement
    # is severed from the noun it restates and the figure is rejected as
    # ambiguous — which is what a tester saw twice, on "exactly 14 feet by 22
    # feet, which is 308 square feet".
    r"^\s*(?:which\s+is|that\s+is|that's|thats|i\.?e\.?|meaning|equal\s+to|"
    r"equals|for\s+a\s+total\s+of|totall?ing|"
    r"about|around|roughly|approx\.?|approximately|~|nearly|exactly|"
    r"precisely|just\s+under|just\s+over|right\s+at|a\s+full|and|or|so)?\s*"
    r"\(?[\d,]+(?:\.\d+)?\s*"
    # Optional second dimension: "20 by 32 feet", "10 x 14".
    r"(?:(?:x|by|×)\s*[\d,]+(?:\.\d+)?\s*)?"
    r"(?:sq\.?\s*ft\.?|sq\.?|sf|s\.f\.|square\s*(?:feet|foot|ft)|feet|foot|ft\.?)"
    # A parenthesised restatement is still a bare measurement: people write
    # "the garage, exactly 12 feet by 20 feet (240 square feet), into an office".
    r"\s*\)?\s*\.?\s*$"
)


def carry_appositive_measurement(parts: list[str]) -> list[str]:
    """
    Re-attach a bare measurement to the clause it modifies.

    Only for quantity reading. The boolean pass must keep its narrow clauses,
    because widening them is how a negator reaches a word it does not govern —
    the failure this module exists to prevent.
    """
    out: list[str] = []
    for clause in parts:
        if out and _BARE_MEASUREMENT.match(clause):
            out[-1] = f"{out[-1]}, {clause}"
        else:
            out.append(clause)
    return out


def clauses(lowered: str) -> list[str]:
    """The message in readable pieces, for clause-scoped signals."""
    parts = [c.strip() for c in _CLAUSE_SPLIT.split(lowered)]
    return [c for c in parts if c]


def carry_list_negation(parts: list[str]) -> list[str]:
    """
    Re-attach a list's leading negator to the items it governs.

    Only carries while the following clause still reads as a bare list item.
    The moment one has a subject and a verb of its own the list is over and the
    carry stops, so "no driveway, sidewalk or curb work, we are adding a
    bedroom" does not deny the bedroom.
    """
    out: list[str] = []
    carrying = ""
    for clause in parts:
        clause = clause.strip()
        if not clause:
            out.append(clause)
            continue
        # Never carry onto a clause that already denies something itself —
        # "no creek, not in the floodplain" would become a double negative and
        # assert the floodplain.
        # Test the shape without sentence-ending punctuation. Both list
        # patterns end in `$` over character classes that exclude ".", so the
        # LAST item of a spoken list — the only one that carries a full stop —
        # was the one item that never qualified. In "not A, B, or C." that is
        # C, and one un-negated positive is all it takes to assert the fact.
        shape = clause.rstrip(".!?;:,").strip()
        continues = not _NEGATORS.search(clause) and (
            _LIST_TAIL.match(shape)
            or (_LIST_ITEM.match(shape) and not _HAS_VERB.search(shape))
        )
        if carrying and continues:
            out.append(f"{carrying} {clause}")
            continue
        carrying = ""
        out.append(clause)
        # A list denial does not have to OPEN with the negator.
        #
        # This only fired on "no A, B and C" — negator first. But the sentence
        # a homeowner actually writes puts the subject first: "This garage
        # conversion DOES NOT INCLUDE battery storage, rooftop solar, a
        # standpipe, or sprinkler work." The negator sits mid-clause, nothing
        # carried, and the tail items read as plain assertions. Two of the four
        # happened to fall inside the look-back window and were negated
        # anyway — but "sprinkler work" did not, and ONE un-negated positive is
        # enough to assert. The product answered "battery, rooftop solar,
        # standpipe, or sprinkler work in scope" and booked an FDNY review off
        # a sentence whose whole purpose was to rule it out.
        #
        # A negator anywhere in the clause scopes forward over what follows it,
        # so that is what starts the carry. The stopping rules do the real work
        # and are unchanged: a clause that denies something itself never
        # receives a carry, and a clause with its own verb ends the list.
        # A clause that is NOTHING BUT a negator is an answer, not a list head.
        #
        # "No, deck only." and "No, city sewer." are a person answering a
        # yes/no question and then saying what IS the case. Carrying the "no"
        # onto the second half rebuilt it as "no deck only" / "no city sewer",
        # and a negated negative reads as an assertion — so the sentence
        # denying a pool asserted one, and the sentence saying the property is
        # on city sewer recorded septic. Sixty-nine phrases across fourteen
        # facts inverted this way, including six that shipped.
        #
        # A real list head carries content of its own ("there is no change of
        # use, occupancy, egress, story count") and still carries, which is
        # what rebuilds "no story count" from a bare tail item.
        if _BARE_NEGATOR.fullmatch(clause.strip().rstrip(".!?;:,").strip()):
            continue

        head = (
            _LIST_HEAD_NEGATOR.match(clause)
            or _NEGATORS.match(clause)
            or _NEGATORS.search(clause)
        )
        if head:
            carrying = head.groupdict().get("neg") or clause[head.start():head.end()]
    return out


def admits_ignorance(text: str) -> bool:
    """Does this fragment say the speaker does not know, at all?"""
    lowered = (text or "").lower()
    if any(marker in lowered for marker in IGNORANCE_MARKERS):
        return True
    return bool(_SHORT_IGNORANCE.search(lowered))


def is_bare_admission(text: str) -> bool:
    """
    Is this message ONLY the user saying they cannot answer?

    Used to decide whether to offer help, never to decide whether to record a
    fact. It is deliberately more permissive than `admits_ignorance` and
    deliberately gated on length: the cost of a false positive here is an
    unnecessary paragraph of guidance, and the cost of a false positive in
    extraction is a stated fact silently thrown away.
    """
    lowered = (text or "").strip().lower()
    if not lowered:
        return False
    if _ONLY_PUNCTUATION.match(lowered):
        return True
    if admits_ignorance(lowered):
        return True
    if len(lowered.split()) > _BARE_ADMISSION_MAX_WORDS:
        return False
    return any(phrase in lowered for phrase in _SOFT_ADMISSION)


def hedges_quantity(text: str) -> bool:
    """
    Is a number here a guess?

    True for full ignorance as well: someone who cannot answer at all
    certainly cannot give you a reliable figure.
    """
    lowered = (text or "").lower()
    return admits_ignorance(lowered) or any(
        marker in lowered for marker in UNCERTAINTY_MARKERS
    )


def clause_containing(lowered_haystack: str, lowered_quote: str) -> str:
    """
    The clause a quoted span was read from, or the whole message if unclear.

    Falling back to the whole message is the conservative direction: it means a
    quote we cannot localise is judged against every hedge in the message, so
    an ambiguous case drops the fact rather than keeping it. Dropping a fact
    costs one more question; keeping a wrong one costs a wrong permit.
    """
    if not lowered_quote:
        return lowered_haystack
    for clause in clauses(lowered_haystack):
        if lowered_quote in clause:
            return clause
    return lowered_haystack


#: Words that flip the clause they govern.
#:
#: Word-boundary matched so "now" is not "no" and "note" is not "not".
_NEGATORS = re.compile(
    r"\b(?:no|not|never|without|none|nothing|isn't|isnt|aren't|arent|"
    r"won't|wont|don't|dont|doesn't|doesnt|didn't|didnt|"
    # Spatial and exclusionary denials, added 2026-08-24. A tester wrote
    # "treat the property as OUTSIDE any historic district" and the fact was
    # recorded TRUE — the positive "historic district" matched and nothing in
    # the list governed it. These are how people deny a mapped overlay: they
    # say where they are relative to it, not "not".
    r"outside|beyond|excludes?|excluding|excluded|"
    r"free\s+of|clear\s+of|away\s+from|nowhere\s+near)\b"
)

#: How far back a negator can sit and still govern a phrase.
#:
#: "we are not doing any driveway work" puts 15 characters between the negator
#: and the phrase. Too small a window misses ordinary sentences; too large a
#: one lets a negator from an unrelated part of the clause flip something it
#: has nothing to do with. Clause splitting already bounds the damage, so this
#: only has to cover normal English distance within one clause.
_NEGATION_WINDOW = 40


#: What separates two coordinated denials from a double negative.
#:
#: "There is no transmission easement AND no pipeline marker post" is two
#: denials. Scanning back from the second one finds the first one's "no" and
#: reads the pair as a double negative — so a sentence saying there is no
#: pipeline recorded `near_hazardous_pipeline = True`. The existing guard only
#: ignored markers from the SAME fact's negative list, and "no transmission
#: easement" is not one of the pipeline fact's phrases, so nothing caught it.
#:
#: A negator on the far side of a coordinator belongs to that conjunct, not to
#: this one.
_COORDINATOR = re.compile(r"\b(?:and|or|nor)\b|[,;]")


#: A denial that comes AFTER the thing it denies.
#:
#: Negation is read by scanning backwards, which is where English usually puts
#: it. It is not the only place. Somebody correcting a mis-recorded answer
#: reaches for the shape "X is no" — they are naming a question and giving its
#: answer, and the answer lands last:
#:
#:     "only the new bathroom and fuel-gas answers are no"
#:
#: Every backward scan from "new bathroom" finds "only the", concludes the
#: phrase is asserted, and records `adds_bathroom = True` — on the sentence
#: the user typed specifically to say there is no bathroom. The correction made
#: the packet worse than the mistake it was correcting, which is the failure
#: mode that makes a careful user stop being careful.
#:
#: Deliberately anchored to the END of the clause, and deliberately narrow. A
#: bare "no" mid-clause is already handled by `_NEGATORS`; this is only for the
#: answer-shaped tail, where the denial governs everything before it.
_TRAILING_DENIAL = re.compile(
    r"(?:"
    # "…answers are no", "…the answer is no", "…that is no", "…is not"
    r"\b(?:is|are|was|were|remains?|stays?|stayed)\s+(?:still\s+)?"
    r"(?:a\s+)?(?:no|not|none|negative|false|unchanged)"
    # "…: no", "… — no", "… - no"
    r"|[:–—-]\s*(?:no|none|negative)"
    r")"
    r"\s*[.!]?\s*$"
)


def is_denied_by_tail(clause: str) -> bool:
    """
    Does this clause end in a denial that governs what came before it?

    Separate from `is_negated` because it is not about a position: a trailing
    "…are no" denies the whole clause, not the words within some window of it.
    """
    return _TRAILING_DENIAL.search(clause) is not None


#: Verbs whose denial PRESERVES the thing that follows rather than denying it.
#:
#: "That correction does not change the attached garage" is a speaker
#: confirming the garage is attached. The negator governs "change"; "attached"
#: is a property of the object being left alone. Read as a denial it inverts —
#: an attached partial garage conversion was recorded as "a detached,
#: free-standing structure", in the sentence where the applicant said the
#: opposite, twice.
#:
#: Only no-change verbs belong here. Creation and scope verbs must NOT: "we are
#: not adding any new plumbing" and "not moving the kitchen" are exactly the
#: denials the negation rule exists to catch, and both put their verb between
#: the negator and the phrase. The difference is what the denial is ABOUT — a
#: denied addition removes the thing, a denied alteration keeps it.
_PRESERVING_VERB = re.compile(
    r"\b(?:chang(?:e|es|ed|ing)|alter(?:s|ed|ing)?|affect(?:s|ed|ing)?|"
    r"modif(?:y|ies|ied|ying)|impact(?:s|ed|ing)?|touch(?:es|ed|ing)?|"
    r"disturb(?:s|ed|ing)?)\b"
)


def is_negated(
    clause: str,
    match_start: int,
    *,
    ignoring: "list[tuple[int, int]] | None" = None,
    across_coordinator: bool = True,
    preserving_ok: bool = True,
) -> bool:
    """
    Does a negator govern the phrase starting at `match_start`?

    The extractor's negative lists are hand-written literal phrases, so whether
    a denial was understood came down to whether somebody had thought of that
    exact wording. "no second story" was in the list and worked; "not adding a
    second story" was not, and inverted — the positive "second story" matched
    and the fact was recorded TRUE against a user who had just denied it.

    Measured before this existed, six of seven plain denials were stored as
    their opposite, stamped `Provenance.USER`:

        "There's no new kitchen."              -> adds_kitchen = True
        "We are not removing a load-bearing wall." -> removes_... = True
        "It is not a historic district."       -> in_historic_district = True

    That is worse than the floodplain bug it resembles, because there is no
    hedge to notice — the user said the opposite of what was recorded, plainly,
    and the hedging guard structurally cannot reach it.
    """
    lo = max(0, match_start - _NEGATION_WINDOW)
    for m in _NEGATORS.finditer(clause, lo, match_start):
        # A negator that is itself part of another matched phrase is that
        # phrase's own word, not an operator on this one.
        if ignoring and any(a <= m.start() < b for a, b in ignoring):
            continue
        # A negator separated from this phrase by "and"/"or"/a comma is the
        # neighbouring conjunct's own word. Only the negated-NEGATIVE check
        # passes across_coordinator=False: for a positive phrase, a negator
        # before a comma usually still governs it ("no driveway, sidewalk").
        if not across_coordinator and _COORDINATOR.search(clause, m.end(), match_start):
            continue
        # A negator whose verb is a no-change verb denies the CHANGE, not the
        # property. "does not change the attached garage" keeps the garage
        # attached; reading it as a denial says the opposite of the sentence.
        #
        # That reasoning holds only when the fact is a PROPERTY of the
        # building. When the fact IS the work, denying the change is exactly
        # denying the fact, and this exemption inverted three of them:
        #
        #   "nothing touches the right-of-way"       -> rowwork      = True
        #   "nothing affects the exterior walls"     -> envelope     = True
        #   "not disturbing any load-bearing walls"  -> removes_wall = True
        #
        # The last is the one that matters most — a structural claim with a
        # permit consequence, recorded as the opposite of what was typed, and
        # the same shape this function's own docstring calls worse than the
        # floodplain bug. Callers that know they are asking about scope pass
        # `preserving_ok=False`; see `_SCOPE_FACTS` in conversation.py.
        if preserving_ok and _PRESERVING_VERB.search(
            clause, m.end(), match_start
        ):
            continue
        return True
    return False


#: Boundaries a forward-scoped hedge does NOT cross.
#:
#: A contrastive conjunction is the speaker explicitly turning to something
#: they DO know — "no idea about the floodplain, BUT there's definitely no
#: creek" — so the hedge stops there.
_CONTRASTIVE = re.compile(r"\b(?:but|though|however|although)\b")

#: What ends a sentence.
#:
#: Two different jobs were being done by one lookbehind. `(?!\d)` is the one
#: that matters: it keeps "1.5" and "$1,310.00" in one piece, because a decimal
#: point is followed by a digit. `(?<!\d)` said a full stop AFTER a digit is
#: never a boundary, which is a different rule and a wrong one — plenty of
#: sentences end in a number.
#:
#: What it cost, from the 2026-08-28 pass: a homeowner correcting one figure
#: wrote "…the existing house is 1,296 square feet, not 1,310. The detached
#: cottage itself adds exactly 640 square feet." That stayed ONE sentence, so
#: the "not" correcting the number sat in the look-back window of "detached" —
#: and their detached backyard cottage was recorded as attached to the house.
#: The builder then asked whether they were removing load-bearing walls, a
#: question that only makes sense for the attached job it had just invented.
#:
#: A decimal point is never followed by whitespace, so requiring whitespace or
#: end-of-string after a digit separates the two cases exactly.
_BOUNDARY = r"(?:(?<!\d)[.!?;](?!\d)|(?<=\d)[.!?;](?=\s|$))"

#: Sentence boundaries. A hedge does not carry into the next sentence.
_SENTENCE_SPLIT = re.compile(_BOUNDARY)

#: Sentence boundaries, keeping the punctuation. A question mark is evidence.
_SENTENCE_SPLIT_KEEP = re.compile(f"({_BOUNDARY})")

#: A sentence that ASKS rather than states.
#:
#: Interrogatives were being mined for facts like any other sentence, and the
#: result was the worst inversion in the package:
#:
#:     "Can you take the floodplain documentation off the list?"
#:     -> Got it — in or within 100 ft of the 100-year floodplain.
#:
#: The user asked to REMOVE a requirement and the builder recorded the fact
#: that CAUSES it. "Why do I need a tree survey?" put a tree on the lot. Asking
#: about a requirement made it more required, which is why the chat felt like
#: it was not listening — every question made the packet worse.
#:
#: A question is not evidence about the property. It is a request for
#: information about one.
#: Asking, as a question. Scoped to a whole SENTENCE.
_QUESTION_OPENER = re.compile(
    r"^\s*(?:"
    r"why|what|what's|whats|how|when|where|which|who|"
    r"can\s+(?:you|we|i)|could\s+(?:you|we|i)|would\s+(?:you|we|i)|"
    r"will\s+(?:you|it|that)|do\s+i|does\s+(?:that|this|it)|did\s+(?:you|that)|"
    r"is\s+(?:that|this|it|there)\s+(?:really|actually)|"
    r"should\s+i|am\s+i|are\s+we"
    r")\b"
)

#: Question OR request, for callers that only need "is this asking".
_INTERROGATIVE = re.compile(
    r"^\s*(?:"
    r"why|what|what's|whats|how|when|where|which|who|"
    r"can\s+(?:you|we|i)|could\s+(?:you|we|i)|would\s+(?:you|we|i)|"
    r"will\s+(?:you|it|that)|do\s+i|does\s+(?:that|this|it)|did\s+(?:you|that)|"
    r"is\s+(?:that|this|it|there)\s+(?:really|actually)|"
    r"should\s+i|am\s+i|are\s+we|please\s+(?:remove|take|drop|delete)|"
    r"remove\s+the|take\s+.{0,20}\s+off|drop\s+the|delete\s+the"
    r")\b"
)

#: Instructing. Scoped to its own CLAUSE, which is the distinction
#: `statement_sentences` draws and then did not implement.
#:
#: Both scopes shared the pattern above, applied per comma-separated clause —
#: so a relative clause was read as a wh-question and thrown away. "We are
#: converting the garage into a new dwelling unit, WHICH IS a change of use"
#: lost the half that names the change of use, and any sentence with a
#: "which"/"who"/"where" clause lost its facts the same way. A wh-word is only
#: a question when it opens the sentence; after a comma it is a relative
#: pronoun, and the sentence is still telling you something.
_REQUEST = re.compile(
    r"^\s*(?:"
    r"can\s+(?:you|we|i)|could\s+(?:you|we|i)|would\s+(?:you|we|i)|"
    r"please\s+(?:remove|take|drop|delete)|"
    r"remove\s+the|take\s+.{0,20}\s+off|drop\s+the|delete\s+the"
    r")\b"
)


#: A clause about the CONVERSATION rather than about the property.
#:
#: "That correction does not change any flood, tree, utility, or occupancy
#: answer" is somebody scoping their own correction. The nouns in it are
#: category names, not descriptions of the site — and list-negation carry
#: faithfully turned them into per-topic clauses, so a sentence whose entire
#: purpose was to say NOTHING ELSE CHANGED changed the tree answer.
#:
#: Narrow, and deliberately keyed on the meta-noun rather than on the verb.
#: "That correction does not change the attached garage" has the same verb and
#: is a real description — the speaker is telling us the garage is attached —
#: and suppressing it would throw away a correct read. The discriminator is
#: whether the object is an ANSWER or the thing itself.
_ABOUT_THE_ANSWERS = re.compile(
    r"\b(?:chang|affect|alter|modif|impact|touch)\w*\b[^.;]{0,60}?"
    r"\b(?:answers?|responses?|questions?|fields?|entries?)\b"
)


def is_about_the_answers(clause: str) -> bool:
    """Is this clause talking about the intake rather than about the site?"""
    return _ABOUT_THE_ANSWERS.search((clause or "").lower()) is not None


def is_interrogative(sentence: str) -> bool:
    """
    Does this sentence ask for something rather than state something?

    Two signals, either sufficient: it ends in a question mark, or it opens
    with an interrogative or a request. Both are needed — people ask without
    punctuation ("can you remove the tree thing"), and a trailing "?" on an
    otherwise declarative sentence is still somebody checking rather than
    telling.
    """
    text = (sentence or "").strip()
    if not text:
        return False
    return text.endswith("?") or bool(_INTERROGATIVE.match(text.lower()))


def contains_question(text: str) -> bool:
    """Does any sentence in this message ask or request something?"""
    lowered = (text or "").lower()
    if "?" in lowered:
        return True
    parts = _SENTENCE_SPLIT_KEEP.split(lowered)
    return any(
        is_interrogative(parts[i]) for i in range(0, len(parts), 2) if parts[i].strip()
    )


def statement_sentences(lowered: str) -> str:
    """
    The message with its questions and requests removed.

    Two different scopes, because questions and requests behave differently.

    A QUESTION takes its whole sentence: "Do I need a tree survey?" contains no
    claim anywhere in it. Sentence-scoped rather than message-scoped, so "Do I
    need a tree survey? There is a big pecan out front." still records the
    pecan — asking and then answering in the same breath is ordinary.

    A REQUEST takes only its own clause: "remove the tree thing, there are no
    big trees" is an instruction followed by the reason for it, and dropping
    the sentence would throw away the correction the user came to make. That
    was the first version of this, and it silently lost exactly the sentences
    somebody types when the builder has got something wrong.
    """
    parts = _SENTENCE_SPLIT_KEEP.split(lowered)
    kept: list[str] = []
    # split() with a capture group yields [text, delim, text, delim, ..., text]
    for i in range(0, len(parts), 2):
        body = parts[i]
        delim = parts[i + 1] if i + 1 < len(parts) else ""
        # A question takes its whole sentence, punctuated or not.
        # Questions only. A REQUEST must not take the sentence with it —
        # "remove the tree thing, there are no big trees" is an instruction
        # followed by the reason for it, and dropping the sentence throws away
        # the correction the user came to make.
        if (body + delim).strip().endswith("?") or _QUESTION_OPENER.match(
            body.strip().lower()
        ):
            continue
        # A request takes only its own clause.
        # A request takes only its own clause, and so does a clause that is
        # about the intake rather than about the property.
        #
        # The meta test runs on the WHOLE sentence before the comma split,
        # because the split is what separates "does not change any" from the
        # word "answer" and leaves each topic looking like a bare claim.
        if is_about_the_answers(body):
            continue
        clauses_kept = [
            c for c in re.split(r"(?<!\d),(?!\d)", body)
            if c.strip() and not _REQUEST.match(c.strip().lower())
        ]
        if clauses_kept:
            kept.append(",".join(clauses_kept) + (delim if delim in ".;" else "."))
    return " ".join(s for s in kept if s.strip(" ."))


def asserting_clauses(lowered: str, *, for_quantity: bool = False) -> list[str]:
    """
    The clauses that actually assert something, with hedges scoped forward.

    Clause-local hedging is not enough on its own. "I'd have to dig the deed
    out of the safe deposit box to tell you for certain, the listing said 1992"
    puts the admission in one clause and the number in the next, so a
    clause-local rule reads the second half as a plain statement and records
    1992 as user-stated fact. In New York that number decides whether an ACP-5
    asbestos investigation is required — the cutoff is 1987 — so a
    half-remembered listing figure quietly answers a regulatory question the
    speaker has just said they cannot answer.

    English scopes that hedge forward, and so does this: once a sentence admits
    ignorance, the rest of that sentence is suppressed too. It resumes at a
    contrastive conjunction, because that is the speaker signalling they have
    turned to something they are sure of, and it resets at the next sentence.
    """
    out: list[str] = []
    test = hedges_quantity if for_quantity else admits_ignorance

    for sentence in _SENTENCE_SPLIT.split(lowered):
        pieces = re.split(
            r"(\bbut\b|\bthough\b|\bhowever\b|\balthough\b)", sentence
        )

        # A hedge introduced BY a contrastive retracts what came before it.
        #
        # Forward scoping alone reads "There's an oak out front but I'm not
        # sure it's big enough to matter" as an assertion followed by an
        # unrelated doubt, and records the tree. English does the opposite:
        # "X but I'm not sure" is a speaker taking X back. The contrastive was
        # resetting the hedge in one direction only, which is right for "no
        # idea about the floodplain BUT there's definitely no creek" — a turn
        # toward something known — and exactly wrong here, where it turns
        # toward something doubted.
        #
        # So the direction is decided by what follows the conjunction, not by
        # the conjunction itself.
        retracts_backward = any(
            _CONTRASTIVE.fullmatch(pieces[i].strip())
            and i + 1 < len(pieces)
            and test(pieces[i + 1])
            for i in range(len(pieces))
        )
        if retracts_backward:
            continue

        hedged = False
        # Per sentence, so an appositive measurement can only ever attach to a
        # noun in its own sentence.
        this_sentence: list[str] = []
        for piece in pieces:
            if _CONTRASTIVE.fullmatch(piece.strip()):
                hedged = False  # the speaker has turned to what they DO know
                continue
            # Comma splitting is what scopes hedges and negations, and it is
            # also what severs a list denial from the negator that governs it.
            # `carry_list_negation` re-attaches the head to the items without
            # widening the scope of anything else.
            raw = [c.strip() for c in re.split(r"(?<!\d),(?!\d)", piece)]
            for clause in carry_list_negation(raw):
                if not clause:
                    continue
                if test(clause):
                    hedged = True
                    continue
                if not hedged:
                    this_sentence.append(clause)
        out.extend(
            carry_appositive_measurement(this_sentence)
            if for_quantity
            else this_sentence
        )
    return out
