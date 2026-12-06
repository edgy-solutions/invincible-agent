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


# ── the reports have fixtures: on the real repo both are empty, so nothing else makes them fire ──
#
# Registry reports are driven through the REAL `registered_verbs` on a tmp repo (the fewest
# assumptions: the real scan, the real RESOLVERS lookup). `RESOLVERS` is monkeypatched only to
# plant a stale entry. The census reports are driven by monkeypatching the registry the census
# imports at call time, since the real repo never raises or leaves a file unresolved.

_COMPUTED = (
    "from utils.mesh_registration import register_engine_to_mesh\n"
    "for entry in CATALOGUE:\n"
    "    register_engine_to_mesh(verb=entry['verb'])\n"
)
_LITERAL = (
    "from utils.mesh_registration import register_engine_to_mesh\n"
    "register_engine_to_mesh(verb='mesh:aLiteralVerb')\n"
)


def _tmp_repo(tmp_path, rel, text):
    f = tmp_path / rel
    f.parent.mkdir(parents=True)
    f.write_text(text, encoding="utf-8")
    return tmp_path


def test_a_computed_verb_with_no_resolver_is_reported_not_dropped(tmp_path):
    rel = "agent_fleet/newengine/main.py"
    reg = registered_verbs(_tmp_repo(tmp_path, rel, _COMPUTED))
    assert reg.unresolved_without_resolver == [rel]
    assert reg.verbs == {}, "an unread file's verbs must be absent, and named as unread"


def test_a_resolver_for_a_file_that_no_longer_computes_its_verb_is_reported(tmp_path, monkeypatch):
    from iagent_pure import registration_sites as rs

    rel = "agent_fleet/literalengine/main.py"
    monkeypatch.setitem(rs.RESOLVERS, rel, lambda repo: {"mesh:stale"})
    reg = registered_verbs(_tmp_repo(tmp_path, rel, _LITERAL))
    # every real resolver is "left over" in a tmp repo that registers nothing computed; the planted
    # one must be among them, and the literal verb must stay attributed to its own file
    assert rel in reg.resolvers_left_over
    assert reg.verbs == {"mesh:aLiteralVerb": rel}, "a stale resolver must not add verbs"


def test_the_census_reports_an_unreadable_registry_and_still_returns(monkeypatch):
    from iagent_pure import registration_sites as rs

    def boom(repo):
        raise RuntimeError("registry unreadable")

    monkeypatch.setattr(rs, "registered_verbs", boom)
    census = _census()
    declared = census._declared_verbs(_REPO)  # must report, never fail to run
    assert declared, "the other census sources still answer"
    assert any("registration registry UNREADABLE" in s for s in census._WALKED_SOURCES), \
        census._WALKED_SOURCES


def test_the_census_names_a_file_the_registry_could_not_resolve(monkeypatch):
    from iagent_pure import registration_sites as rs

    rel = "agent_fleet/newengine/main.py"
    monkeypatch.setattr(rs, "registered_verbs",
                        lambda repo: rs.Registry(unresolved_without_resolver=[rel]))
    census = _census()
    census._declared_verbs(_REPO)
    lines = [s for s in census._WALKED_SOURCES if "NO resolver" in s]
    assert len(lines) == 1 and rel in lines[0], census._WALKED_SOURCES
