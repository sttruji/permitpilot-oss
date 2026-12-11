"""
Which cities the builder is OPEN in, as opposed to which it has rules for.

Two questions that were one variable until now:

  supported_jurisdictions()  "is this city's code written and correct"
  offered_jurisdictions()    "do we put this city in front of a homeowner"

For launch the second answer is Austin and New York — the two driven end to end
by a tester, repeatedly, in both the builder and the scanner. San Francisco and
San José keep their rules, their registrations, and their place in every
cross-city sweep in this suite. They are held back from the menu, not deleted.

The failure this file is guarding against is the obvious implementation:
narrowing `supported_jurisdictions()` itself. That would have worked, and it
would silently have stopped running `test_the_payload_never_carries_another_
citys_prose`, `test_opening_message_is_jurisdiction_specific` and the handoff
sweep against San Francisco and San José — on the day their coverage matters
most, which is the day before we turn them back on.
"""

import pytest

from app.builder.jurisdictions import (
    LAUNCH_JURISDICTIONS,
    NotYetLaunched,
    UnsupportedJurisdiction,
    UnsupportedPermitType,
    builder_options,
    builder_permit_types,
    offered_jurisdictions,
    require_offered_pair,
    require_supported_pair,
    supported_jurisdictions,
)

HELD_BACK = ("san_francisco", "san_jose")


def test_the_menu_is_austin_and_new_york():
    assert offered_jurisdictions() == frozenset({"austin", "nyc"})


def test_held_back_cities_still_have_working_rules():
    """
    The point of the separation. If holding a city back also made it
    unsupported, the sweeps below would pass by not running.
    """
    for slug in HELD_BACK:
        assert slug in supported_jurisdictions()
        assert builder_permit_types(slug), f"{slug} lost its permit types"
        require_supported_pair(slug, builder_permit_types(slug)[0])  # no raise


def test_the_cross_city_sweeps_still_see_four_cities():
    """
    A direct assertion on the thing that would rot silently. Every leak sweep in
    `test_builder_supported_pairs.py` iterates this set.
    """
    assert len(supported_jurisdictions()) == 4


@pytest.mark.parametrize("slug", HELD_BACK)
def test_a_held_back_city_cannot_be_created(slug):
    permit_type = builder_permit_types(slug)[0]
    with pytest.raises(NotYetLaunched):
        require_offered_pair(slug, permit_type)


def test_not_yet_launched_is_caught_by_the_existing_handler():
    """
    `create_project` catches `UnsupportedJurisdiction`. A new exception class
    that escaped it would be a 500 on a dropdown choice.
    """
    assert issubclass(NotYetLaunched, UnsupportedJurisdiction)


def test_the_message_says_which_cities_are_open():
    """
    "Not supported" sends someone to the source. Naming Austin and New York
    answers the question they actually have.
    """
    with pytest.raises(NotYetLaunched) as exc:
        require_offered_pair("san_francisco", "addition")
    message = str(exc.value)
    assert "austin" in message and "nyc" in message
    assert "san_francisco" in message


def test_a_bad_permit_type_in_an_open_city_still_reports_the_permit_type():
    """
    Order matters: the launch check runs after the rules check, so someone
    asking for a type Austin does not offer is told about the type, not told
    Austin is closed.
    """
    # `jadu` rather than `solar_storage`: Austin offers all eight of its
    # scanner types now, and JADU is the one with no Austin analog at all.
    with pytest.raises(UnsupportedPermitType):
        require_offered_pair("austin", "jadu")


def test_an_unknown_city_is_still_unsupported_rather_than_unlaunched():
    with pytest.raises(UnsupportedJurisdiction) as exc:
        require_offered_pair("chicago", "addition")
    assert not isinstance(exc.value, NotYetLaunched)


def test_the_options_payload_offers_only_open_cities():
    """
    The selector and the create route must not disagree — otherwise a deep link
    with ?jurisdiction=san_francisco creates what the dropdown refuses.
    """
    slugs = {o["jurisdiction"] for o in builder_options()}
    assert slugs == offered_jurisdictions()
    for option in builder_options():
        for entry in option["permit_types"]:
            require_offered_pair(option["jurisdiction"], entry["id"])  # no raise


def test_launch_scope_can_only_narrow_never_widen():
    """
    `offered_jurisdictions()` is an intersection, not the constant. If a city's
    triggers stopped registering, adding it to the launch list must not
    resurrect it into the menu with half its rules.
    """
    assert offered_jurisdictions() <= supported_jurisdictions()
    assert offered_jurisdictions() <= LAUNCH_JURISDICTIONS
