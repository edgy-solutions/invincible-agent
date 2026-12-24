"""ADR-0038 stage 2's seal: the shape-schema refuses an unknown slot.

The ADR's "Status as measured" section records that the refusal was exercised by hand and that
no test in this repo asserts it. The validator lives in the ``provenance-telemetry`` leaf, which
this repo pins; these tests hold the pinned leaf to the ADR, so a leaf bump that stops refusing
(or that changes the slot set) turns this file red here.

Each refusal has its positive control: a guard that refused everything would fail the
construct-test, and one that accepted everything would fail the refuse-test.
"""

import pytest
from pydantic import ValidationError

from provenance_telemetry import KNOWN_SLOTS, Mapping

# The five Langfuse slots ADR-0038 names (its "Status as measured" table, stage 2).
ADR_SLOTS = {"trace_id", "user_id", "session_id", "release", "version"}


def test_the_known_slots_are_the_five_the_adr_names():
    assert set(KNOWN_SLOTS) == ADR_SLOTS


@pytest.mark.parametrize("slot", sorted(ADR_SLOTS))
def test_a_known_slot_constructs(slot):
    mapping = Mapping(slots={slot: "some_source_field"})
    assert mapping.slots == {slot: "some_source_field"}


def test_an_unknown_slot_is_refused_and_named():
    with pytest.raises(ValidationError) as refused:
        Mapping(slots={"not_a_langfuse_slot": "some_source_field"})
    assert "not_a_langfuse_slot" in str(refused.value)


def test_one_unknown_slot_among_known_ones_is_still_refused():
    with pytest.raises(ValidationError) as refused:
        Mapping(slots={"user_id": "authz_id", "not_a_langfuse_slot": "some_source_field"})
    assert "not_a_langfuse_slot" in str(refused.value)
