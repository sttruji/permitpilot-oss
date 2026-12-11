"""
Shared vocabulary for city GIS lookups, and one honest ArcGIS query.

Every jurisdiction's parcel/zoning integration is its own module — the service,
the spatial reference and the schema differ per city and nothing about San
José's transfers to Austin. What DOES transfer is how a lookup is allowed to
fail, and that is what lives here.

Why the status enum exists
--------------------------
`except Exception: return None` collapses five situations into one value: the
service is gone, the schema changed, the request timed out, the network is
down, and *there is genuinely nothing here*. Only the last is a fact about the
applicant's property. The other four are facts about us.

San José's integration had been dead for an unknown period precisely because
that distinction did not exist. ArcGIS answers an unknown service with **HTTP
200 and an error body**, so `raise_for_status()` passed, `features` was absent,
and every scan reported "Zone: unknown. Lot area: unknown. APN: unknown." at
`status="present"` and 0.9 confidence — the query having happened reported as
though it were the answer.

So: a status, not a None, and the body is read rather than just the status
code.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

import requests

DEFAULT_TIMEOUT = 10


class LookupStatus(str, Enum):
    OK = "ok"
    #: The service answered and there is genuinely nothing at this location.
    NOT_FOUND = "not_found"
    #: The service could not be reached, refused, or answered with an error.
    #: NOT the same as NOT_FOUND, and the whole reason this enum exists.
    UNAVAILABLE = "unavailable"
    #: Several records matched and they disagree — a multi-unit address where
    #: each unit carries its own parcel. Picking the first gives a complete,
    #: confident answer about somebody else's property, which is worse than no
    #: answer at all.
    AMBIGUOUS = "ambiguous"


@dataclass(frozen=True)
class LookupResult:
    status: LookupStatus
    data: dict[str, Any] = field(default_factory=dict)
    #: Human-readable reason, present on anything that is not OK.
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.status is LookupStatus.OK

    @property
    def unavailable(self) -> bool:
        return self.status is LookupStatus.UNAVAILABLE


def fetch_json(
    url: str,
    params: dict,
    *,
    city: str,
    timeout: int = DEFAULT_TIMEOUT,
    headers: dict | None = None,
) -> tuple[LookupStatus, Any, str]:
    """
    One JSON GET, with transport failures separated from empty answers.

    The generic half of `arcgis_query`, for services that are not ArcGIS — New
    York's GeoSearch and its Socrata open-data endpoints both return plain
    JSON with no `error` envelope. Returns the payload untouched: what counts
    as "found nothing" is the caller's judgement, because a Socrata query with
    no rows and a GeoSearch with no features do not look alike.
    """
    try:
        resp = requests.get(url, params=params, timeout=timeout, headers=headers or {})
    except requests.RequestException as exc:
        return (
            LookupStatus.UNAVAILABLE,
            None,
            f"could not reach {city} GIS ({type(exc).__name__})",
        )

    if resp.status_code != 200:
        # A 403 with an HTML body is the gateway refusing the request before
        # the dataset ever sees it, and it does NOT say why. Measured against
        # DataSF: the same 403 is returned for a rate-limited caller and for a
        # query shape the WAF dislikes — `$select` on the parcel dataset is
        # rejected in any form, while the `::number` cast beside it is fine.
        #
        # So this says what is observable and stops. The first two diagnoses
        # written here were "rate limited" and "the cast is rejected"; both
        # were confident and both were wrong, and a message that names a cause
        # it cannot know sends the next reader to the wrong place.
        gateway_refusal = resp.status_code == 403 and "html" in (
            resp.headers.get("content-type") or ""
        )
        detail = (
            f"{city} open data refused the request at the gateway (HTTP 403, "
            f"HTML body). That is either rate limiting — set SOCRATA_APP_TOKEN "
            f"to raise the limit — or a query shape it rejects. The body does "
            f"not distinguish them."
            if gateway_refusal
            else f"{city} GIS returned HTTP {resp.status_code}"
        )
        return (LookupStatus.UNAVAILABLE, None, detail)

    try:
        body = resp.json()
    except ValueError:
        return (
            LookupStatus.UNAVAILABLE,
            None,
            f"{city} GIS returned a non-JSON body",
        )

    # Socrata reports a rejected query as a JSON OBJECT with `error: true`,
    # where a successful one is a LIST. Checking the shape is what keeps a
    # malformed filter from reading as "no such lot".
    if isinstance(body, dict) and (body.get("error") or body.get("errorCode")):
        message = body.get("message") or body.get("errorCode") or "unknown error"
        return (LookupStatus.UNAVAILABLE, None, f"{city} GIS error: {message}")

    return (LookupStatus.OK, body, "")


def arcgis_query(
    url: str,
    params: dict,
    *,
    city: str,
    timeout: int = DEFAULT_TIMEOUT,
) -> LookupResult:
    """
    One ArcGIS query, with the failure modes kept apart.

    ArcGIS returns HTTP 200 with an `error` object for a bad service name, a
    bad layer, a malformed where-clause and a rejected query alike. Checking
    the status code alone is what let a dead endpoint look like an empty one
    for as long as it did, so the body is checked too.
    """
    try:
        resp = requests.get(url, params={"f": "json", **params}, timeout=timeout)
    except requests.RequestException as exc:
        return LookupResult(
            LookupStatus.UNAVAILABLE,
            detail=f"could not reach {city} GIS ({type(exc).__name__})",
        )

    if resp.status_code != 200:
        return LookupResult(
            LookupStatus.UNAVAILABLE,
            detail=f"{city} GIS returned HTTP {resp.status_code}",
        )

    try:
        body = resp.json()
    except ValueError:
        return LookupResult(
            LookupStatus.UNAVAILABLE,
            detail=f"{city} GIS returned a non-JSON body",
        )

    if isinstance(body, dict) and "error" in body:
        message = (body["error"] or {}).get("message", "unknown error")
        return LookupResult(
            LookupStatus.UNAVAILABLE, detail=f"{city} GIS error: {message}"
        )

    features = body.get("features") or []
    if not features:
        return LookupResult(LookupStatus.NOT_FOUND, detail="no matching feature")

    return LookupResult(LookupStatus.OK, data={"features": features})


def socrata_headers() -> dict[str, str]:
    """
    The app-token header, when one is configured.

    Free, carries no permissions, and exists only so Socrata can attribute
    requests for rate limiting. Both San Francisco's parcel dataset and New
    York's PLUTO are Socrata, so both read it from one place. Absent is a
    supported state — the lookups work, they are throttled sooner, and a
    throttled lookup reports UNAVAILABLE rather than inventing an answer.
    """
    from app.core.config import settings

    token = (getattr(settings, "socrata_app_token", "") or "").strip()
    return {"X-App-Token": token} if token else {}


def escape_sql(value: str) -> str:
    """Single quotes are the only metacharacter an ArcGIS where-clause needs."""
    return value.replace("'", "''")
