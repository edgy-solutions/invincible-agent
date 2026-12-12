"""Seals for Engine F. Each one corresponds to a defect this build actually hit.

WHY THESE AND NOT COVERAGE. Every test below was written because something went wrong while
building the engine, or because a neighbouring engine's incident says it will. A test that
merely re-states what the code says is a test that passes when the code is wrong in the same
way — the class this repo names "assert on the claim, not its neighbour".

The five findings sealed here, in the order they were found:

  1. The seed's roundness assertion refused thirty-six rows of a perfectly round seed
     ($75,000 is not a multiple of $50,000). The DATA was right; the ASSERTION was wrong.
  2. Constant performance factors made every period's CPI identical to four decimal places,
     so the series verb could not demonstrate the trend it exists to show.
  3. One name shared by a control account, a WBS element and an OBS element made
     `resolve_instance` return two exact matches in different classes — the router's
     mixed-class abstain, and the flagship question becomes unroutable.
  4. `fin:FundingLine` — the `input_uri` of a registered verb — could not be enumerated, so
     an elicitation for it would fall back to free text believing a provider had considered
     the question.
  5. Widening `_ACCOUNTS` from five columns to seven moved the BAC out from under a
     positional read.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from agent_fleet.finance_agent import main as engine  # noqa: E402
from agent_fleet.finance_agent import lookups, measure_verbs, measures, slots  # noqa: E402
from agent_fleet.finance_agent.entities import MethodRequired  # noqa: E402
from agent_fleet.finance_agent.seed import build_seed, check_consistency  # noqa: E402

FIN = "http://invincible-agent/fin#"
STATE = build_seed()

#: Enumerate and resolve answer only what the caller's program membership allows, so every
#: call below names a caller and the membership check is replaced by a double that admits her.
CALLER = "alice@example.com"


@pytest.fixture
def member(monkeypatch):
    """A caller every program admits, presented as the listings now require (ruled 2026-11-25):
    a VERIFIED bearer whose subject is the body's `user_email`."""
    class _Who:
        authz_id, verified, reason, raw = CALLER, True, "verified", {}
    monkeypatch.setattr(engine, "_current_caller", lambda: _Who())
    monkeypatch.setattr(engine, "can_view_program", lambda program, caller_id, **kw: True)


# ─────────────────────────────────────────────────────────────────────────────
# The seed
# ─────────────────────────────────────────────────────────────────────────────

def test_seed_is_structurally_consistent():
    """Finding 1 and 5. `check_consistency` is the boot gate; if it has anything to say,
    every measure below is computing over a model whose totals do not add up."""
    assert check_consistency(STATE) == []


def test_program_bac_rolls_up_from_the_control_accounts():
    """Finding 5, stated independently of the guard that caught it.

    `build_seed` reads the BAC out of a tuple that has already been widened once. A
    positional read that survived the widening by luck would leave this failing while
    `check_consistency` passed — so the roll-up is asserted here from the OBJECTS, not from
    the table the objects were built from.
    """
    program = STATE.programs[0]
    assert program.bac == sum(c.bac for c in STATE.control_accounts) == 12_000_000


def test_no_two_entities_share_a_label():
    """Finding 3. Two exact matches in different classes make the router abstain, and the
    symptom is a question that cannot be routed while every component reports healthy."""
    labels: dict[str, str] = {}
    for kind, items, key in (
        ("program", STATE.programs, "program_id"),
        ("control_account", STATE.control_accounts, "ca_id"),
        ("work_package", STATE.work_packages, "wp_id"),
        ("wbs", STATE.wbs, "wbs_id"),
        ("obs", STATE.obs, "obs_id"),
        ("funding", STATE.funding, "line_id"),
    ):
        for item in items:
            here = f"{kind}:{getattr(item, key)}"
            prior = labels.setdefault(item.name.lower(), here)
            assert prior == here, f"label {item.name!r} is held by both {prior} and {here}"


def test_the_index_series_actually_moves():
    """Finding 2, and it is the one a coverage-shaped test would never have caught.

    `fin_performance_indices` exists because the DIRECTION OF TRAVEL is the question. With
    constant seed factors it returned CPI 0.8367 six times — a uniform extreme result, which
    is what a broken instrument returns and is indistinguishable from one.

    ASSERTED IN BOTH DIRECTIONS, deliberately: cumulative CPI must FALL and cumulative SPI
    must RISE across the window. One moving series could be read as the whole program
    drifting; two opposing ones can only be two packages behaving differently.
    """
    rows = measures.fin_performance_indices(STATE, program_id="NP-MERIDIAN")
    assert len(rows) >= 4
    cpis = [r["cum_cpi"] for r in rows]
    spis = [r["cum_spi"] for r in rows]
    assert len(set(round(c, 4) for c in cpis)) > 1, "cumulative CPI is flat — no trend to show"
    assert cpis[-1] < cpis[0], "cumulative CPI must degrade across this seed's window"
    assert spis[-1] > spis[0], "cumulative SPI must recover across this seed's window"


def test_notional_data_carries_no_cents():
    """ADR-0045 Decision 4. Notional data must be OBVIOUSLY notional; a figure with cents
    reads as measured rather than invented, and a screenshot of it is a liability."""
    for f in STATE.facts:
        for amount in (f.bcws, f.bcwp, f.acwp):
            assert amount % 5_000 == 0, f"{f.wp_id} {f.period}: {amount} is not round"


# ─────────────────────────────────────────────────────────────────────────────
# The declarations — this engine is born declaring, so the declarations are a contract
# ─────────────────────────────────────────────────────────────────────────────

def test_every_verb_declares_slots_derived_from_its_signature():
    """The declaration must come from `inspect.signature`, not from a remembered list — so
    a parameter added to a measure without a declaration is a failure, not a silence."""
    import inspect
    for fn in measures.OUTPUT_URI:
        declared = {s["name"] for s in slots.slots_for(fn)}
        actual = set(inspect.signature(getattr(measures, fn)).parameters) - {"state"}
        assert declared == actual, f"{fn}: declared {declared} != signature {actual}"


def test_the_eac_method_values_come_out_of_the_literal():
    """The refusal names three methods. If those names were typed into a message rather than
    read from `EACMethod`, a fourth formula would ship with a refusal that omits it."""
    method = next(s for s in slots.slots_for("fin_eac_calculation") if s["name"] == "method")
    assert method["kind"] == "spoken-mandatory"
    assert method["required"] is True
    assert method["values"] == list(measures.EAC_METHODS)
    assert "default" not in method, "a default method is the one thing ADR-0045 forbids"
    for name in measures.EAC_METHODS:
        assert name in slots.refusal_for("fin_eac_calculation", [method])


def test_window_declares_a_container_not_a_scalar():
    """Lane 1's measured bug, which this module must not reinstate: an over-eager Optional
    unwrap declared a `list[str]` slot as `str`, a router sent the bare string, and the
    engine refused by naming CHARACTERS — blaming itself for the declaration's lie."""
    for fn in measures.OUTPUT_URI:
        window = next((s for s in slots.slots_for(fn) if s["name"] == "window"), None)
        if window is not None:
            assert window["type"].startswith("list["), f"{fn}.window declared {window['type']}"


def test_instance_slots_declare_a_referent_class():
    """A spoken id slot with no referent leaves the filler emitting a NAME into an id slot —
    the largest single failure class in the planning engine's corpus."""
    for fn in measures.OUTPUT_URI:
        for slot in slots.slots_for(fn):
            if slot["name"].endswith("_id") and slot["kind"].startswith("spoken"):
                assert slot.get("referent", "").startswith(FIN), f"{fn}.{slot['name']}"


# ─────────────────────────────────────────────────────────────────────────────
# Registration and routing surface
# ─────────────────────────────────────────────────────────────────────────────

def test_every_verb_has_both_ends_of_contract_d_declared_in_the_ttl():
    """THE PLANNING ENGINE'S TWELVE 422s, PREVENTED. Contract D refuses a batch ATOMICALLY
    and the engine keeps serving healthy while none of its verbs route — a failure invisible
    to `kubectl get pods`. Every input and output URI is checked against the TTL FILE here,
    which is the only check available before a prime runs."""
    ttl = (REPO / "setup" / "ontologies" / "finance_extension.ttl").read_text(encoding="utf-8")
    mesh_ttl = (REPO / "setup" / "ontologies" / "mesh_system.ttl").read_text(encoding="utf-8")
    declared = ttl + mesh_ttl
    for v in engine.VERBS:
        for uri in (v["input_uri"], measures.OUTPUT_URI[v["fn"]]):
            local = uri.rsplit("#", 1)[-1]
            prefix = "fin:" if uri.startswith(FIN) else "mesh:"
            assert f"{prefix}{local} a owl:Class" in declared, (
                f"{uri} is registered by {v['verb']} but declared in no seeded TTL — "
                f"Contract D would refuse the whole batch with a 422"
            )


def test_every_registered_input_class_can_be_resolved_or_enumerated():
    """Finding 4. A verb registered on a class no provider holds is a verb nobody can be
    asked for, and the only symptom is an elicitation offering free text."""
    assert engine._unroutable_classes() == []


def test_referent_map_entries_are_attached_or_declared():
    """Every `_REFERENT_KIND` key must be a real slot, or be declared as not-yet-attached.

    FOUND 2026-08-30: three entries (`wp_id`, `wbs_id`, `obs_id`) map to classes no verb
    declares a parameter for. They are inert — `slots_for` attaches a referent only to a
    parameter that exists — but an inert entry that reads as live is the remembered-list shape
    this module exists to remove. Kept and DECLARED; this seal is what keeps the declaration
    honest when a verb finally takes one.
    """
    declared = {sl["name"] for v in engine.VERBS for sl in slots.slots_for(v["fn"])}
    for key in slots._REFERENT_KIND:
        assert key in declared or key in slots.UNATTACHED_REFERENTS, (
            f"_REFERENT_KIND['{key}'] names no declared slot and is not in "
            f"UNATTACHED_REFERENTS — either wire it or declare it"
        )
    for key in slots.UNATTACHED_REFERENTS:
        assert key not in declared, (
            f"'{key}' IS a declared slot now — remove it from UNATTACHED_REFERENTS so the "
            f"referent actually attaches"
        )


def test_every_resolvable_class_leads_somewhere_or_says_why_not():
    """The REVERSE of test_every_registered_input_class_can_be_resolved_or_enumerated.

    FOUND 2026-08-30 by measuring the live resolver, not by reading the code: three classes
    (`OBSElement`, `WBSElement`, `WorkPackage`, 19 members between them) resolve and enumerate
    while NO verb takes them as `input_uri`. A spoken name landing on one sets a routing
    subject nothing serves — the resolver reports success and the question dies a hop later.

    Here it is deliberate (they are drill-down referents inside the variance tree), so they
    are declared in `_NO_VERB_BY_DESIGN`. This seal is that the NEXT one has to be declared
    too, rather than discovered by a measurement somebody happened to run.
    """
    assert engine._dead_end_classes() == []


def test_the_two_direction_checks_are_not_the_same_check():
    """Both directions must be sealed, and a negative control proves they are distinct.

    Removing a class from `_NO_VERB_BY_DESIGN` must trip the REVERSE check while the FORWARD
    check stays clean — otherwise one of them is redundant and a reader will delete the wrong
    one.
    """
    original = set(engine._NO_VERB_BY_DESIGN)
    try:
        engine._NO_VERB_BY_DESIGN.discard(FIN + "WorkPackage")
        assert engine._dead_end_classes() == [FIN + "WorkPackage"]
        assert engine._unroutable_classes() == []
    finally:
        engine._NO_VERB_BY_DESIGN.clear()
        engine._NO_VERB_BY_DESIGN.update(original)
    assert engine._dead_end_classes() == []


def test_the_two_provider_verbs_target_classes_lane_1_declared():
    """Contract D again, on the provider registrations. `mesh:InstanceClass` and
    `mesh:InstanceEnumeration` are Lane 1's, and Engine F's seed queues behind them — a
    permanent 422 with no retry if they are absent when this engine registers."""
    mesh_ttl = (REPO / "setup" / "ontologies" / "mesh_system.ttl").read_text(encoding="utf-8")
    for local in ("InstanceIdentifier", "InstanceResolution",
                  "InstanceClass", "InstanceEnumeration"):
        assert f"mesh:{local} a owl:Class" in mesh_ttl


def test_the_ttl_is_registered_with_the_prime():
    """A TTL nothing ingests is a declaration the graph never sees. The ontology-seed hook
    runs ONE hardcoded MRO script; the prime's manifest is the path a domain TTL takes."""
    prime = (REPO / "setup" / "prime_databases.py").read_text(encoding="utf-8")
    assert '"path": "ontologies/finance_extension.ttl"' in prime
    # The domain must match what the verbs register under, or the resolver's domain-scoped
    # query returns nothing and the cascade is silent.
    # THE DOMAIN THE VERBS REGISTER UNDER AND THE DOMAIN THE TTL IS SEEDED UNDER MUST BE
    # THE SAME NAME. The resolver queries by semantic domain, so a mismatch produces a
    # silent UNKNOWN cascade — no error, just an answer that never arrives. Compared against
    # `engine.DOMAINS` rather than a literal typed twice here, because a test that repeats
    # the value it is checking cannot detect the value being wrong.
    for domain in engine.DOMAINS:
        assert f'"domain": "{domain}"' in prime, (
            f"engine-fin registers verbs under {domain} but no seeded TTL carries that domain"
        )


def test_engine_f_does_not_squat_on_the_presentation_agent_name():
    """§0 of the runbook, sealed. `engine-f` is the presentation agent; a finance engine
    answering at that name takes /render_ui down fleet-wide, and the first symptom is cards
    failing to draw three layers away."""
    assert engine.VERBS, "catalogue is empty"
    chart = (REPO / "helm" / "invincible-agent" / "templates" / "engines.yaml").read_text(
        encoding="utf-8")
    assert '"component" "engine-fin" "values" .Values.engineFinance' in chart
    assert '"component" "engine-f" "values" .Values.engineF' in chart, (
        "the presentation agent's entry must survive unchanged"
    )
    values = (REPO / "helm" / "invincible-agent" / "values.yaml").read_text(encoding="utf-8")
    assert "name: presentation-agent" in values, "engineF must still be the presentation agent"


# ─────────────────────────────────────────────────────────────────────────────
# The designed refusal — ADR-0045's demo beat
# ─────────────────────────────────────────────────────────────────────────────

def test_a_bare_eac_is_refused_and_the_refusal_names_the_choice():
    """ADR-0045: a bare 'what's the EAC' is REFUSED, with the refusal naming the choice.
    Refusing without naming the alternative is a dead end wearing a gate's clothes."""
    with pytest.raises(MethodRequired) as exc:
        measures.fin_eac_calculation(STATE, program_id="NP-MERIDIAN", method=None)
    message = str(exc.value)
    for name in measures.EAC_METHODS:
        assert name in message
    assert "no default" in message.lower()


def test_the_three_eac_methods_disagree_materially():
    """THE ARGUMENT FOR THE MANDATORY SLOT, ASSERTED IN DATA. If the three formulas agreed
    on this seed, the refusal would be pedantry rather than honesty — so the seed is
    required to keep them apart by a margin that changes a decision."""
    eacs = {
        m: measures.fin_eac_calculation(STATE, program_id="NP-MERIDIAN", method=m)[0]["eac"]
        for m in measures.EAC_METHODS
    }
    bac = STATE.programs[0].bac
    spread = max(eacs.values()) - min(eacs.values())
    assert spread / bac > 0.10, (
        f"the EAC methods span only {spread:,.0f} on a {bac:,.0f} budget; the mandatory "
        f"method slot is only defensible while they disagree materially"
    )


def test_the_route_refuses_a_missing_mandatory_slot_before_calling_the_verb(member):
    """The refusal must be reachable by the ROUTER, not only by a direct caller — that is
    what declaring slots from day one buys, and it is why the message is built from the
    declaration rather than from a string."""
    from fastapi.testclient import TestClient
    with TestClient(engine.app) as client:
        r = client.post("/measure/fin_eac_calculation",
                        json={"params": {"program_id": "NP-MERIDIAN"}, "user_email": CALLER})
        assert r.status_code == 422
        detail = r.json()["detail"]
        assert detail["needs_slots"] == ["method"]
        for name in measures.EAC_METHODS:
            assert name in detail["question"]


def test_an_unknown_subject_is_not_an_empty_result(member):
    """'The model does not capture X' and 'the query found nothing' are different claims,
    and collapsing them is how a typo becomes a confident zero."""
    from fastapi.testclient import TestClient
    with TestClient(engine.app) as client:
        r = client.post("/measure/fin_burn_rate", json={"params": {"program_id": "NOPE"}, "user_email": CALLER})
        assert r.status_code == 422
        assert "not_in_model" in r.json()["detail"]


# ─────────────────────────────────────────────────────────────────────────────
# Arithmetic that a reader will check by hand
# ─────────────────────────────────────────────────────────────────────────────

def test_variance_drivers_sum_to_the_variance_they_explain():
    """FAVOURABLE CONTRIBUTORS ARE RANKED TOO. Ranking only the unfavourable rows produces
    magnitudes summing to MORE than the variance they claim to explain, and the first reader
    who adds them up finds the numbers do not work."""
    total = measures.fin_variance_analysis(STATE, program_id="NP-MERIDIAN")[0]["variance"]
    drivers = measures.fin_variance_drivers(
        STATE, program_id="NP-MERIDIAN", level="work_package", top_n=99)
    assert drivers, "a program with a variance has contributors"
    assert abs(sum(d["contribution"] for d in drivers) - total) < 1e-6
    assert any(d["favourable"] for d in drivers), "the seed's favourable tail must be ranked"


def test_the_decomposition_accounts_for_everything_it_drops():
    """A tree whose material children do not sum to the parent must say so. Contributors
    that silently do not add up is the arithmetic lie this engine is most able to tell."""
    root = measures.fin_variance_analysis(STATE, program_id="NP-MERIDIAN")[0]
    kids = sum(c["variance"] for c in root.get("contributors", []))
    assert abs(kids + root.get("residual", 0.0) - root["variance"]) < 1e-6


def test_the_funding_grid_shows_all_three_states_and_the_ladder_holds():
    """SHORTFALL_GRID is REUSED, not re-minted (ADR-0045 Decision 3), so the cells must
    carry the grid's own vocabulary — a finance-specific state string would leave the card
    with no colour and the fix in another repository."""
    rows = measures.fin_funding_status(STATE, program_id="NP-MERIDIAN", window=["FY26-06"])
    assert {r["state"] for r in rows} == {"short", "pledged-not-firm", "met"}
    for r in rows:
        assert r["expended"] <= r["obligated"] <= r["authorized"], "the ladder is an invariant"
        # Both vocabularies on every cell: the grid's names so the existing renderer works,
        # and IPMDAR's so the payload speaks the analyst's words.
        assert (r["required"], r["committed"], r["secured"]) == (
            r["authorized"], r["obligated"], r["expended"])
        for field in ("value_label", "value_unit", "scope_label"):
            assert r.get(field), f"SHORTFALL_GRID's contract requires {field}"


def test_indices_rows_never_name_a_field_value_unit():
    """ACCOMMODATION A2 IS RETIRED — the hazard it defended against no longer exists.

    WHAT A2 WAS. `fin_performance_indices` named its row-level unit field `amount_unit`
    rather than `value_unit`, because the projector falls back to `rows[0].get(field)` for
    each of an archetype's passthrough fields, and PERIOD_SERIES declared `value_unit` in
    its passthrough. A row field spelled `value_unit` would have been LIFTED to the card
    envelope and drawn as the series' unit — a dollar sign on a chart of CPI and SPI.

    WHY IT IS RETIRED. This verb now binds to MULTI_SERIES, whose passthrough is
    `("series", "value_label", "scope_label")` and carries NO card-level unit at all: the
    unit belongs to each declared series, and CPI and SPI declare none, which is how the
    contract says "dimensionless". There is nothing left to lift.

    ⛔ THE ASSERTION IS NOT DELETED, IT IS REPOINTED AT THE REASON. A2 was a workaround and
    its seal guarded the workaround; this guards the DESIGN PROPERTY that made the
    workaround unnecessary. If MULTI_SERIES ever regains a card-level unit in its
    passthrough, the lift hazard returns for every dimensionless series in the fleet — and
    that is the change this test should fail on, not a rename.

    A design that makes an accommodation UNNECESSARY is better than one that seals it. The
    retirement is recorded rather than performed silently, because the next reader will find
    `amount_unit` and wonder why it is not `value_unit` — and the answer is now "no reason,
    it is an ordinary field name" rather than the load-bearing one it used to be.
    """
    import sys, pathlib, re
    src = (pathlib.Path(__file__).resolve().parents[2] / "agent_fleet" /
           "presentation_agent" / "main.py").read_text(encoding="utf-8")
    block = re.search(r'"MULTI_SERIES": \("rows", \(([^)]*)\)\)', src)
    assert block, "MULTI_SERIES is not in the projector table — the binding moved again"
    passthrough = block.group(1)
    assert "unit" not in passthrough, (
        f"MULTI_SERIES regained a card-level unit in its passthrough ({passthrough.strip()}). "
        "The projector lifts each passthrough field from rows[0], so a row field matching it "
        "would be promoted to the card — which is exactly the hazard accommodation A2 "
        "existed to defeat. Units belong to the SERIES here; a card-level unit re-opens the "
        "dollar-sign-on-a-ratio failure for every dimensionless series."
    )

    # The amounts beside the ratios still have a unit and it must still be stated. That was
    # always true independently of the lift, so it survives the retirement.
    rows = measures.fin_performance_indices(STATE, program_id="NP-MERIDIAN")
    assert rows, "the seed must produce a series for this seal to mean anything"
    for row in rows:
        assert row.get("amount_unit"), (
            "the amounts beside the ratios have a unit and it must be stated"
        )

def test_performance_indices_carry_no_currency(member):
    """CPI is a ratio. A dollar sign on 0.85 is a lie the producer told, and the absence of
    the verb's row declaring no `unit` is the assertion that prevents it."""
    assert not measure_verbs.row_unit(engine.SOURCES["fin_performance_indices"])
    from fastapi.testclient import TestClient
    with TestClient(engine.app) as client:
        body = client.post("/measure/fin_performance_indices",
                           json={"params": {"program_id": "NP-MERIDIAN"}, "user_email": CALLER}).json()
    assert "value_unit" not in body


def test_every_response_discloses_that_the_data_is_notional(member):
    """A finance figure that leaves this engine without saying it is notional is a figure
    somebody can paste into a deck. A docstring is not visible from a screenshot."""
    from fastapi.testclient import TestClient
    with TestClient(engine.app) as client:
        for fn in measures.OUTPUT_URI:
            if fn in lookups.LOOKUP_FNS | {"fin_drill_rows"}:
                continue  # (fin_drill_rows: a page of rows, no program, its own seals) asset-only lookups (ruled 2026-11-25): the asset's own banner, never the seed's
            params = {"program_id": "NP-MERIDIAN"}
            if fn == "fin_eac_calculation":
                params["method"] = "CPI"
            body = client.post(f"/measure/{fn}", json={"params": params, "user_email": CALLER}).json()
            assert "NOTIONAL" in body["data_provenance"]


# ─────────────────────────────────────────────────────────────────────────────
# The provider contract — tested by the payload the CONSUMER actually sends
# ─────────────────────────────────────────────────────────────────────────────
#
# ⛔ THESE EXIST BECAUSE EVERY CHECK ABOVE PASSED WHILE THE PROVIDER WAS UNCALLABLE.
#
# Engine F registered as a `mesh:resolveInstance` and `mesh:enumerateInstances` provider and
# could not be reached by either. The graph read 8 edges by name, non-null, at the right FQDN
# endpoint; `/health` was green; all six finance verbs answered. And:
#
#   * the resolver required `text` while the fan-out sends `identifier`  -> 422 on every call
#   * both providers emitted `identity` while consumers read `instance_id`
#
# A PROVIDER IS NOT TESTED BY ITS REGISTRATION. IT IS TESTED BY THE PAYLOAD ITS CONSUMER
# ACTUALLY SENDS. So these seals do not restate what this module believes the shape to be —
# they drive the REAL consumer, and they read the REAL fan-out's request from its own source.


def test_resolve_accepts_the_payload_the_fanout_actually_sends(member):
    """Engine O sends `{"identifier": ..., "query": ...}`. Anything else is a 422 in prod.

    The `text` spelling this engine shipped with was invisible to every registration check
    because a registration describes an edge, not a payload.
    """
    from fastapi.testclient import TestClient
    with TestClient(engine.app) as client:
        r = client.post("/resolve_instance",
                        json={"identifier": "meridian", "query": "what is the EAC",
                              "user_email": CALLER})
        assert r.status_code == 200, f"the fan-out's own payload was refused: {r.text[:200]}"
        assert r.json()["candidates"], "identifier reached the scorer but matched nothing"


def test_the_fanout_request_shape_is_read_from_engine_o_not_remembered():
    """DERIVED, NOT TRANSCRIBED. If Engine O's fan-out changes its request keys, this fails
    rather than quietly describing a contract that moved."""
    import ast
    src = (REPO / "agent_fleet" / "ontology_service" / "main.py").read_text(encoding="utf-8")
    fn = next(n for n in ast.walk(ast.parse(src))
              if isinstance(n, ast.AsyncFunctionDef) and n.name == "_call_resolver")
    sent = {k.value for n in ast.walk(fn) if isinstance(n, ast.Call)
            and getattr(n.func, "attr", "") == "post"
            for kw in n.keywords if kw.arg == "json" and isinstance(kw.value, ast.Dict)
            for k in kw.value.keys if isinstance(k, ast.Constant)}
    # 2026-10-10: the caller (`user_email`, `entitled_domains`) joined the body so an
    # origin-scoped provider can gate on who asked. Engine-fin reads the two identity fields
    # and need not read the caller, but it must not REFUSE the body that carries it.
    assert sent == {"identifier", "query", "user_email", "entitled_domains"}, (
        f"Engine O's resolver fan-out now sends {sorted(sent)} — re-read it and "
        "re-align engine-fin's ResolveRequest rather than trusting this test's memory"
    )
    fields = set(engine.ResolveRequest.model_fields)
    assert {"identifier", "query"} <= fields, fields
    assert engine.ResolveRequest.model_config.get("extra") != "forbid", (
        "engine-fin forbids extra fields, so every fan-out call carrying the caller is a 422")
    assert "text" not in fields, (
        "a `text` alias reintroduces two correct spellings for one field, which is how the "
        "next engine copies the wrong one"
    )


def test_resolve_candidates_carry_the_key_engine_o_parses(member):
    """Engine O reads `c.get("instance_id")` and coerces a miss to "" — so the wrong key
    yields candidates that resolve 'successfully' with no usable id."""
    from fastapi.testclient import TestClient
    with TestClient(engine.app) as client:
        cands = client.post("/resolve_instance",
                            json={"identifier": "meridian",
                                  "user_email": CALLER}).json()["candidates"]
    assert cands
    for c in cands:
        assert c.get("instance_id"), f"candidate has no instance_id: {c}"
        assert "identity" not in c, "the old key is back; Engine O will read '' for every row"
        for f in ("class_uri", "label", "score"):
            assert f in c, f"Engine O's parser reads {f}"


def test_the_real_disposition_builds_a_real_menu_from_engine_f_members(member):
    """THE SEAL THAT WOULD HAVE CAUGHT THE SILENT HALF, and it drives the actual consumer.

    `decide_disposition` builds options from `m.get("instance_id")` and FILTERS OUT members
    lacking it. With the old `identity` key engine-fin answered "here are 5 members" and the
    disposition produced ZERO options — no error, anywhere. An ask on a finance instance slot
    fell to free text while a good menu sat one field name away.

    This does not assert a field name. It injects engine-fin's REAL enumerate output into the
    REAL `decide_disposition` and requires a populated menu to come out.
    """
    import sys
    sys.path.insert(0, str(REPO / "src"))
    from iagent_pure.slot_disposition import decide_disposition

    from fastapi.testclient import TestClient
    with TestClient(engine.app) as client:
        def enumerate_class(class_uri):
            return client.post("/enumerate_instances",
                               json={"class_uri": class_uri, "limit": 8,
                                     "user_email": CALLER}).json()

        disp = decide_disposition(
            accepted={},
            declared=[{"name": "program_id", "kind": "spoken-mandatory", "required": True,
                       "type": "str", "referent": FIN + "ControlAccount"}],
            resolution={},
            enumerate_class=enumerate_class,
        )

    assert disp.options, (
        "the real disposition built an EMPTY menu from engine-fin's members — this is the "
        "silent failure: 'here are N members' in, zero options out, no error"
    )
    assert all(o[0] for o in disp.options), f"an option has a blank id: {disp.options}"
    assert len(disp.options) == 5, f"expected the 5 control accounts, got {disp.options}"


def test_enumerate_outcomes_match_the_contract_setting_peer(member):
    """engine-p sets the contract; engine-fin matches it rather than inventing spellings."""
    from fastapi.testclient import TestClient
    with TestClient(engine.app) as client:
        def enum(cls):
            return client.post("/enumerate_instances",
                               json={"class_uri": FIN + cls, "limit": 8,
                                     "user_email": CALLER}).json()
        members = enum("ControlAccount")
        assert members["outcome"] == "members" and members["count"] == 5
        assert all("instance_id" in m and "label" in m for m in members["members"])

        too_many = enum("WorkPackage")
        assert too_many["outcome"] == "too_many"
        assert too_many["count"] == 9, "the count is what makes free text legitimate"
        assert too_many.get("members") == [], "carried empty, matching engine-p"
        assert "bound" in too_many, "engine-p spells it `bound`; do not invent `limit`"

        unsup = enum("PerformanceMeasurementBaseline")
        assert unsup["outcome"] == "unsupported"
        assert unsup.get("reason"), "the disposition surfaces this reason verbatim"
        assert unsup.get("members") == []


# ─────────────────────────────────────────────────────────────────────────────
# The credential posture
# ─────────────────────────────────────────────────────────────────────────────

def test_the_engine_holds_no_standing_credential(tmp_path):
    """ADR-0045 Decision 5 / ADR-0044. The engine reads through the mesh with a ticket the
    BROKER mints, per request, carrying the CALLER'S identity. A source that could read a
    standing secret or a connection string is a source where the degraded mode can silently
    become the privileged one."""
    src = (REPO / "agent_fleet" / "finance_agent" / "main.py").read_text(encoding="utf-8")
    for forbidden in ("DATABASE_URL", "POSTGRES_PASSWORD", "AWS_SECRET_ACCESS_KEY",
                      "connection_string", "MESH_DEV_TOKEN"):
        assert forbidden not in src, f"engine-fin must not read {forbidden}"
    # The ONE secret it reads is its own registration identity, and it is named at the call
    # site rather than derived from the component name — the law that cost a silent 401.
    assert 'secret_env="ENGINE_FIN_CLIENT_SECRET"' in src
    assert 'client_id="iagent-finance-agent"' in src


def test_the_ticketed_read_refuses_without_a_callers_identity():
    """A read that cannot say who it is for must not be performed: the narrowing that makes
    it safe is keyed on exactly that, and an ambient-identity ticket narrows rows for
    whoever the ENGINE is rather than whoever ASKED."""
    # BEHAVIOUR, not source text: called with no caller in scope, it refuses with a 401 and has
    # not so much as loaded the mesh client. (The identity matrix, through the route, is in
    # test_fin_inputs_resolver.py.)
    from fastapi import HTTPException
    from agent_fleet.finance_agent import asset_inputs

    def never():
        raise AssertionError("an unidentified read must not load the client")

    real = asset_inputs._load_client
    asset_inputs._load_client = never
    try:
        with pytest.raises(HTTPException) as ei:
            engine.mesh_ticketed_read("urn:li:dataset:(x,y,z)")
    finally:
        asset_inputs._load_client = real
    assert ei.value.status_code == 401
    assert ei.value.detail.startswith("a governed finance read requires the caller's id")


# ── THE TWO SEALS FOR THE PRODUCER-STATED VERDICTS (2026-09-02) ────────────────────────

def test_every_declared_series_key_exists_as_a_row_field():
    """PRESENCE IS NOT CONTENT. A declared key with no data draws an EMPTY LINE.

    `series` tells the card which keys to plot. A key that no row carries is not a refusal —
    the contract's refusal is "a declared series appears in no row", so the card is entitled
    to refuse, but a subtler failure is a key present on SOME rows: the line draws with holes
    and nothing anywhere says the producer declared something it does not emit.

    Asserted over EVERY row, not merely one, and over the declaration rather than a
    remembered key list, so a seventh series inherits the guard.
    """
    from agent_fleet.finance_agent import measures as _m
    for fn_name, decl in _m.SERIES.items():
        rows = getattr(_m, fn_name)(STATE, program_id="NP-MERIDIAN")
        assert rows, f"{fn_name}: no rows — the check would be vacuous"
        for spec in decl:
            key = spec["key"]
            holes = [i for i, r in enumerate(rows) if not isinstance(r.get(key), (int, float))]
            assert not holes, (
                f"{fn_name} declares series {key!r}; rows {holes[:3]} carry no number under it. "
                f"The card plots a line with holes and no layer reports the gap."
            )


def test_favourable_follows_the_CONVENTION_and_not_the_sign():
    """⛔ THE MUTATION THAT MUST FLIP THE VERDICTS, and the one that must not.

    `favourable` is meaningless unless it is derived from the declared convention. If it were
    written `variance > 0` at each call site it would still be CORRECT today and would agree
    with `_variance`'s docstring by coincidence — and nothing would tie them together, so the
    day the convention changed the verdicts would silently keep the old meaning.

    So this asserts the DERIVATION, in both directions:

      * mutate the CONVENTION  -> every verdict flips
      * mutate nothing but re-read the same signs -> nothing flips

    The second half is what makes the first meaningful: a test that only checked "verdicts
    exist" would pass against a hardcoded sign test.
    """
    from agent_fleet.finance_agent import measures as _m

    def verdicts():
        tree = _m.fin_variance_analysis(STATE, program_id="NP-MERIDIAN")[0]
        out, stack = [], [tree]
        while stack:
            n = stack.pop()
            out.append((n["entity_name"], n["variance"] > 0, n.get("favourable")))
            stack.extend(n.get("contributors") or [])
        drivers = [(r["entity_name"], r["contribution"] > 0, r["favourable"])
                   for r in _m.fin_variance_drivers(STATE, program_id="NP-MERIDIAN")]
        return out + drivers

    baseline = verdicts()
    assert baseline, "no nodes — the check would be vacuous"
    assert any(v for _n, _p, v in baseline), "no favourable node in the seed — half the seal is untested"
    assert any(v is False for _n, _p, v in baseline), "no unfavourable node — the other half is untested"

    # Under the declared convention, positive == favourable. Pinned so the next assertion means
    # something: it is this agreement the mutation must break.
    for name, positive, fav in baseline:
        if fav is not None:
            assert fav is positive, f"{name}: verdict disagrees with the declared convention"

    original = dict(_m._FAVOURABLE_WHEN_POSITIVE)
    try:
        _m._FAVOURABLE_WHEN_POSITIVE["cost"] = not original["cost"]
        flipped = verdicts()
    finally:
        _m._FAVOURABLE_WHEN_POSITIVE.clear()
        _m._FAVOURABLE_WHEN_POSITIVE.update(original)

    assert len(flipped) == len(baseline)
    for (n0, p0, v0), (n1, p1, v1) in zip(baseline, flipped):
        assert n0 == n1 and p0 == p1, "the DATA moved — the mutation must change only the verdict"
        if v0 is None:
            assert v1 is None, f"{n0}: a neutral node gained a verdict from a convention flip"
        else:
            assert v1 is not v0, (
                f"{n0}: the convention was inverted and the verdict did NOT move. `favourable` "
                f"is being read off the sign rather than derived from the convention."
            )

    assert verdicts() == baseline, "the convention was not restored — later tests would inherit it"


def test_every_declared_verb_has_both_ends_of_contract_d_declared_in_the_ttl(monkeypatch):
    """The same seal as above for verbs a deployment DECLARES (sample overlay). A declared output
    class missing from the TTL is the planning engine's twelve 422s again: Contract D refuses the
    whole registration batch atomically, built-ins included."""
    sample = REPO / "policy" / "overlays" / "sample" / "measure_verbs"
    monkeypatch.setenv("MEASURE_VERB_OVERLAY_DIRS", str(sample))
    declared = engine._load_declared()
    assert declared, "the sample overlay declares no measure"
    monkeypatch.setattr(engine, "DECLARED", declared)
    ttl = (REPO / "setup" / "ontologies" / "finance_extension.ttl").read_text(encoding="utf-8")
    mesh_ttl = (REPO / "setup" / "ontologies" / "mesh_system.ttl").read_text(encoding="utf-8")
    text = ttl + mesh_ttl
    for call in engine._registration_calls():
        for uri in (call["input_uri"], call["output_uri"]):
            local = uri.rsplit("#", 1)[-1]
            prefix = "fin:" if uri.startswith(FIN) else "mesh:"
            assert f"{prefix}{local} a owl:Class" in text, (
                f"{uri} is registered by {call['verb']} but declared in no seeded TTL")


def test_a_declared_verbs_slots_equal_its_subject_verbs_and_name_referents_when_ids(monkeypatch):
    sample = REPO / "policy" / "overlays" / "sample" / "measure_verbs"
    monkeypatch.setenv("MEASURE_VERB_OVERLAY_DIRS", str(sample))
    declared = engine._load_declared()
    monkeypatch.setattr(engine, "DECLARED", declared)
    twin = {s["name"]: s for s in slots.slots_for("fin_performance_indices")}
    (method,) = [s for s in slots.slots_for("fin_eac_calculation") if s["name"] == "method"]
    seen = set()
    for row in declared.values():
        for s in engine._declared_slots(row):
            # no twin: the ROW'S calendar, its two bases, or its contract's versions, each in its declared
            # order and in the shape of an existing required enum
            if s["name"] in engine.measure_verbs._PERIOD_PARAMS + engine.measure_verbs._VERSION_PARAMS:
                values = {"period": engine._row_calendar_labels(row),
                          "basis": ("period", "cumulative")}.get(s["name"]) or row.contract.versions
                # the shape is method's; its words (label, value_labels) are its own, never method's
                words = ("label", "value_labels")
                assert {k: v for k, v in s.items() if k not in words} == {
                    **{k: v for k, v in method.items() if k not in words},
                    "name": s["name"], "values": list(values)}, row.measure_id
                assert s["label"] and s["label"] != method["label"], row.measure_id
                assert list(s["value_labels"]) == list(values), row.measure_id
                assert s["values"], row.measure_id
                seen.add(s["name"])
                continue
            assert s == twin[s["name"]], f"{row.measure_id}.{s['name']} drifted from its twin"
            if s["name"].endswith("_id") and s["kind"].startswith("spoken"):
                assert s.get("referent", "").startswith(FIN), f"{row.measure_id}.{s['name']}"
    assert seen == set(engine.measure_verbs._PERIOD_PARAMS + engine.measure_verbs._VERSION_PARAMS), "a sample lists each"
