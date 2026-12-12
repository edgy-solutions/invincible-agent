"""OpenDDIL's capability file is generated from the registry of declared actions, never hand-kept.

`scripts/generate_capability_file.py` reads `iagent_pure.registration_sites.registered_verbs`
(the registry the route census reads; EACH ACTION DECLARES ITS CAPABILITY where it is declared)
plus the SDK's Protocols, and joins them to `policy/capabilities.yaml` (ids, Protocol grouping,
not_yet_released). These seals hold: the committed file is current; each way the declarations and
the sources can disagree fails and NAMES the offender; and the verb rows ARE the registry.

Map-side failures are driven through a tmp copy of the map and the real registry; registry-side
failures are injected as a `Registry` or read by `scan()` from a tmp `.py`. `_ok_registry()` is the
real registry with any still-undeclared action given a placeholder, so a test aimed at ONE refusal
is not pre-empted by another; the seals on the real repo (g) read the real registry unmodified.
"""
import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO / "src") not in sys.path:
    sys.path.insert(0, str(_REPO / "src"))

from iagent_pure.registration_sites import Registry, registered_verbs, scan  # noqa: E402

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


def _ok_registry():
    reg = registered_verbs(_REPO)
    for verb, _file in reg.undeclared:
        reg.capabilities[verb] = ("planning", None)
    reg.undeclared = []
    return reg


def _stub(verbs, capabilities, undeclared=(), conflicting=()):
    return Registry(verbs=dict(verbs), capabilities=dict(capabilities),
                    undeclared=list(undeclared), conflicting=list(conflicting))


def _tmp_map(tmp_path, edit):
    m = yaml.safe_load(_MAP.read_text(encoding="utf-8"))
    edit(m)
    p = tmp_path / "capabilities.yaml"
    p.write_text(yaml.safe_dump(m, sort_keys=False), encoding="utf-8")
    return p


def test_the_committed_file_is_current(gen, capsys):
    assert gen.check() == []
    assert gen.main(["--check"]) == 0


def test_a_protocol_missing_from_or_invented_in_the_map_fails_naming_it(gen, tmp_path):
    p = _tmp_map(tmp_path, lambda m: m["protocols"].pop("MeshGraph"))
    with pytest.raises(gen.GenerationError, match="MeshGraph"):
        gen.build(_REPO, p, registry=_ok_registry())
    p = _tmp_map(tmp_path, lambda m: m["protocols"].update({"NoSuchProtocol": "mesh-access"}))
    with pytest.raises(gen.GenerationError, match="NoSuchProtocol"):
        gen.build(_REPO, p, registry=_ok_registry())


def test_a_duplicated_capability_id_fails_naming_it(gen, tmp_path):
    p = _tmp_map(tmp_path, lambda m: m["capabilities"].append(dict(m["capabilities"][0])))
    with pytest.raises(gen.GenerationError, match="program-finance"):
        gen.build(_REPO, p, registry=_ok_registry())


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
    diff = gen.check(_REPO, changed, registry=_ok_registry())
    assert diff and any("planDiff" in line for line in diff)
    assert gen.check(_REPO, tmp_path / "absent.yaml", registry=_ok_registry()), \
        "a missing generated file is a difference"


def test_every_row_names_a_declared_capability_and_the_verb_rows_are_the_registry():
    doc = yaml.safe_load(_OUT.read_text(encoding="utf-8"))
    ids = {c["id"] for c in doc["capabilities"]}
    assert len(ids) == len(doc["capabilities"]) == 12
    rows = doc["services"]
    bad = [r for r in rows if r["capability"] != "none" and r["capability"] not in ids]
    assert not bad, bad
    reg = registered_verbs(_REPO)
    verbs = {r["name"]: r["source"] for r in rows if r["kind"] == "verb"}
    assert verbs == reg.verbs, "verb rows must equal the registry exactly"
    assert {r["name"]: r["capability"] for r in rows if r["kind"] == "verb"} == \
        {v: reg.capabilities[v][0] for v in reg.verbs}, "every verb row carries its declared capability"
    assert reg.undeclared == [], "an action is declared with no capability"
    assert reg.conflicting == [], "an action is declared twice with different capabilities"
    assert sum(r["kind"] == "protocol" for r in rows) == 11
    assert rows == sorted(rows, key=lambda r: (r["kind"], r["name"]))


def test_check_exits_nonzero_when_the_committed_file_differs(gen, tmp_path, monkeypatch, capsys):
    changed = tmp_path / "capabilities.openddil.yaml"
    changed.write_text(_OUT.read_text(encoding="utf-8").replace("planDiff", "planDiffX"), encoding="utf-8")
    monkeypatch.setattr(gen, "OUT", changed)
    monkeypatch.setattr(gen, "registered_verbs", lambda repo: _ok_registry())
    assert gen.main(["--check"]) == 1
    assert "planDiff" in capsys.readouterr().err, "the first differing lines are printed"


def test_a_generic_protocol_base_counts_as_a_protocol(gen):
    # Every SDK Protocol is bare today; a Protocol[T] or typing.Protocol[T] base must still count.
    import ast
    tree = ast.parse("class A(Protocol[T]): ...\nclass B(typing.Protocol[T]): ...\nclass C(Generic[T]): ...\n")
    found = {n.name for n in tree.body if any(gen._is_protocol(b) for b in n.bases)}
    assert found == {"A", "B"}


# ── (a) an action with no capability ───────────────────────────────────────────────────────────

def test_a_stub_action_with_no_capability_is_refused_naming_verb_and_file(gen):
    reg = _stub({"mesh:x": "agent_fleet/x/main.py"}, {}, undeclared=[("mesh:x", "agent_fleet/x/main.py")])
    with pytest.raises(gen.GenerationError, match=r"mesh:x.*agent_fleet/x/main.py"):
        gen.build(_REPO, registry=reg)


_NO_CAPABILITY = """
from utils.mesh_registration import register_engine_to_mesh as reg

reg(verb="mesh:undeclaredThing", name="n")
reg(verb="mesh:declaredThing", capability="planning", name="n")
reg(verb="mesh:noneThing", capability="none", capability_reason="because", name="n")
reg(**{"verb": "mesh:dictThing", "capability": "cost-analysis"})
"""


def test_scan_reads_capability_and_leaves_none_for_a_call_without(tmp_path):
    f = tmp_path / "engine.py"
    f.write_text(_NO_CAPABILITY, encoding="utf-8")
    got = {v: (c, r) for v, _f, c, r in scan([f], root=tmp_path).declarations}
    assert got == {"mesh:undeclaredThing": (None, None),
                   "mesh:declaredThing": ("planning", None),
                   "mesh:noneThing": ("none", "because"),
                   "mesh:dictThing": ("cost-analysis", None)}


def test_a_literal_call_without_capability_is_refused_naming_verb_and_file(gen, tmp_path):
    (tmp_path / "agent_fleet" / "e").mkdir(parents=True)
    (tmp_path / "src").mkdir()
    (tmp_path / "agent_fleet" / "e" / "main.py").write_text(_NO_CAPABILITY, encoding="utf-8")
    reg = registered_verbs(tmp_path)
    assert reg.undeclared == [("mesh:undeclaredThing", "agent_fleet/e/main.py")]
    with pytest.raises(gen.GenerationError, match=r"mesh:undeclaredThing.*agent_fleet/e/main.py"):
        gen.build(_REPO, registry=reg)


# ── (b) none needs a reason ────────────────────────────────────────────────────────────────────

def test_a_none_without_a_reason_is_refused_naming_it(gen):
    for why in (None, "", "   "):
        reg = _stub({"mesh:x": "agent_fleet/x/main.py"}, {"mesh:x": ("none", why)})
        with pytest.raises(gen.GenerationError, match=r"mesh:x.*agent_fleet/x/main.py"):
            gen.build(_REPO, registry=reg)


def test_a_reason_on_a_capability_other_than_none_is_refused(gen):
    reg = _stub({"mesh:x": "agent_fleet/x/main.py"}, {"mesh:x": ("planning", "why?")})
    with pytest.raises(gen.GenerationError, match="mesh:x"):
        gen.build(_REPO, registry=reg)


# ── (c) conflicting declarations ───────────────────────────────────────────────────────────────

def test_conflicting_declarations_are_refused_naming_both_files(gen):
    reg = _stub({"mesh:x": "a/main.py"}, {"mesh:x": ("planning", None)},
                conflicting=[("mesh:x", ["a/main.py", "b/main.py"])])
    with pytest.raises(gen.GenerationError, match=r"mesh:x.*a/main\.py.*b/main\.py"):
        gen.build(_REPO, registry=reg)


def test_the_registry_reports_a_verb_declared_two_ways_as_conflicting(tmp_path):
    (tmp_path / "src").mkdir()
    for d, cap in (("a", "planning"), ("b", "cost-analysis")):
        (tmp_path / "agent_fleet" / d).mkdir(parents=True)
        (tmp_path / "agent_fleet" / d / "main.py").write_text(
            "from utils.mesh_registration import register_engine_to_mesh\n"
            f'register_engine_to_mesh(verb="mesh:twice", capability="{cap}")\n', encoding="utf-8")
    assert registered_verbs(tmp_path).conflicting == [
        ("mesh:twice", ["agent_fleet/a/main.py", "agent_fleet/b/main.py"])]


# ── (d) an unknown id on a declaration ─────────────────────────────────────────────────────────

def test_an_unknown_capability_id_on_a_declaration_is_refused_naming_it(gen):
    reg = _stub({"mesh:x": "agent_fleet/x/main.py"}, {"mesh:x": ("no-such-capability", None)})
    with pytest.raises(gen.GenerationError, match=r"mesh:x.*no-such-capability"):
        gen.build(_REPO, registry=reg)


def test_an_undeclared_capability_id_in_the_protocols_map_is_refused_naming_it(gen, tmp_path):
    victim = next(iter(yaml.safe_load(_MAP.read_text(encoding="utf-8"))["protocols"]))
    p = _tmp_map(tmp_path, lambda m: m["protocols"].update({victim: "no-such-protocol-capability"}))
    with pytest.raises(gen.GenerationError, match="no-such-protocol-capability"):
        gen.build(_REPO, p, registry=_ok_registry())


def test_an_undeclared_capability_id_on_a_not_yet_released_row_is_refused_naming_it(gen, tmp_path):
    def edit(m):
        m["not_yet_released"][0]["capability"] = "no-such-nyr-capability"
    p = _tmp_map(tmp_path, edit)
    with pytest.raises(gen.GenerationError, match="no-such-nyr-capability"):
        gen.build(_REPO, p, registry=_ok_registry())


# ── (e) not yet released, but installed ────────────────────────────────────────────────────────

def test_a_not_yet_released_name_found_in_the_package_is_refused(gen):
    protos = dict(gen.sdk_protocols())
    protos["TokenExchanger"] = "iagent_mesh/interfaces.py"  # as if the SDK shipped it
    pmap = yaml.safe_load(_MAP.read_text(encoding="utf-8"))["protocols"]
    protos_in_map = {k: v for k, v in protos.items() if k in pmap or k == "TokenExchanger"}
    with pytest.raises(gen.GenerationError, match="TokenExchanger.*protocols"):
        gen.build(_REPO, registry=_ok_registry(), protocols=protos_in_map)


def test_the_generated_not_yet_released_holds_exactly_the_three_names():
    doc = yaml.safe_load(_OUT.read_text(encoding="utf-8"))
    names = sorted(r["name"] for r in doc["not_yet_released"])
    assert names == ["InboundTokenSource", "JWKSKeySource", "TokenExchanger"]
    assert not set(names) & {r["name"] for r in doc["services"]}
    assert all(r["capability"] == "identity-delegation" for r in doc["not_yet_released"])


# ── the duplicate-key loader ───────────────────────────────────────────────────────────────────

def test_a_protocol_listed_twice_in_the_map_fails_naming_it(gen, tmp_path):
    # Plain YAML keeps the last of two equal keys, so the first placement would vanish silently.
    text = _MAP.read_text(encoding="utf-8")
    marker = "\nprotocols:\n"
    assert text.count(marker) == 1, "the map's layout changed; re-aim this test"
    victim = next(iter(yaml.safe_load(text)["protocols"]))
    p = tmp_path / "capabilities.yaml"
    p.write_text(text.replace(marker, marker + f"  {victim}: none" + chr(10), 1), encoding="utf-8")
    with pytest.raises(gen.GenerationError, match=victim):
        gen.build(_REPO, p, registry=_ok_registry())
