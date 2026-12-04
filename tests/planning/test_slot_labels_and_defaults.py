"""A slot's declared label, and which accepted-nothing defaults a run used.

`derive_slots(labels=)` carries a DECLARED label (never one made from the name);
`defaults_used` and `settings_record` build the disclosure record from declarations only.
Every positive has its control: the same setup differing only in the decision under test.
"""
from __future__ import annotations

from agent_fleet.utils.slot_declarations import derive_slots
from iagent_pure.slot_acceptance import (
    SLOT_SOURCE_DEFAULT,
    defaults_used,
    settings_record,
)




def _slots(**kw):
    def fn(program_id: str, basis: str = "period"):
        return None
    return derive_slots(fn, **kw)


def _by(recs):
    return {r["name"]: r for r in recs}


def test_a_declared_label_is_carried():
    recs = _by(_slots(labels={"program_id": "Program"}))
    assert recs["program_id"]["label"] == "Program"


def test_a_parameter_with_no_declared_label_has_no_label_key():
    recs = _by(_slots(labels={"program_id": "Program"}))
    assert "label" not in recs["basis"]
    assert all("label" not in r for r in _slots())  # control: nothing declared, nothing made


def test_a_label_for_a_name_that_is_no_parameter_is_skipped():
    recs = _slots(labels={"no_such_param": "X"})
    assert [r["name"] for r in recs] == ["program_id", "basis"]
    assert all("label" not in r for r in recs)


def test_a_decorator_can_read_the_label():
    seen = {}

    def deco(rec, *, name, prm, kind, values):
        seen[name] = rec.get("label")
        return values

    _slots(labels={"program_id": "Program"}, decorate=deco)
    assert seen == {"program_id": "Program", "basis": None}


_DECLS = [
    {"name": "program_id", "kind": "spoken-mandatory", "type": "str", "required": True,
     "label": "Program", "referent": "http://x#Program"},
    {"name": "basis", "kind": "spoken-optional", "type": "str", "required": False,
     "default": "period", "label": "Basis"},
    {"name": "drill", "kind": "handle", "type": "str", "required": False, "default": "d0"},
]


def test_an_unbound_spoken_optional_with_a_default_is_returned():
    got = defaults_used(_DECLS, {"program_id": "P1"})
    assert got == {"basis": {"value": "period", "source": SLOT_SOURCE_DEFAULT,
                             "label": "Basis"}}


def test_the_same_parameter_bound_is_not_returned():
    assert defaults_used(_DECLS, {"program_id": "P1", "basis": "cumulative"}) == {}


def test_a_handle_with_a_default_is_not_returned():
    assert "drill" not in defaults_used(_DECLS, {"program_id": "P1"})


def test_a_default_without_a_label_has_no_label_key():
    got = defaults_used([{"name": "n", "kind": "spoken-optional", "default": 3}], {})
    assert got == {"n": {"value": 3, "source": "default"}}


def test_settings_cover_every_accepted_param_and_each_default_used():
    params = {"program_id": "P1"}
    got = settings_record(
        _DECLS, params, {"program_id": {"value": "P1", "source": "picked"}},
        {"program_id": {"outcome": "bound", "instance_label": "Meridian"}},
        defaults_used(_DECLS, params),
    )
    assert got["program_id"] == {
        "value": "P1", "source": "picked", "kind": "one", "label": "Program",
        "value_label": "Meridian", "referent": "http://x#Program",
    }
    assert got["basis"] == {"value": "period", "source": "default", "kind": "one",
                            "label": "Basis"}
    assert "drill" not in got


_VL_DECLS = [
    {"name": "method", "kind": "spoken-optional", "type": "str", "required": False,
     "default": "cpi", "label": "Method",
     "value_labels": {"cpi": "Cost performance index", "tcpi": "To-complete index"}},
]


def test_a_declared_value_label_is_carried_for_exactly_the_value_used():
    got = settings_record(_VL_DECLS, {"method": "tcpi"}, {"method": "spoken"}, {}, {})
    assert got["method"]["value_label"] == "To-complete index"
    # control: a value the declared map does not name gets no value_label
    got = settings_record(_VL_DECLS, {"method": "eac"}, {"method": "spoken"}, {}, {})
    assert "value_label" not in got["method"]


def test_a_default_carries_its_declared_value_label():
    got = settings_record(_VL_DECLS, {}, {}, {}, defaults_used(_VL_DECLS, {}))
    assert got["method"] == {"value": "cpi", "source": "default", "kind": "one",
                             "label": "Method", "value_label": "Cost performance index"}


def test_the_resolvers_label_outranks_the_declared_value_label():
    got = settings_record(_VL_DECLS, {"method": "tcpi"}, {"method": "picked"},
                          {"method": {"outcome": "bound", "instance_label": "TCPI (resolved)"}},
                          {})
    assert got["method"]["value_label"] == "TCPI (resolved)"


def test_a_declared_value_label_that_is_not_text_is_ignored():
    decls = [{"name": "level", "kind": "spoken-optional", "value_labels": {"2": 2}}]
    got = settings_record(decls, {"level": 2}, {"level": "spoken"}, {}, {})
    assert "value_label" not in got["level"]


def test_a_value_label_is_never_made_from_the_value():
    got = settings_record(_DECLS, {"program_id": "P1"}, {"program_id": "picked"}, {}, {})
    assert "value_label" not in got["program_id"]
    assert got["program_id"]["source"] == "picked"
    # control: the subject's label is used only for the param that bound the subject
    got = settings_record(_DECLS, {"program_id": "P1"}, {"program_id": "picked"}, {}, {},
                          subject_instance_id="P1", subject_instance_label="Meridian")
    assert got["program_id"]["value_label"] == "Meridian"


def test_the_subject_label_goes_only_to_the_param_whose_value_is_the_subject():
    decls = _DECLS + [{"name": "peer_id", "kind": "spoken-optional", "type": "str",
                       "required": False}]
    params = {"program_id": "P1", "peer_id": "P2"}
    got = settings_record(decls, params, {"program_id": "picked", "peer_id": "spoken"}, {}, {},
                          subject_instance_id="P1", subject_instance_label="Meridian")
    assert got["program_id"]["value_label"] == "Meridian"
    assert "value_label" not in got["peer_id"]


# gov's four asks on #669 at e754bcea: each seals one rule of the declared-label lookup.

def test_a_number_value_finds_its_text_key_in_a_json_declaration():
    import json
    decls = json.dumps([{"name": "level", "kind": "spoken-optional",
                         "value_labels": {"2": "Two"}}])
    got = settings_record(decls, {"level": 2}, {"level": "spoken"}, {}, {})
    assert got["level"]["value_label"] == "Two"
    # control: a number the map does not name gets no value_label
    got = settings_record(decls, {"level": 3}, {"level": "spoken"}, {}, {})
    assert "value_label" not in got["level"]


def test_a_value_labels_that_is_not_a_map_is_ignored_without_an_error():
    decls = [{"name": "method", "kind": "spoken-optional", "value_labels": ["cpi", "tcpi"]}]
    got = settings_record(decls, {"method": "cpi"}, {"method": "spoken"}, {}, {})
    assert got["method"] == {"value": "cpi", "source": "spoken", "kind": "one"}
    # control: the same value with a map declared gets its label
    got = settings_record(_VL_DECLS, {"method": "cpi"}, {"method": "spoken"}, {}, {})
    assert got["method"]["value_label"] == "Cost performance index"


def test_the_subject_label_outranks_the_declared_value_label():
    decls = [{"name": "program_id", "kind": "spoken-mandatory",
              "value_labels": {"P1": "Declared"}}]
    got = settings_record(decls, {"program_id": "P1"}, {"program_id": "picked"}, {}, {},
                          subject_instance_id="P1", subject_instance_label="Meridian")
    assert got["program_id"]["value_label"] == "Meridian"
    # control: with no subject label, the declared one is used
    got = settings_record(decls, {"program_id": "P1"}, {"program_id": "picked"}, {}, {})
    assert got["program_id"]["value_label"] == "Declared"


def test_a_value_close_to_a_key_but_not_the_key_gets_no_label():
    for near in ("tc", "TCPI", "tcpi ", "cp"):
        got = settings_record(_VL_DECLS, {"method": near}, {"method": "spoken"}, {}, {})
        assert "value_label" not in got["method"], near
    # control: the exact key is labelled
    got = settings_record(_VL_DECLS, {"method": "tcpi"}, {"method": "spoken"}, {}, {})
    assert got["method"]["value_label"] == "To-complete index"
