"""OpenDDIL's capability file is generated from the registry of declared actions, never hand-kept.

`scripts/generate_capability_file.py` reads `iagent_pure.registration_sites.registered_verbs`
(the registry the route census reads) plus the SDK's Protocols, and joins them to the hand-written
grouping `policy/capabilities.yaml`. These seals hold: the committed file is current; each way the
map and the sources can disagree fails and NAMES the offender; and the verb rows ARE the registry.

Registry-side failures are driven through a tmp copy of the map (the real registry and the real
SDK scan, the fewest assumptions); an unresolved registry file is injected as a `Registry`, since
the real repo has none.
"""
import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO / "src") not in sys.path:
    sys.path.insert(0, str(_REPO / "src"))

from iagent_pure.registration_sites import Registry, registered_verbs  # noqa: E402

_MAP = _REPO / "policy" / "capabilities.yaml"
_OUT = _REPO / "policy" / "generated" / "capabilities.openddil.yaml"


@pytest.fixture(scope="module")
def gen():
    name = "_generate_capability_file_under_test"
    spec = importlib.util.spec_from_file_location(name, _REPO / "scripts" / "generate_capability_file.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _tmp_map(tmp_path, edit):
    m = yaml.safe_load(_MAP.read_text(encoding="utf-8"))
    edit(m)
    p = tmp_path / "capabilities.yaml"
    p.write_text(yaml.safe_dump(m, sort_keys=False), encoding="utf-8")
    return p


def test_the_committed_file_is_current(gen, capsys):
    assert gen.check() == []
    assert gen.main(["--check"]) == 0


def test_a_registered_verb_missing_from_the_map_fails_naming_it(gen, tmp_path):
    victim = "mesh:planDiff"
    p = _tmp_map(tmp_path, lambda m: m["verbs"].pop(victim))
    with pytest.raises(gen.GenerationError, match=victim):
        gen.build(_REPO, p)


def test_a_map_entry_for_an_unregistered_verb_fails_naming_it(gen, tmp_path):
    p = _tmp_map(tmp_path, lambda m: m["verbs"].update({"mesh:noSuchVerb": "planning"}))
    with pytest.raises(gen.GenerationError, match="mesh:noSuchVerb"):
        gen.build(_REPO, p)


def test_a_protocol_missing_from_or_invented_in_the_map_fails_naming_it(gen, tmp_path):
    p = _tmp_map(tmp_path, lambda m: m["protocols"].pop("MeshGraph"))
    with pytest.raises(gen.GenerationError, match="MeshGraph"):
        gen.build(_REPO, p)
    p = _tmp_map(tmp_path, lambda m: m["protocols"].update({"NoSuchProtocol": "mesh-access"}))
    with pytest.raises(gen.GenerationError, match="NoSuchProtocol"):
        gen.build(_REPO, p)


def test_an_unknown_capability_id_fails_naming_it(gen, tmp_path):
    p = _tmp_map(tmp_path, lambda m: m["verbs"].update({"mesh:planDiff": "no-such-capability"}))
    with pytest.raises(gen.GenerationError, match="no-such-capability"):
        gen.build(_REPO, p)


def test_a_duplicated_capability_id_fails_naming_it(gen, tmp_path):
    p = _tmp_map(tmp_path, lambda m: m["capabilities"].append(dict(m["capabilities"][0])))
    with pytest.raises(gen.GenerationError, match="program-finance"):
        gen.build(_REPO, p)


def test_an_unresolved_registry_file_fails_naming_it(gen):
    reg = Registry(verbs=dict(registered_verbs(_REPO).verbs),
                   unresolved_without_resolver=["agent_fleet/newengine/main.py"])
    with pytest.raises(gen.GenerationError, match="agent_fleet/newengine/main.py"):
        gen.build(_REPO, registry=reg)


def test_a_failed_generation_exits_nonzero_and_writes_nothing(gen, tmp_path, monkeypatch):
    out = tmp_path / "generated" / "capabilities.openddil.yaml"
    monkeypatch.setattr(gen, "OUT", out)
    monkeypatch.setattr(gen, "registered_verbs", lambda repo: Registry(
        verbs={}, unresolved_without_resolver=["agent_fleet/newengine/main.py"]))
    assert gen.main([]) == 1
    assert not out.exists() and not out.parent.exists()


def test_a_changed_generated_file_fails_check(gen, tmp_path):
    changed = tmp_path / "capabilities.openddil.yaml"
    changed.write_text(_OUT.read_text(encoding="utf-8").replace("name: mesh:planDiff", "name: mesh:planDiffX"),
                       encoding="utf-8")
    diff = gen.check(_REPO, changed)
    assert diff and any("planDiff" in line for line in diff)
    assert gen.check(_REPO, tmp_path / "absent.yaml"), "a missing generated file is a difference"


def test_every_row_names_a_declared_capability_and_the_verb_rows_are_the_registry():
    doc = yaml.safe_load(_OUT.read_text(encoding="utf-8"))
    ids = {c["id"] for c in doc["capabilities"]}
    assert len(ids) == len(doc["capabilities"]) == 12
    rows = doc["services"]
    bad = [r for r in rows if r["capability"] != "none" and r["capability"] not in ids]
    assert not bad, bad
    verbs = {r["name"]: r["source"] for r in rows if r["kind"] == "verb"}
    assert verbs == registered_verbs(_REPO).verbs, "verb rows must equal the registry exactly"
    assert sum(r["kind"] == "protocol" for r in rows) == 11
    assert rows == sorted(rows, key=lambda r: (r["kind"], r["name"]))


def test_check_exits_nonzero_when_the_committed_file_differs(gen, tmp_path, monkeypatch, capsys):
    changed = tmp_path / "capabilities.openddil.yaml"
    changed.write_text(_OUT.read_text(encoding="utf-8").replace("planDiff", "planDiffX"), encoding="utf-8")
    monkeypatch.setattr(gen, "OUT", changed)
    assert gen.main(["--check"]) == 1
    assert "planDiff" in capsys.readouterr().err, "the first differing lines are printed"


def test_a_verb_listed_twice_in_the_map_fails_naming_it(gen, tmp_path):
    # Plain YAML keeps the last of two equal keys, so the first placement would vanish silently.
    text = _MAP.read_text(encoding="utf-8")
    victim = next(iter(yaml.safe_load(text)["verbs"]))
    p = tmp_path / "capabilities.yaml"
    p.write_text(text.replace("\nverbs:\n", f"\nverbs:\n  {victim}: none\n", 1), encoding="utf-8")
    assert text.count("\nverbs:\n") == 1, "the map's layout changed; re-aim this test"
    with pytest.raises(gen.GenerationError, match=victim):
        gen.build(_REPO, p)


def test_a_generic_protocol_base_counts_as_a_protocol(gen):
    # Every SDK Protocol is bare today; a Protocol[T] or typing.Protocol[T] base must still count.
    import ast
    tree = ast.parse("class A(Protocol[T]): ...\nclass B(typing.Protocol[T]): ...\nclass C(Generic[T]): ...\n")
    found = {n.name for n in tree.body if any(gen._is_protocol(b) for b in n.bases)}
    assert found == {"A", "B"}
