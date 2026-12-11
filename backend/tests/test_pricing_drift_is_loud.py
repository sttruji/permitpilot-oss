"""
A customer must not be charged an amount the page did not show them.

`_PRICING` holds what the UI displays; Stripe Price objects hold what is
actually charged. They are two systems and they drift the moment somebody sets
one without the other. The half-configured state that matters is a market with
a display amount of its own and no Price ID: checkout falls back to the
standard Price and the customer pays the standard rate while reading the
market's rate.

That is live for Austin right now. The $5 / $7.50 Prices exist in live Stripe,
correctly tagged. Whether they APPLY depends on STRIPE_AUSTIN_LIGHT_PRICE_ID
and STRIPE_AUSTIN_DEEP_PRICE_ID being set in the runtime environment — and
Austin is the launch market whose entire point is the discount.

`pricing_config_warnings()` has always detected this. It was only ever surfaced
on /health, which is read by somebody who already suspects something. It is now
also logged at boot, at ERROR for the drifting case, so it lands in the deploy
log the moment it becomes true.
"""

import pytest

from app.services.pricing import (
    _PRICING,
    _PRICE_ID_SETTINGS,
    pricing_config_warnings,
    scan_price_id,
)

DRIFT_PHRASE = "while the UI advertises a different price"


def test_a_market_that_prices_itself_differently_is_flagged_when_unset(monkeypatch):
    """
    Austin displays its own amount. With no Price ID it bills the standard
    rate, and that is the warning that has to be loud.
    """
    from app.core.config import settings

    monkeypatch.setattr(settings, "stripe_austin_light_price_id", "", raising=False)
    monkeypatch.setattr(settings, "stripe_austin_deep_price_id", "", raising=False)

    drifting = [w for w in pricing_config_warnings() if DRIFT_PHRASE in w]
    assert any("austin" in w for w in drifting), (
        "Austin prices itself below standard; an unset Price ID there is a "
        "customer paying more than the page showed"
    )


def test_a_market_at_the_standard_rate_is_not_flagged_as_drift(monkeypatch):
    """
    NYC displays the standard amount precisely because it bills at it. An
    unset Price ID there is a to-do, not a discrepancy, and calling it drift
    would train people to ignore the real one.
    """
    from app.core.config import settings

    monkeypatch.setattr(settings, "stripe_nyc_light_price_id", "", raising=False)
    monkeypatch.setattr(settings, "stripe_nyc_deep_price_id", "", raising=False)

    drifting = [w for w in pricing_config_warnings() if DRIFT_PHRASE in w]
    assert not any("nyc" in w for w in drifting)


def test_setting_the_price_id_clears_the_drift(monkeypatch):
    """The fix is one env var, and the check has to notice it."""
    from app.core.config import settings

    monkeypatch.setattr(
        settings, "stripe_austin_light_price_id", "price_live_example", raising=False
    )
    monkeypatch.setattr(
        settings, "stripe_austin_deep_price_id", "price_live_example2", raising=False
    )

    drifting = [w for w in pricing_config_warnings() if DRIFT_PHRASE in w]
    assert not any("austin" in w for w in drifting)


def test_startup_logs_pricing_drift_as_an_error():
    """
    On /health only, this is found by somebody already looking. In the deploy
    log it is found the moment it becomes true.
    """
    import inspect

    import main

    source = inspect.getsource(main._audit_security_config)
    assert "pricing_config_warnings" in source
    assert "pricing-audit" in source
    assert DRIFT_PHRASE in source, (
        "the drifting case must be the one raised to ERROR — logging every "
        "pricing note at ERROR trains people to ignore all of them"
    )


@pytest.mark.parametrize("slug", sorted(_PRICE_ID_SETTINGS))
def test_every_market_with_price_id_settings_has_a_display_amount(slug):
    """
    Two tables that must agree. A market configurable in one and absent from
    the other is a market whose charged and displayed prices cannot be
    compared at all.
    """
    assert slug in _PRICING, (
        f"{slug} has Price ID settings but no entry in _PRICING, so no "
        f"displayed amount exists to check the charge against"
    )


def test_a_launch_market_always_resolves_to_some_price_id(monkeypatch):
    """
    Falling back to the standard Price is the documented behaviour and is
    survivable. Resolving to nothing is a 500 at checkout.
    """
    from app.core.config import settings

    monkeypatch.setattr(settings, "stripe_light_price_id", "price_test_light")
    monkeypatch.setattr(settings, "stripe_deep_price_id", "price_test_deep")
    for slug in ("austin", "nyc"):
        for tier in ("light", "deep"):
            assert scan_price_id(slug, tier), f"{slug}/{tier} resolves to no Price ID"
