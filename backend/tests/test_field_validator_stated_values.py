"""
A required field missing from the drawings, when we know what it should say.

From the 2026-08-31 pass. The builder captured the address and the converted
area; the report then deducted for both:

    Property address not found            -5.0
    Converted area (sq ft) not found      -1.9

    "…could not be extracted from any page in the packet. Verify the field is
     present and legible."

shown to somebody who typed the address into the intake on the same screen a
few minutes earlier.

**The finding is right and its severity does not change.** This is the line
between this and `missing_document`, and it matters: a person saying "this file
is the structural set" settles whether the file is in the packet, but a person
saying "the address is 41-27 Sample Crescent" does not put it in the title
block, and the city bounces the sheet either way. Suppressing the finding would
hide a real submittal defect behind an intake answer.

What changes is that the report stops pretending we do not know. "Go and verify
it is legible" becomes "here is the value you gave us; get it onto the sheets".
"""

import pytest

from app.agents.field_validator import (
    _missing_field_description,
    _stated_field_value,
)

STATED = {"address": "41-27 Sample Crescent", "added_gfa_sqft": 240.0}


def test_the_address_comes_back_as_written():
    assert _stated_field_value("address", STATED) == "41-27 Sample Crescent"


def test_an_area_is_rendered_with_its_unit():
    """"240" alone in a sentence about square footage is ambiguous."""
    assert _stated_field_value("sqft", STATED) == "240 sq ft"


def test_a_field_with_no_builder_fact_behind_it_stays_unknown():
    assert _stated_field_value("owner_name", STATED) is None
    assert _stated_field_value("signature", STATED) is None


def test_no_builder_means_no_stated_value():
    assert _stated_field_value("address", {}) is None


def test_the_conversion_area_is_read_off_the_key_that_exists():
    """
    NYC labels it "Converted area (sq ft)" on a garage conversion and the
    builder stores it as `added_gfa_sqft` — the same key an addition uses.
    Inventing a `converted_area_sqft` to match the label would be a key with no
    writer, which reads as an unanswered question forever.
    """
    assert _stated_field_value("sqft", {"added_gfa_sqft": 240.0}) == "240 sq ft"


def test_the_description_names_the_value_the_applicant_gave():
    text = _missing_field_description(
        "address", "Property address", "41-27 Sample Crescent"
    )
    assert "41-27 Sample Crescent" in text
    assert "could not be extracted" not in text


def test_the_description_still_says_it_is_missing_from_the_pages():
    """
    Knowing the value must not soften the fact. The sheets do not have it and
    that is what gets the packet bounced.
    """
    text = _missing_field_description(
        "address", "Property address", "41-27 Sample Crescent"
    )
    assert "does not appear on any page" in text


def test_an_uploaded_packet_keeps_the_original_wording():
    """
    No builder, nobody to have stated anything — this is the path every
    non-builder scan takes and it must be untouched.
    """
    text = _missing_field_description("address", "Property address", None)
    assert text == (
        "Property address could not be extracted from any page in the packet. "
        "Verify the field is present and legible."
    )


def test_the_signature_wording_is_not_overridden():
    """
    The signature explanation was written for its own reason — an unsigned
    draft is unfinished, not unreadable — and no builder fact can supply it.
    """
    text = _missing_field_description(
        "signature", "Owner/contractor signature", "Jordan Ellis"
    )
    assert "unfinished" in text
    assert "Jordan Ellis" not in text


@pytest.mark.parametrize("field_name", ["address", "sqft"])
def test_severity_is_not_part_of_this(field_name):
    """
    A guard on the design decision, not on the code: nothing in this module
    lowers severity for a stated field. If somebody adds that later, this test
    is where the argument lives — the drawing is still wrong, the city still
    bounces it, and the deduction is still earned.
    """
    import inspect

    from app.agents import field_validator

    source = inspect.getsource(field_validator.run)
    block = source[source.index("Missing required field findings"):]
    block = block[: block.index("Signature presence")]
    assert 'severity=meta["severity"]' in block
