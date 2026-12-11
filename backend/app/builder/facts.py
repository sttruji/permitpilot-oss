"""
Facts and where they came from.

Every value the builder knows about a project carries its provenance. This is
not bookkeeping — it is the load-bearing distinction in the whole package.

"The lot is 7,405 sq ft" and "I assumed the lot is 7,405 sq ft" produce
identical FAR math and completely different permits. The first is a submittal.
The second is a rejection with the applicant's name on it. A builder that
cannot tell the operator which of its numbers it invented is worse than no
builder, because it launders a guess into something that looks surveyed.

Provenance also does double duty for the tuning loop. When a generated packet
is graded and the grader misses something, the first question is always "did
the builder actually know that, or did it assume it?" — and `ASSUMED` facts are
where the builder's own errors concentrate. See `defects.py`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterator, Optional


class Provenance:
    """
    How a fact came to be known, ordered weakest to strongest.

    Ordering matters: `FactSheet.set` refuses to overwrite a stronger source
    with a weaker one, so a user-stated lot area is never silently clobbered by
    a later assumption.
    """

    ASSUMED = "assumed"      # the builder made it up to keep moving
    DERIVED = "derived"      # computed from other facts (carries their weakness)
    CALCULATED = "calculated"  # computed only from trusted source facts
    GIS = "gis"              # pulled from a public dataset
    DOCUMENT = "document"    # read off a document the user uploaded
    USER = "user"            # the user stated it

    ORDER = (ASSUMED, DERIVED, CALCULATED, GIS, DOCUMENT, USER)

    #: Sources that are safe to put in front of a plan reviewer without a
    #: caveat. Anything outside this set has to be confirmed before submittal.
    TRUSTED = frozenset({CALCULATED, GIS, DOCUMENT, USER})

    @classmethod
    def rank(cls, source: str) -> int:
        try:
            return cls.ORDER.index(source)
        except ValueError:
            return -1

    @classmethod
    def is_trusted(cls, source: str) -> bool:
        return source in cls.TRUSTED


@dataclass(frozen=True)
class Fact:
    """One known value, its source, and the note explaining it."""

    key: str
    value: Any
    source: str
    note: str = ""
    recorded_at: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc)
    )

    @property
    def is_trusted(self) -> bool:
        return Provenance.is_trusted(self.source)

    def describe(self) -> str:
        """Human-readable, provenance always visible."""
        label = "" if self.is_trusted else f" ({self.source})"
        return f"{self.value}{label}"


class FactSheet:
    """
    The mutable set of things known about one project.

    Deliberately not a plain dict. Two behaviours justify the wrapper:

      1. `set` will not downgrade. A USER fact survives every later ASSUMED
         write without the caller having to remember to check.
      2. `untrusted()` enumerates exactly what has to be confirmed before the
         packet is submittable, which is what the UI's "confirm these" list and
         the pre-submittal gate both read.
    """

    def __init__(self) -> None:
        self._facts: dict[str, Fact] = {}

    def set(
        self,
        key: str,
        value: Any,
        source: str,
        note: str = "",
    ) -> Fact:
        """
        Record a fact, refusing to weaken one already known.

        Returns the fact now in force — which may be the *existing* one if the
        write was a downgrade. Callers that care should compare identity.
        """
        existing = self._facts.get(key)
        if existing is not None and Provenance.rank(source) < Provenance.rank(
            existing.source
        ):
            return existing
        fact = Fact(key=key, value=value, source=source, note=note)
        self._facts[key] = fact
        return fact

    def get(self, key: str, default: Any = None) -> Any:
        fact = self._facts.get(key)
        return default if fact is None else fact.value

    def fact(self, key: str) -> Optional[Fact]:
        return self._facts.get(key)

    def known(self, key: str) -> bool:
        return key in self._facts

    def source_of(self, key: str) -> Optional[str]:
        fact = self._facts.get(key)
        return None if fact is None else fact.source

    def untrusted(self) -> tuple[Fact, ...]:
        """Facts that must be confirmed before anything is submitted."""
        return tuple(
            f for f in self._facts.values() if not f.is_trusted
        )

    def __contains__(self, key: object) -> bool:
        return key in self._facts

    def __iter__(self) -> Iterator[Fact]:
        return iter(self._facts.values())

    def __len__(self) -> int:
        return len(self._facts)

    def as_dict(self) -> dict[str, Any]:
        return {k: f.value for k, f in self._facts.items()}

    def to_payload(self) -> list[dict[str, Any]]:
        return [
            {
                "key": f.key,
                "value": f.value,
                "source": f.source,
                "trusted": f.is_trusted,
                "note": f.note,
            }
            for f in self._facts.values()
        ]
