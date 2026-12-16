"""The gate keeps cortex-bff and engine-o: every configured egress flow SURVIVES the rendered policies.

The sibling arms check the two halves of an admission against EACH OTHER (the join) and the store
policies against an allowlist. None of them asks the question the gate-on roll lives or dies on:
does the pod's actual configuration still work once the policies apply? This file answers it by
EVALUATING the rendered policies (tests/netpol_eval.py, a dry-run NetworkPolicy evaluator) against
flows DERIVED from the render -- every URL / host:port in the env of the cortex-bff and engine-o
Deployments (direct env + every ConfigMap / Secret they pull in), plus kube-dns.

  a  every derived cortex-bff flow is allowed
  b  every derived engine-o flow is allowed
  c  the evaluator's own controls: a target outside engine-o's directCallers is DENIED by egress,
     a caller outside postgresql's ingress is DENIED by ingress, an unlisted off-cluster address
     is DENIED, and with the gate off everything is allowed
  d  the derived destination set equals a recorded set (a derivation that finds nothing, or
     silently loses a flow, cannot pass)
  e  the exclusion list is fresh: every excluded key still exists, and still means what its
     reason says; every string-compared key (COMPARED) still exists on its workload, and every
     in-cluster Service it names is also reached by a checked key, so it cannot hide a flow
  f  every networkPolicy.directCallers entry is a configured flow that needs it: the caller carries
     `via`, `via` names a Service backed by `store`, and the flow is cut without the entry

The off-cluster model endpoint, MinIO and DataHub GMS are not chart components, so no podSelector
can name them; the overlay tests/fixtures/netpol/values-flows.yaml carries them as ipBlock rules
on RFC 5737 documentation addresses (the shape a local values file would take). The gate stays
OFF in values-sandbox.yaml. Hook-Job pods, CNI enforcement and port-forward paths are not modelled.

Run: uv run pytest tests/test_networkpolicy_flows_survive.py -v
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_REPO / "tests"))
import netpol_eval as ne  # noqa: E402

_CHART = _REPO / "helm" / "invincible-agent"
_SANDBOX = _CHART / "values-sandbox.yaml"
_OVERLAY = _REPO / "tests" / "fixtures" / "netpol" / "values-flows.yaml"
# Rendered in the namespace the chart is deployed to, so the derived hosts carry that namespace's
# suffix. Rendering with none put every host in `default` -- the legacy-DNS spelling the ratchet in
# tests/routing/test_no_legacy_dns_references.py refuses (architect 10-17: fix it, not allowlist it).
_NAMESPACE = "sandbox"
_FQDN = f".{_NAMESPACE}.svc.cluster.local"

pytestmark = pytest.mark.skipif(
    shutil.which("helm") is None,
    reason="the `helm` binary is not on PATH: a declared condition, not a probe of any cluster",
)

BFF, ENGINE_O = "iagent-cortex-bff", "iagent-engine-o"

# Hosts that are not Services of this render but ARE destinations: the test gives each a
# documentation-range IP and the overlay's extraEgress an ipBlock for it.
EXTERNAL_HOSTS = {"iagent-minio": "192.0.2.20", "datahub-datahub-gms": "192.0.2.30"}

# Values that are NOT destinations. key -> (kind, reason). `unrendered` also asserts the host is
# still not a Service of the render; `public` asserts it is a dotted name outside the cluster.
EXCLUDED = {
    "DATAHUB_FRONTEND_URL": ("public", "the public, browser-facing DataHub UI link; no pod calls it"),
    "LANGGRAPH_SUPPORT_SVC_URL": ("unrendered", "engine-b is disabled in sandbox; its Service is not rendered"),
    "SWARMS_SCRAPER_URL": ("unrendered", "engine-c is disabled in sandbox; its Service is not rendered"),
    "SUPERSET_URL": ("unrendered", "values.yaml default for a Superset no workload of this release provides"),
}

# Values that hold URLs but are only ever COMPARED as strings, per workload: an accepted-issuer list
# is matched against a token's `iss` claim; no pod connects to it. Signing keys come from a JWKS URL,
# which stays a destination. These are not destinations, so they are left out of the derived set
# as well as the live flows (unlike EXCLUDED, whose values are destinations nobody calls here).
COMPARED = {
    BFF: {"BFF_JWT_ACCEPTED_ISSUERS": "accepted token issuers, compared with `iss` (src/iagent/auth.py)"},
    ENGINE_O: {"MESH_JWT_ACCEPTED_ISSUERS": "accepted token issuers, compared with `iss`; keys come from MESH_JWT_JWKS_URL"},
}

# The destination set of both sources (host without the namespace suffix, port), printed once from
# the render and recorded. cortex-bff additionally carries ELECTRIC_UPSTREAM_URL.
_COMMON = {
    ("192.0.2.10", 11434), ("datahub-datahub-gms", 8080), ("datahub.edgy-solutions.com", 443),
    ("iagent-central-gateway", 8090), ("iagent-cortex-bff", 8090), ("iagent-dagster", 3000),
    ("iagent-data-analyst", 8089), ("iagent-engine-a", 8081), ("iagent-engine-b", 8082),
    ("iagent-engine-c", 8083), ("iagent-engine-cost", 8097), ("iagent-engine-d", 8085),
    ("iagent-engine-docs", 8100), ("iagent-engine-e", 8086), ("iagent-engine-f", 8087),
    ("iagent-engine-fin", 8096), ("iagent-engine-lg", 8098), ("iagent-engine-o", 8084),
    ("iagent-engine-p", 8095), ("iagent-engine-safety", 8099), ("iagent-engine-w", 8088),
    ("iagent-fuseki", 3030), ("iagent-keycloak", 8080), ("iagent-mesh-registrar", 8090),
    ("iagent-minio", 9000), ("iagent-neo4j", 7687), ("iagent-postgresql", 5432),
    ("iagent-restate", 8080), ("iagent-weaviate", 8080), ("iagent-weaviate-grpc", 50051),
    ("kube-dns", 53), ("superset", 8088), ("topaz-svc", 9393),
}
EXPECTED = {BFF: _COMMON | {("iagent-electric", 3000)}, ENGINE_O: _COMMON}


def _render(*extra: str) -> list[dict]:
    cmd = ["helm", "template", "iagent", str(_CHART), "--namespace", _NAMESPACE, "-f", str(_SANDBOX), "-f", str(_OVERLAY), *extra]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, f"helm template failed: {proc.stderr[-2000:]}"
    return [d for d in yaml.safe_load_all(proc.stdout) if isinstance(d, dict)]


@pytest.fixture(scope="module")
def on() -> ne.Cluster:
    return ne.Cluster(_render("--set", "networkPolicy.enabled=true"), namespace=_NAMESPACE, external_hosts=EXTERNAL_HOSTS)


@pytest.fixture(scope="module")
def off() -> ne.Cluster:
    return ne.Cluster(_render("--set", "networkPolicy.enabled=false"), namespace=_NAMESPACE, external_hosts=EXTERNAL_HOSTS)


def _short(host: str) -> str:
    return host[: -len(_FQDN)] if host.endswith(_FQDN) else host


def _live_flows(cluster: ne.Cluster, src: str) -> list[ne.Flow]:
    return [f for f in ne.derive_flows(cluster, src) if f.key not in EXCLUDED and f.key not in COMPARED.get(src, {})]


def _cut(cluster: ne.Cluster, src: str) -> list[str]:
    out = []
    for f in _live_flows(cluster, src):
        v = cluster.evaluate(f)
        if not v.allowed:
            out.append(f"{f.key or 'dns'} -> {f.host}:{f.port}/{f.proto}: {v.reason}")
    return out


def _direct_callers() -> dict:
    return yaml.safe_load(_SANDBOX.read_text(encoding="utf-8"))["networkPolicy"]["directCallers"]


# ---------------------------------------------------------------------------------------------
# a, b. every derived flow survives
# ---------------------------------------------------------------------------------------------
def test_EVERY_CORTEX_BFF_FLOW_SURVIVES_THE_GATE(on):
    cut = _cut(on, BFF)
    assert not cut, "the gate cuts cortex-bff flows its configuration names:\n  " + "\n  ".join(cut)


def test_EVERY_ENGINE_O_FLOW_SURVIVES_THE_GATE(on):
    cut = _cut(on, ENGINE_O)
    assert not cut, "the gate cuts engine-o flows its configuration names:\n  " + "\n  ".join(cut)


# ---------------------------------------------------------------------------------------------
# c. the evaluator's own controls
# ---------------------------------------------------------------------------------------------
def test_CONTROL_A_TARGET_OUTSIDE_ENGINE_O_DIRECT_CALLERS_IS_DENIED_BY_EGRESS(on):
    listed = {e["store"] for e in _direct_callers()["engine-o"]}
    assert "dag-tools-broker" not in listed and "weaviate" in listed
    v = on.evaluate(ne.Flow(ENGINE_O, "iagent-dag-tools-broker", 8000))
    assert not v.allowed and "egress of iagent-engine-o" in v.reason, v
    assert on.evaluate(ne.Flow(ENGINE_O, "iagent-weaviate", 8080)).allowed  # the listed twin


def test_CONTROL_A_CALLER_OUTSIDE_POSTGRESQL_INGRESS_IS_DENIED_BY_INGRESS(on):
    # cortex-ui has no egress policy, so egress cannot be what denies it; it has no postgresql entry.
    # The precondition is asserted, not assumed: cortex-ui has carried no entries at all since its
    # keycloak entry was retired on 2026-12-15. Any entry would give it an egress policy, so this
    # control reds the moment one is added instead of passing quietly on an absent key.
    assert "cortex-ui" not in _direct_callers()
    assert not on._selecting(on.pod("iagent-cortex-ui"), "Egress")
    v = on.evaluate(ne.Flow("iagent-cortex-ui", "iagent-postgresql", 5432))
    assert not v.allowed and "ingress of iagent-postgresql" in v.reason, v
    assert on.evaluate(ne.Flow(BFF, "iagent-postgresql", 5432)).allowed  # the listed twin


def test_CONTROL_AN_UNLISTED_OFF_CLUSTER_ADDRESS_IS_DENIED(on):
    assert not on.evaluate(ne.Flow(ENGINE_O, "192.0.2.99", 11434)).allowed
    assert not on.evaluate(ne.Flow(ENGINE_O, "192.0.2.10", 8080)).allowed  # right host, wrong port
    assert on.evaluate(ne.Flow(ENGINE_O, "192.0.2.10", 11434)).allowed


def test_CONTROL_WITH_THE_GATE_OFF_EVERYTHING_IS_ALLOWED(off):
    assert not off.policies
    for src in (BFF, ENGINE_O):
        assert not _cut(off, src)
    assert off.evaluate(ne.Flow(ENGINE_O, "iagent-dag-tools-broker", 8000)).allowed


def test_CONTROL_THE_NAMED_TARGET_PORT_IS_RESOLVED_NOT_THE_SERVICE_PORT(on):
    # weaviate-grpc: Service port 50051 -> targetPort `grpc` (a name) -> containerPort 50051
    svc = on.service_for_host("iagent-weaviate-grpc")
    assert on.resolve_target_port(svc, 50051, on.backends(svc)) == 50051
    assert on.resolve_target_port(svc, 9999, on.backends(svc)) is None


# ---------------------------------------------------------------------------------------------
# d. the population is the recorded one
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("src", [BFF, ENGINE_O])
def test_THE_DERIVED_DESTINATION_SET_IS_THE_RECORDED_SET(on, src):
    got = {(_short(f.host), f.port) for f in ne.derive_flows(on, src) if f.key not in COMPARED.get(src, {})}
    assert got == EXPECTED[src], (
        f"derivation drifted for {src}: gained {sorted(got - EXPECTED[src])}, "
        f"lost {sorted(EXPECTED[src] - got)}"
    )
    assert len(_live_flows(on, src)) >= 30


# ---------------------------------------------------------------------------------------------
# e. the exclusion list cannot go stale silently
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("src", [BFF, ENGINE_O])
def test_EVERY_EXCLUDED_KEY_STILL_EXISTS_AND_MEANS_WHAT_ITS_REASON_SAYS(on, src):
    env = on.env_of(src)
    for key, (kind, reason) in EXCLUDED.items():
        assert key in env, f"excluded key {key} ({reason}) is gone from {src}'s env: delete the exclusion"
        host, _port = ne.parse_destination(env[key])
        if kind == "unrendered":
            assert on.service_for_host(host) is None, f"{key}: {host} IS a Service now; evaluate it"
        elif kind == "public":
            assert "." in host and not host.endswith(".local") and on.service_for_host(host) is None


@pytest.mark.parametrize("src", [BFF, ENGINE_O])
def test_EVERY_COMPARED_KEY_STILL_EXISTS_AND_HIDES_NO_IN_CLUSTER_FLOW(on, src):
    # An issuer list may name an in-cluster issuer (tokens minted inside carry it). Leaving the key
    # out hides nothing only if every in-cluster Service it names is ALSO reached by a key the seal
    # does check on the same workload (the JWKS URL), so that flow is proved by the a/b tests anyway.
    env = on.env_of(src)
    checked = {f.host.split(".")[0] for f in _live_flows(on, src) if on.service_for_host(f.host) is not None}
    for key, reason in COMPARED[src].items():
        assert key in env, f"compared key {key} ({reason}) is gone from {src}'s env: delete the entry"
        items = [i for i in env[key].split(",") if i.strip()]
        assert items, f"{key} is empty on {src}"
        for item in items:
            dest = ne.parse_destination(item)
            assert dest is not None, f"{key}: an item is not a URL; re-read what the key holds"
            svc = dest[0].split(".")[0] if on.service_for_host(dest[0]) is not None else None
            assert svc is None or svc in checked, (
                f"{key} on {src} names an in-cluster Service no checked key reaches: "
                "the exclusion would hide a real flow"
            )


def test_EVERY_EXTERNAL_HOST_IS_REALLY_NOT_A_SERVICE_AND_IS_REFERENCED(on):
    for host in EXTERNAL_HOSTS:
        assert on.service_for_host(host) is None, f"{host} became a Service: name it by podSelector instead"
        assert host in {_short(f.host) for f in ne.derive_flows(on, ENGINE_O)}, f"{host} no longer referenced"


# ---------------------------------------------------------------------------------------------
# f. every directCallers entry is a configured flow that needs it (renewal review, 2026-12-15)
# ---------------------------------------------------------------------------------------------
# The other arms ask whether every configured flow SURVIVES. This one asks the converse, per
# entry: does the caller's render carry `via`, does `via` name a Service backed by `store`, and
# does the gate-on render cut that flow when no entry exists? Nothing read `via` before; three
# entries had drifted (one key the pod never carries, two the wrong key). This is a
# CONFIGURATION fact: it does not show that the caller's code reads the key.


@pytest.fixture(scope="module")
def bare() -> ne.Cluster:
    """The gate-on render with no directCallers at all: what each entry is measured against."""
    return ne.Cluster(_render("--set", "networkPolicy.enabled=true", "--set-json", "networkPolicy.directCallers={}"),
                      namespace=_NAMESPACE, external_hosts=EXTERNAL_HOSTS)


def _component(pod: ne.Pod) -> str | None:
    return pod.labels.get("app.kubernetes.io/component")


def _entry_faults(on: ne.Cluster, bare: ne.Cluster, direct: dict) -> list[str]:
    """One line per entry that is not a configured, entry-dependent flow to its store."""
    faults = []
    for caller, entries in direct.items():
        pods = [p for p in on.pods if _component(p) == caller]
        for e in entries:
            where = f"{caller} -> {e['store']} via {e['via']}"
            if not pods:
                faults.append(f"{where}: no workload in the render has component {caller}")
                continue
            for pod in pods:
                env = on.env_of(pod.name)
                if e["via"] not in env:
                    faults.append(f"{where}: {pod.name}'s env does not carry the key")
                    continue
                try:
                    dest = ne.parse_destination(env[e["via"]])
                except ValueError:
                    dest = None
                port = env.get(e["via"][:-5] + "_PORT", "") if e["via"].endswith("_HOST") else ""
                if dest is None and port.isdigit():
                    dest = (env[e["via"]], int(port))
                if dest is None:
                    faults.append(f"{where}: the key's value is not a destination")
                    continue
                svc = on.service_for_host(dest[0])
                if svc is None:
                    faults.append(f"{where}: the key names no Service of this release")
                    continue
                backed = sorted(str(_component(b)) for b in on.backends(svc))
                if e["store"] not in backed:
                    faults.append(f"{where}: the key names a Service backed by {backed}, not {e['store']}")
                    continue
                flow = ne.Flow(pod.name, dest[0], dest[1], key=e["via"])
                if not on.evaluate(flow).allowed:
                    faults.append(f"{where}: the flow is cut even with the entry")
                elif bare.evaluate(flow).allowed:
                    faults.append(f"{where}: the flow is admitted without any entry; delete it")
    return faults


def test_EVERY_DIRECT_CALLER_ENTRY_IS_A_CONFIGURED_FLOW_THAT_NEEDS_IT(on, bare):
    direct = _direct_callers()
    assert sum(len(v) for v in direct.values()) >= 200, "the entry population shrank past recognition"
    faults = _entry_faults(on, bare, direct)
    assert not faults, "directCallers entries that are not configured flows needing them:\n" + "\n".join(faults)


def test_CONTROL_AN_ENTRY_WHOSE_KEY_THE_POD_NEVER_CARRIES_IS_FOUND(on, bare):
    """The retired cortex-ui entry: its Keycloak setting is browser config, not pod env."""
    faults = _entry_faults(on, bare, {"cortex-ui": [{"store": "keycloak", "via": "KEYCLOAK_REALM_URL"}]})
    assert len(faults) == 1 and "does not carry the key" in faults[0], faults


def test_CONTROL_AN_ENTRY_WHOSE_KEY_NAMES_ANOTHER_STORE_IS_FOUND(on, bare):
    """The key IS in the caller's render but reaches a different store's Service."""
    faults = _entry_faults(on, bare, {"dag-tools": [{"store": "neo4j", "via": "DAGSTER_POSTGRES_HOST"}]})
    assert len(faults) == 1 and "not neo4j" in faults[0], faults


def test_CONTROL_A_REAL_ENTRY_PASSES(on, bare):
    """The corrected dag-tools entry, alone: the check is not red for everything."""
    assert _entry_faults(on, bare, {"dag-tools": [{"store": "postgresql", "via": "DAGSTER_POSTGRES_HOST"}]}) == []


def test_CONTROL_AN_ENTRY_WHOSE_FLOW_IS_ADMITTED_WITHOUT_IT_IS_FOUND(on, bare):
    """cortex-bff reaches engine-d with no entry (the engine admits it), so an entry would be dead."""
    faults = _entry_faults(on, bare, {"cortex-bff": [{"store": "engine-d", "via": "DATAHUB_WRAPPER_URL"}]})
    assert len(faults) == 1 and "admitted without any entry" in faults[0], faults


def test_CONTROL_AN_ENTRY_THE_RENDER_DOES_NOT_CARRY_IS_FOUND(on, bare):
    """central-gateway is configured for neo4j and has no such entry, so the gate-on render cuts it:
    an entry written here but not in the values is a flow cut even with it."""
    faults = _entry_faults(on, bare, {"central-gateway": [{"store": "neo4j", "via": "NEO4J_URI"}]})
    assert len(faults) == 1 and "cut even with the entry" in faults[0], faults


def test_CONTROL_AN_ENTRY_UNDER_A_COMPONENT_THE_RENDER_LACKS_IS_FOUND(on, bare):
    """An entry keyed by a component no workload carries: a renamed or retired component would
    otherwise check nothing, because there is no pod to read the key from."""
    caller = "a-component-no-workload-carries"
    assert not [p.name for p in on.pods if _component(p) == caller], "the precondition does not hold"
    faults = _entry_faults(on, bare, {caller: [{"store": "postgresql", "via": "DATABASE_URL"}]})
    assert len(faults) == 1 and "no workload" in faults[0], faults
