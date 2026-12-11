"""Subscription tier configuration and scan quota helpers."""
from __future__ import annotations

import os
from typing import Any, Dict, Optional

# Repriced 2026-08-16 alongside the à la carte cut ($25/$50 -> $10/$17.50).
#
# The tiers had to move. They were priced against a $25 light scan, and dropping
# that floor 60% while leaving them alone INVERTED the Starter tier: $59 for 5
# scans is $11.80 each, against a $10 scan anyone can buy without subscribing.
# Pro's discount fell to 1%. A subscription that costs more per scan than the
# thing it is a discount on is not a weak offer, it is a broken one.
#
# Scaling all three by the same 0.40 factor the light scan took keeps the
# discount curve that already existed (53/60/69% off light -> 52/59/67%) and
# keeps the ladder monotonic, each tier strictly cheaper per scan than the one
# below it:
#
#   tier      scans   /mo   $/scan   vs $10 light   vs $17.50 deep   breakeven
#   Starter       5   $24    $4.80        52%             73%         3 scans
#   Pro          12   $49    $4.08        59%             77%         5 scans
#   Studio       30   $99    $3.30        67%             81%        10 scans
#
# Annual stays at 10x monthly (two months free).
#
# WARNING — the price_id defaults below are NOT covered by
# pricing_config_warnings(). That function checks the per-scan Prices only, so
# a subscription Price ID that still points at the old $59/$119/$229 objects
# bills the old amount while this table advertises the new one, silently and
# with nothing on /health to catch it. The amounts above and the IDs below must
# be changed in the SAME commit.
TIERS: Dict[str, Dict[str, Any]] = {
    "starter": {
        "name": "Starter",
        "scans": 5,
        "price_monthly": 2400,
        "price_annual": 24000,
        "price_id_monthly": os.environ.get("STRIPE_STARTER_MONTHLY_PRICE_ID", "price_1U5BQu1Jevz5ZpiHtBZ2mplC"),
        "price_id_annual": os.environ.get("STRIPE_STARTER_YEARLY_PRICE_ID", "price_1U5BUd1Jevz5ZpiHobqwHwJB"),
        "features": [
            "5 scans / month",
            "Light & deep scans",
            "1-month rollover on unused scans",
            "PDF export",
            "Scan history",
        ],
    },
    "pro": {
        "name": "Pro",
        "scans": 12,
        "price_monthly": 4900,
        "price_annual": 49000,
        "price_id_monthly": os.environ.get("STRIPE_PRO_MONTHLY_PRICE_ID", "price_1U5BVK1Jevz5ZpiHBfZOsGNg"),
        "price_id_annual": os.environ.get("STRIPE_PRO_YEARLY_PRICE_ID", "price_1U5BXT1Jevz5ZpiH89J4O9NE"),
        "features": [
            "12 scans / month",
            "Light & deep scans",
            "1-month rollover on unused scans",
            "PDF export",
            "Scan history",
            "Priority processing",
        ],
    },
    "studio": {
        "name": "Studio",
        "scans": 30,
        "price_monthly": 9900,
        "price_annual": 99000,
        "price_id_monthly": os.environ.get("STRIPE_STUDIO_MONTHLY_PRICE_ID", "price_1U5BZq1Jevz5ZpiHpVhWRCID"),
        "price_id_annual": os.environ.get("STRIPE_STUDIO_YEARLY_PRICE_ID", "price_1U5BjM1Jevz5ZpiHmXUzYC2F"),
        "features": [
            "30 scans / month",
            "Light & deep scans",
            "1-month rollover on unused scans",
            "PDF export",
            "Scan history",
            "Priority processing",
            "Team access (coming soon)",
        ],
    },
}

_PRICE_TO_TIER: Dict[str, str] = {
    price_id: tier
    for tier, cfg in TIERS.items()
    for price_id in (cfg["price_id_monthly"], cfg["price_id_annual"])
}


def tier_for_price_id(price_id: str) -> Optional[str]:
    return _PRICE_TO_TIER.get(price_id)


def scans_for_tier(tier: str) -> int:
    return TIERS.get(tier, {}).get("scans", 0)


def tier_config(tier: str) -> Optional[Dict[str, Any]]:
    return TIERS.get(tier)
