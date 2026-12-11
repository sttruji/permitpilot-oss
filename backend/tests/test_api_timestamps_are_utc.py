"""
Every timestamp leaving the API says which timezone it is in.

From the 2026-08-25 QA handoff: "Review and handoff dates displayed August 26
while the local Central-time test was still August 25", and separately the
project list showed the 25th while reviews created minutes later showed the
26th. Two surfaces, two answers, one instant.

The columns are `DateTime(timezone=True)`, but SQLite has no native timezone
type, so what comes back is naive even though `_utcnow` wrote it as UTC. From
there it went two ways: schema fields typed `str` coerced through `str()` into
"2026-08-18 20:50:43.289224" — space separated, no offset, which a browser
parses as LOCAL — while some raw dict endpoints passed through `_as_utc` first
and some called `.isoformat()` straight on the column.

Naive is ASSUMED UTC here, which is what every writer in this codebase does.
"""

from datetime import datetime, timezone

import pytest

from app.models.builder import utc_iso
from app.schemas import ReviewStatusResponse, ScanHistoryEntry

NAIVE = datetime(2026, 8, 26, 2, 54, 42, 403260)          # what SQLite returns
AWARE = datetime(2026, 8, 26, 2, 54, 42, tzinfo=timezone.utc)


@pytest.mark.parametrize("value", [NAIVE, AWARE])
def test_raw_endpoints_render_utc_with_a_z(value):
    rendered = utc_iso(value)
    assert rendered.endswith("Z"), rendered
    assert "T" in rendered, "a space separator is not ISO-8601 and parses as local"


def test_utc_iso_passes_none_through():
    assert utc_iso(None) is None


@pytest.mark.parametrize("value", [NAIVE, AWARE])
def test_schema_timestamps_render_utc_with_a_z(value):
    response = ReviewStatusResponse(
        review_id="r", status="completed", created_at=value, updated_at=value
    )
    assert response.created_at.endswith("Z")
    assert response.updated_at.endswith("Z")


def test_a_naive_timestamp_is_not_shifted_only_labelled():
    """
    Assuming UTC must not move the clock. If a naive 02:54 became 02:54 in some
    other zone the date would still be wrong, just differently.
    """
    assert utc_iso(NAIVE).startswith("2026-08-26T02:54:42")


def test_the_two_surfaces_that_disagreed_now_agree():
    """
    The project list already went through `_as_utc`; the review list did not.
    That is why one said the 25th and the other the 26th for the same evening.
    """
    from_schema = ReviewStatusResponse(
        review_id="r", status="completed", created_at=NAIVE, updated_at=NAIVE
    ).created_at
    from_raw = utc_iso(NAIVE)
    assert from_schema == from_raw


def test_history_entries_carry_it_too():
    entry = ScanHistoryEntry(scan_number=1, completed_at=NAIVE)
    assert entry.completed_at.endswith("Z")


def test_an_already_formatted_string_is_left_alone():
    """The validator runs before coercion and must not mangle a real string."""
    response = ReviewStatusResponse(
        review_id="r", status="completed",
        created_at="2026-08-26T02:54:42Z", updated_at="2026-08-26T02:54:42Z",
    )
    assert response.created_at == "2026-08-26T02:54:42Z"
