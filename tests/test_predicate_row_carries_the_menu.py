"""THE ROW MUST CARRY THE MENU, NOT JUST THE TRIPLE.

WHAT WAS WRONG (2026-08-21, found by reading the writer before writing the
reader). The gateway learned the Presentation species and landed 10 rendersAs
rows in Weaviate -- subject, predicate, object, all correct. But
``upsert_weaviate_predicate_row`` writes a FIXED VERB-SHAPED property set, so the
presentation payload the gateway assembles for DataHub was dropped at the
Weaviate boundary. The row carried the EDGE and not the MENU.

Same defect species as the manifest one layer up: a writer correct for its
population (verb edges) and blind to the second species' payload.

WHY IT HAD TO BE CAUGHT BEFORE THE READ WAS BUILT:

  * ``menu_for(frontend_id)`` cannot scope without ``frontend_id`` -- every row
    looks like it belongs to everyone, so Cortex's capabilities would reach
    OpenDDIL;
  * ``_satisfies()`` cannot evaluate fit without ``expected_fields`` -- every
    candidate trivially "fits";
  * ``_is_live_view()`` is ALWAYS FALSE without ``recomputes``, so ADR-0042
    Ruling 9 never fires. The refusal would read as implemented and be defeated
    -- ruled-but-unimplemented rebuilt one layer beneath the commit (ab0bcfd)
    that closed exactly that back door, with a green suite on top.

Run: uv run --frozen --with pytest pytest tests/test_predicate_row_carries_the_menu.py -v
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[1]
_MESH = "http://invincible-agent/mesh#"
_MOD_NAME = "v2_substrate__menu_row_test"


def _sub():
    spec = importlib.util.spec_from_file_location(
        _MOD_NAME,
        _REPO / "agent_fleet" / "mesh_registrar" / "v2_substrate.py",
    )
    m = importlib.util.module_from_spec(spec)
    sys.modules[_MOD_NAME] = m
    try:
        spec.loader.exec_module(m)
    except Exception as exc:  # noqa: BLE001
        sys.modules.pop(_MOD_NAME, None)
        pytest.skip(f"v2_substrate not importable: {type(exc).__name__}: {exc}")
    return m


@pytest.fixture(autouse=True)
def _the_registrar_writes_as_a_delegate(monkeypatch):
    """The row is written through the SDK writer, which admits a person or a delegate only."""
    monkeypatch.setenv("MESH_REGISTRAR_ON_BEHALF_OF", "registrar-owner")


class _Rows:
    """Weaviate stand-in that keeps each row whole, keyed by uuid."""

    def __init__(self):
        self.rows = {}
        outer = self

        class _Coll:
            def __init__(self):
                self.data = self

            def exists(self, uuid=None):
                return uuid in outer.rows

            def insert(self, properties=None, uuid=None, **kw):
                outer.rows[uuid] = dict(properties or {})

            def replace(self, properties=None, uuid=None, **kw):
                outer.rows[uuid] = dict(properties or {})

        class _Collections:
            @staticmethod
            def exists(name):
                return True

            @staticmethod
            def get(name):
                return _Coll()

        self.collections = _Collections()


class _Captor:
    """Minimal Weaviate stand-in that records the properties written."""

    def __init__(self):
        self.props = {}
        outer = self

        class _Coll:
            def __init__(self):
                self.data = self

            def exists(self, uuid=None):
                return False

            def insert(self, properties=None, uuid=None):
                outer.props.update(properties or {})

            def update(self, properties=None, uuid=None):
                outer.props.update(properties or {})

        class _Collections:
            @staticmethod
            def exists(name):
                return True

            @staticmethod
            def get(name):
                return _Coll()

        self.collections = _Collections()


def _write(v, client, **over):
    base = dict(
        weaviate_client=client,
        verb_iri="mesh:rendersAs",
        input_uri=f"{_MESH}OwnershipFact",
        output_uri=f"{_MESH}KnowledgeDocument",
        description="d",
        endpoint_url="",
        owner_persona="ANY",
        domains=[],
        cost_class="low",
        requires_human_approval=False,
        synonyms=[],
        anti_synonyms=[],
        tool_urn="urn:x",
        tool_kind="Presentation",
        frontend_id="cortex",
        archetype="KNOWLEDGE_DOCUMENT",
        expected_fields=["owner"],
    )
    base.update(over)
    return base, v.upsert_weaviate_predicate_row(**base)


# ── THE FROZEN VERB KEY — the non-regression that breaks silently ──────────

def test_the_verb_row_key_is_BYTE_IDENTICAL_to_before():
    """THE ARM A SCHEMA CHANGE MOST LIKELY BREAKS WITHOUT ANYONE NOTICING.

    24 verb rows exist in the cluster under uuid5(NAMESPACE_DNS, "verb|input").
    If the key gains components for verbs those rows do not migrate -- new uuids
    are minted and the originals are ORPHANED as duplicates.
    """
    import hashlib
    from uuid import UUID

    v = _sub()
    verb, inp = "mesh:lookupOwnership", f"{_MESH}OwnershipFact"
    ns = UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")
    digest = hashlib.sha1(ns.bytes + f"{verb}|{inp}".encode("utf-8")).digest()
    assert v._deterministic_predicate_uuid(verb, inp) == UUID(bytes=digest[:16], version=5)


def test_empty_extras_do_not_change_the_verb_key():
    """Passing "" for the new parts must land on the SAME row — this is what
    makes the payload additive rather than a migration."""
    v = _sub()
    verb, inp = "mesh:traceLineage", f"{_MESH}LineageTopology"
    assert v._deterministic_predicate_uuid(verb, inp) == \
        v._deterministic_predicate_uuid(verb, inp, "", "")


# ── THE DEFERRED COLLISION, NOW CLOSED ─────────────────────────────────────

def test_two_frontends_rendering_the_SAME_subject_do_not_collide():
    """THE PACKET'S DEFERRED COLLISION, arriving because the read path makes it
    bite. Under the verb-shaped key both hash to (mesh:rendersAs, OwnershipFact)
    and the second silently overwrites the first — which makes per-frontend
    scoping impossible for exactly the subjects two frontends both care about."""
    v = _sub()
    subj = f"{_MESH}OwnershipFact"
    # SAME subject AND SAME archetype on purpose. An earlier version of this arm
    # used different archetypes, so ARCHETYPE alone separated the two rows and
    # the assertion passed even with frontend_id removed from the key -- it read
    # as a scoping test while proving nothing about scoping. Break-on-purpose
    # caught it: dropping frontend_id left all nine arms green.
    #
    # Two surfaces rendering the same subject the same way is also the COMMON
    # case, not the exotic one: both Cortex and OpenDDIL render OwnershipFact as
    # a KNOWLEDGE_DOCUMENT. Only frontend_id can tell those rows apart.
    cortex = v._deterministic_predicate_uuid("mesh:rendersAs", subj, "cortex", "KNOWLEDGE_DOCUMENT")
    openddil = v._deterministic_predicate_uuid("mesh:rendersAs", subj, "openddil", "KNOWLEDGE_DOCUMENT")
    assert cortex != openddil, (
        "two frontends offering the same subject as the same archetype collapsed "
        "to one row — the second overwrites the first and per-frontend menus "
        "become impossible for exactly the capabilities both surfaces share"
    )


def test_one_frontend_offering_TWO_archetypes_for_a_subject_keeps_both():
    """A menu entry is (subject, archetype). One surface may offer a subject as a
    document AND as a chart; keying only on the frontend would collapse them."""
    v = _sub()
    subj = f"{_MESH}OwnershipFact"
    a = v._deterministic_predicate_uuid("mesh:rendersAs", subj, "cortex", "KNOWLEDGE_DOCUMENT")
    b = v._deterministic_predicate_uuid("mesh:rendersAs", subj, "cortex", "CHART_WIDGET")
    assert a != b


def test_the_SAME_menu_entry_is_STABLE_across_re_registration():
    """Idempotency: a redeploy upserts in place rather than accumulating. The
    cluster measured 34 rows twice for exactly this reason."""
    v = _sub()
    args = ("mesh:rendersAs", f"{_MESH}OwnershipFact", "cortex", "KNOWLEDGE_DOCUMENT")
    assert v._deterministic_predicate_uuid(*args) == v._deterministic_predicate_uuid(*args)


# ── ABSENT MEANS NOTHING (ADR-0042 Ruling 9's honest default) ───────────────

def test_recomputes_is_OMITTED_when_undeclared_not_written_False():
    """THE RULING'S DEFAULT, held identically at the writer.

    ``_is_live_view()`` (ab0bcfd) reads absence as NOTHING. If the writer stamps
    False on every row that never declared it, the reader can no longer tell
    "declared not-live" from "never said" — and a later change reading False as
    meaningful would silently reclassify every legacy row.
    """
    v = _sub()
    c = _Captor()
    _write(v, c)
    assert "recomputes" not in c.props, "undeclared recomputes was stamped onto the row"


def test_the_presentation_payload_actually_reaches_the_row():
    """The whole point: without these the row carries the edge and not the menu."""
    v = _sub()
    c = _Captor()
    _write(v, c)
    assert c.props["tool_kind"] == "Presentation"
    assert c.props["frontend_id"] == "cortex"
    assert c.props["archetype"] == "KNOWLEDGE_DOCUMENT"
    assert c.props["expected_fields"] == ["owner"]


def test_a_declared_live_view_DOES_carry_recomputes():
    """The positive control: when the component says so the row must say so, or
    Ruling 9 has nothing to read."""
    v = _sub()
    c = _Captor()
    _write(v, c, recomputes=True)
    assert c.props["recomputes"] is True


def test_a_verb_row_carries_the_species_too():
    """The discriminator rides in the data for BOTH kinds, so a reader never
    infers the species from which fields happen to be present."""
    v = _sub()
    c = _Captor()
    _write(v, c, tool_kind="Engine", frontend_id="", archetype="", expected_fields=[])
    assert c.props["tool_kind"] == "Engine"
    assert c.props["frontend_id"] == ""


# ── WRITE, PROBE AND COMPENSATE MUST ADDRESS THE SAME ROW ──────────────────
#
# WHAT WENT WRONG (2026-08-21, in this very commit's first deploy). The key
# gained frontend/archetype parts for presentations and the WRITE call site was
# updated. The saga's read-back probe and its compensation were not. So the
# upsert landed at one uuid, the probe looked for another, concluded "the upsert
# claimed success but the read-back disagrees", COMPENSATED A PERFECTLY GOOD
# WRITE, and returned 503 — for fourteen registrations, each burning its full
# retry ladder.
#
# The same species as everything else in this arc, this time self-inflicted an
# hour after writing the seal that names it: a change correct at its own site
# and blind to its neighbours. A key derivation has THREE call sites and they
# are only correct together.

def _key_call_sites(src: str):
    import re
    return re.findall(r"_deterministic_predicate_uuid\(\s*([^)]*)\)", src, re.S)


def test_every_uuid_call_site_passes_the_FULL_identity():
    """A key with three call sites is only correct when all three agree.

    Two of them addressed a different row than the writer for one deploy; the
    symptom was a saga compensating its own successful write.
    """
    src = (_REPO / "agent_fleet" / "mesh_registrar" / "v2_substrate.py").read_text(
        encoding="utf-8"
    )
    # Skip the definition itself; every remaining call must carry all four parts.
    calls = [c for c in _key_call_sites(src) if "verb_iri: str" not in c]
    assert calls, "no call sites found — this pin is measuring nothing"
    for c in calls:
        assert "frontend_id" in c and "archetype" in c, (
            f"a _deterministic_predicate_uuid call omits the identity parts and "
            f"will address a different row than the writer: {c.strip()[:90]!r}"
        )


def test_probe_and_compensate_accept_the_identity():
    """The signatures must be able to receive it, or the saga cannot pass it."""
    src = (_REPO / "agent_fleet" / "mesh_registrar" / "v2_substrate.py").read_text(
        encoding="utf-8"
    )
    for fn in ("def probe_both_stores(", "def compensate_weaviate_predicate_row("):
        i = src.index(fn)
        block = src[i:i + 500]
        assert "frontend_id" in block and "archetype" in block, f"{fn} cannot receive the identity"


def test_the_saga_PASSES_the_identity_to_both():
    """Signatures that accept it are not enough — the saga must supply it."""
    src = (_REPO / "agent_fleet" / "mesh_registrar" / "v2_saga.py").read_text(
        encoding="utf-8"
    )
    assert src.count("frontend_id=frontend_id") >= 3, (
        "the saga does not thread the identity to the writer, the probe and the "
        "compensator — one of them will address the wrong row"
    )


# ── THE COMPLETION MARKER IS THE COMMIT POINT ──────────────────────────────
#
# The field means "this registration FINISHED", never "a write landed here" —
# and that distinction is entirely a matter of WHEN it is written. Stamped by
# the writer, it would mean the latter and guard nothing: the debris of a failed
# registration would carry it too.

def test_the_upsert_does_NOT_mark_the_row_complete():
    """THE ORDERING ARM. If upsert stamped it, every half-written row would claim
    completion and the marker would certify exactly the state it exists to
    exclude."""
    v = _sub()
    c = _Captor()
    _write(v, c)
    assert "registration_complete" not in c.props, (
        "the writer stamped completion before the probe confirmed both stores — "
        "the marker would certify debris"
    )


def test_mark_registration_complete_stamps_the_SAME_row_the_write_created():
    """It must address the row by the full identity, or it marks nothing (or
    worse, something else)."""
    v = _sub()
    c = _Rows()
    row, stamp = _write(v, c, frontend_id="cortex-ui-desktop")
    before = dict(next(iter(c.rows.values())))

    ok = v.mark_registration_complete(registered_at=stamp, **row)
    assert ok is True
    assert list(c.rows) == [v._deterministic_predicate_uuid(
        "mesh:rendersAs", f"{_MESH}OwnershipFact", "cortex-ui-desktop", "KNOWLEDGE_DOCUMENT"
    )], "the mark wrote a row other than the one the upsert created"
    (after,) = c.rows.values()
    assert after.pop("registration_complete") is True
    # A SECOND FULL WRITE that changes nothing else: every property the first write stored is
    # there with the same value, the first write's `registered_at` included.
    assert after == before


def test_the_mark_refuses_to_invent_a_write_time():
    v = _sub()
    c = _Rows()
    row, _stamp = _write(v, c)
    with pytest.raises(ValueError, match="registered_at"):
        v.mark_registration_complete(registered_at="", **row)


def test_marking_an_ABSENT_row_reports_False_rather_than_pretending():
    """Nothing to mark is a disagreement worth surfacing: the saga just proved
    both stores held the row, so its absence here means something moved."""
    v = _sub()
    c = _Rows()
    row, stamp = _write(v, c)
    c.rows.clear()

    assert v.mark_registration_complete(registered_at=stamp, **row) is False
    assert c.rows == {}, "marking an absent row wrote one"


def test_the_saga_marks_AFTER_the_probe_not_before():
    """Source-level ordering pin: the mark must follow probe_both_stores, or the
    field stops meaning 'both stores confirmed'."""
    src = (_REPO / "agent_fleet" / "mesh_registrar" / "v2_saga.py").read_text(encoding="utf-8")
    probe_at = src.index('name="probe_both_stores"')
    mark_at = src.index("mark_registration_complete(")
    assert probe_at < mark_at, "the completion marker is written before the probe confirms both stores"


@pytest.fixture(scope="module", autouse=True)
def _put_the_loaded_module_back():
    """PUT sys.modules BACK. This file registers a module it loaded by path under a private
    name; left behind it is a name every later file can resolve to this file's copy. The prior
    state -- present OR absent -- is recorded before the first test and restored after the last."""
    saved = {n: (n in sys.modules, sys.modules.get(n)) for n in (_MOD_NAME,)}
    yield
    for n, (had, prior) in saved.items():
        if had:
            sys.modules[n] = prior
        else:
            sys.modules.pop(n, None)
