"""
Per-jurisdiction scan pricing.

One place that answers two questions:
  - which Stripe Price should this checkout use?
  - what should the UI tell the user it costs?

Keeping both in the same table is deliberate. When the displayed price and the
charged price live in different files they drift, and the user finds out at the
Stripe checkout page.

**Austin launch pricing is an experiment.** San José sells at the standard
tier; Austin sells at $5 light / $7.50 deep — just above our per-scan compute
cost. The hypothesis under test is that price, not product fit, is what limits
conversion. The complimentary onboarding scan is unaffected in both markets:
a new user's first scan is still free, so an Austin user's realistic path is
free → $5, not $5 → $5.

Adding a jurisdiction means adding a row here and two Stripe Price objects.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..agents.jurisdictions import (
    AUSTIN,
    NYC,
    SAN_FRANCISCO,
    SAN_JOSE,
    normalize as normalize_jurisdiction,
)
from ..core.config import settings

LIGHT = "light"
DEEP = "deep"


@dataclass(frozen=True)
class ScanPricing:
    """Display amounts (USD cents) for one jurisdiction's scan tiers."""
    light_cents: int
    deep_cents: int


# Display prices. These must match the amounts on the corresponding Stripe
# Price objects — Stripe is the source of truth for what is actually charged,
# and `verify_pricing_config()` exists so a mismatch is a startup-time
# discovery rather than a customer-facing one.
_PRICING: dict[str, ScanPricing] = {
    # Standard tier, cut from $25/$50 on 2026-08-16. The deep premium went with
    # it — 2.00x the light price before, 1.75x now — so deep carries less of the
    # margin than it used to while still being the more expensive scan to run.
    SAN_JOSE: ScanPricing(light_cents=1000, deep_cents=1750),   # $10 / $17.50
    AUSTIN:   ScanPricing(light_cents=500,  deep_cents=750),    # $5  / $7.50
    # NYC and San Francisco have no Stripe Prices of their own, so their
    # checkouts fall back to the San José Price IDs and are charged whatever
    # those charge. That is why all three move together and why neither can be
    # repriced alone: the number below is not an independent decision, it is a
    # restatement of what San José bills. Minting NYC or SF Prices is what makes
    # them independent — until then, editing either line in isolation creates
    # exactly the display-vs-charge drift this module exists to prevent.
    #
    # Note this shrinks the Austin gap from 5.0x below standard to 2.0x. The
    # near-cost experiment still runs, but its signal is weaker than it was.
    NYC:           ScanPricing(light_cents=1000, deep_cents=1750),  # $10 / $17.50
    SAN_FRANCISCO: ScanPricing(light_cents=1000, deep_cents=1750),  # $10 / $17.50
}

_DEFAULT_PRICING = _PRICING[SAN_JOSE]

# Per-jurisdiction Stripe Price ID settings, as (light_attr, deep_attr).
# A jurisdiction absent here — or present with unset values — falls back to the
# San José IDs. Keyed rather than branched so a fourth market is a row, not
# another `if`.
_PRICE_ID_SETTINGS: dict[str, tuple[str, str]] = {
    AUSTIN: ("stripe_austin_light_price_id", "stripe_austin_deep_price_id"),
    NYC:    ("stripe_nyc_light_price_id", "stripe_nyc_deep_price_id"),
    SAN_FRANCISCO: ("stripe_sf_light_price_id", "stripe_sf_deep_price_id"),
}

# Optional env overrides for the DISPLAYED amounts, so changing a market's price
# is a config change rather than a code change. 0 means "use the table above".
# San José is included even though it has no market-specific Price ID settings,
# because its amount is just as hardcoded as anyone else's.
_DISPLAY_CENTS_SETTINGS: dict[str, tuple[str, str]] = {
    SAN_JOSE: ("stripe_light_cents", "stripe_deep_cents"),
    AUSTIN:   ("stripe_austin_light_cents", "stripe_austin_deep_cents"),
    NYC:      ("stripe_nyc_light_cents", "stripe_nyc_deep_cents"),
    SAN_FRANCISCO: ("stripe_sf_light_cents", "stripe_sf_deep_cents"),
}


def pricing_for(jurisdiction: str | None) -> ScanPricing:
    """
    Display pricing for a jurisdiction; San José amounts as the fallback.

    An env override wins over the table when set, per tier independently — a
    market can move its light price without touching deep.
    """
    slug = normalize_jurisdiction(jurisdiction)
    base = _PRICING.get(slug, _DEFAULT_PRICING) if slug else _DEFAULT_PRICING

    attrs = _DISPLAY_CENTS_SETTINGS.get(slug or "")
    if not attrs:
        return base
    light = getattr(settings, attrs[0], 0) or base.light_cents
    deep = getattr(settings, attrs[1], 0) or base.deep_cents
    if (light, deep) == (base.light_cents, base.deep_cents):
        return base
    return ScanPricing(light_cents=light, deep_cents=deep)


def scan_price_cents(jurisdiction: str | None, scan_type: str) -> int:
    """Display amount in USD cents for one (jurisdiction, scan_type)."""
    p = pricing_for(jurisdiction)
    return p.deep_cents if scan_type == DEEP else p.light_cents


def scan_price_id(jurisdiction: str | None, scan_type: str) -> str:
    """
    Resolve the Stripe Price ID for a (jurisdiction, scan_type).

    A jurisdiction with its own Price IDs uses them; anything else — including
    a jurisdiction whose env vars are unset — falls back to the San José IDs.
    That fallback is intentional: an unconfigured price should charge the
    standard rate (an over-charge we'd refund) rather than 503 the checkout or,
    worse, silently hand out free scans.
    """
    slug = normalize_jurisdiction(jurisdiction)
    is_deep = scan_type == DEEP

    attrs = _PRICE_ID_SETTINGS.get(slug or "")
    if attrs:
        price_id = getattr(settings, attrs[1] if is_deep else attrs[0], "")
        if price_id:
            return price_id

    return (
        settings.stripe_deep_price_id if is_deep
        else settings.stripe_light_price_id
    )


def pricing_config_warnings() -> list[str]:
    """
    Non-fatal configuration problems, surfaced on /health so a missing
    per-market price is visible in prod without taking checkout down.

    A warning fires only where the fallback would actually change what the
    customer pays. NYC currently displays the San José amounts precisely
    because it bills at the San José rate, so an unset NYC price is a
    to-do rather than a discrepancy — but it is still worth seeing on /health,
    since minting the Prices without updating `_PRICING` would reintroduce the
    drift.
    """
    warnings: list[str] = []
    if not settings.stripe_light_price_id:
        warnings.append("stripe_light_price_id unset")
    if not settings.stripe_deep_price_id:
        warnings.append("stripe_deep_price_id unset")

    for slug, (light_attr, deep_attr) in _PRICE_ID_SETTINGS.items():
        displayed = _PRICING.get(slug)
        differs = displayed is not None and displayed != _DEFAULT_PRICING
        for tier, attr in (("light", light_attr), ("deep", deep_attr)):
            if getattr(settings, attr, ""):
                continue
            if differs:
                warnings.append(
                    f"{attr} unset — {slug} {tier} scans bill at the San José "
                    f"rate while the UI advertises a different price"
                )
            else:
                warnings.append(
                    f"{attr} unset — {slug} {tier} scans bill at the San José "
                    f"rate (matches the advertised price; no drift)"
                )

    # The half-configured state, and the only one that can silently overcharge
    # or undercharge: a market-specific Stripe Price is live, so the customer is
    # billed whatever that Price says, while the UI still shows the hardcoded
    # default because nobody set the matching display amount. Before the display
    # amounts were configurable this was undetectable — the only fix was
    # remembering to edit Python, which is exactly what does not happen at 2am.
    for slug, (light_id, deep_id) in _PRICE_ID_SETTINGS.items():
        cents_attrs = _DISPLAY_CENTS_SETTINGS.get(slug)
        if not cents_attrs:
            continue
        for tier, id_attr, cents_attr in (("light", light_id, cents_attrs[0]),
                                          ("deep", deep_id, cents_attrs[1])):
            if getattr(settings, id_attr, "") and not getattr(settings, cents_attr, 0):
                warnings.append(
                    f"{id_attr} is set but {cents_attr} is not — {slug} {tier} "
                    f"scans are billed at that Stripe Price while the UI shows "
                    f"the built-in default. Set {cents_attr} to the Price amount."
                )
    return warnings
