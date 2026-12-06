"""The census and the registry are one derivation: every verb the shared registry declares is a
verb the census can attribute.

`iagent_pure.registration_sites.registered_verbs` is the one registry of declared actions (literal
sites plus the named per-file resolved tables). `scripts/version_census.py::_declared_verbs` read
only the literal half, so a verb registered through a table was reached, if at all, by another
source under a different rule. This seal joins them, and also holds the registry's own population
claims (no unresolved file without a resolver, no resolver left over).
"""
import importlib.util
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO / "src") not in sys.path:
    sys.path.insert(0, str(_REPO / "src"))

from iagent_pure.registration_sites import registered_verbs  # noqa: E402

_MOD_NAME = "_census_reads_registry_under_test"


def _census():
    spec = importlib.util.spec_from_file_location(_MOD_NAME, _REPO / "scripts" / "version_census.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[_MOD_NAME] = mod
    spec.loader.exec_module(mod)
    return mod


def test_every_registered_verb_is_declared_to_the_census():
    reg = registered_verbs(_REPO)
    assert reg.verbs, "the registry is empty: the join below would pass by being absent"
    declared = _census()._declared_verbs(_REPO)
    missing = sorted(set(reg.verbs) - set(declared))
    assert not missing, f"the census does not attribute registered verbs: {missing}"
    # A TTL mention is not a registration. The census attributes with exactly three prefixes:
    # "catalogue: ", "registration: " (declaration sources) and "ontology: " (a TTL mention). The
    # registry, not the TTL, must account for each registered verb, or this join passes whether or
    # not the census reads the registry at all.
    ttl_only = sorted(v for v in reg.verbs if declared[v].startswith("ontology: "))
    assert not ttl_only, (
        f"registered verbs the census attributes only to a TTL mention: {ttl_only}; "
        "it is not reading the registry for them")


def test_the_registry_leaves_nothing_unaccounted():
    reg = registered_verbs(_REPO)
    assert reg.unresolved_without_resolver == [], reg.unresolved_without_resolver
    assert reg.resolvers_left_over == [], reg.resolvers_left_over
