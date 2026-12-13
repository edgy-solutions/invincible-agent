"""OIDC brokering from this realm to OpenDDIL's realm, and ONE identity claim for every species.

What the chart must do (docs/reference/identity-mint-contract.md, "OpenDDIL brokering (sandbox)"):

  (a) the base render is byte-identical to the base sha EXCEPT one explicit line,
      `USER_ENTITLEMENT_CLAIM: "email"`, in the shared `-config` ConfigMap;
  (b) in the sandbox the claim NAME is one string across the BFF env, the service clients'
      authz-id-svc mapper, the cortex-ui attribute mapper and the local users' attribute;
  (c) the realm-reconcile job renders the OpenDDIL IdP, its mappers and the first-login flow;
  (d) NO link-existing-account execution survives in that flow. Asserted twice: on the rendered
      text, and BEHAVIOURALLY, by running the rendered guard loop in a shell against a canned
      Keycloak executions list (a fake `curl` records every PUT);
  (e) the secret reaches the job only through secretKeyRef;
  (f) an enabled broker with an empty issuer / no secret ref / the email claim fails the render;
  (g) onBehalfOf accepts a principal of an ENABLED broker, and the delegate map carries the sub;
  (h) the policy files bind the brokered principal to its sub.

Run: uv run --frozen python -m pytest tests/test_oidc_broker_chart.py -v
"""
from __future__ import annotations

import copy
import difflib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest
import yaml

from tests._render_repr import Render

_REPO = Path(__file__).resolve().parents[1]
_CHART = "helm/invincible-agent"
_BASE_SHA = "209077d1"  # master the OIDC change was branched from

pytestmark = pytest.mark.skipif(shutil.which("helm") is None, reason="helm not installed")

_SANDBOX = ["-f", str(_REPO / _CHART / "values-sandbox.yaml")]
_SECRET = "iagent-broker-openddil"


def _set(path: str, value) -> list[str]:
    return ["--set-json", f"{path}={json.dumps(value)}"]


_BROKER_ON = [*_set("keycloak.brokers.openddil.enabled", True),
              *_set("keycloak.brokers.openddil.publicCA", True),
              *_set("keycloak.brokers.openddil.existingSecret", _SECRET)]
_LIAISON_SUB = "33333333-3333-4333-8333-333333333333"


def _helm(chart: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["helm", "template", "t", chart, *args],
        capture_output=True, text=True, encoding="utf-8", timeout=300,
    )


def _render(*args: str) -> str:
    r = _helm(str(_REPO / _CHART), *args)
    rc, stderr_tail, empty = r.returncode, r.stderr[-1500:], not r.stdout.strip()
    assert rc == 0, f"helm template failed:\n{stderr_tail}"
    assert not empty, "helm rendered nothing and reported success"
    return Render(r.stdout)


def _missing(hay: str, *needles: str) -> list:
    """The needles absent from hay. An assert on the returned list prints needles, never the render."""
    return [n for n in needles if n not in hay]


def _obo(render: str, delegate: str):
    """One delegate's subs from the rendered DELEGATE_ON_BEHALF_OF. Computed before an assert, so a failure prints subs, not the render."""
    return json.loads(_config(render)["DELEGATE_ON_BEHALF_OF"])[delegate]


def _render_fails(*args: str) -> str:
    r = _helm(str(_REPO / _CHART), *args)
    rc = r.returncode
    assert rc != 0, "expected the render to FAIL, but it succeeded"
    return r.stderr


def _docs(rendered: str) -> list[dict]:
    return [d for d in yaml.safe_load_all(rendered) if d]


def _config(rendered: str) -> dict:
    for d in _docs(rendered):
        if d["kind"] == "ConfigMap" and d["metadata"]["name"] == "t-config":
            return d["data"]
    raise AssertionError("no t-config ConfigMap")


def _realm(rendered: str) -> dict:
    for d in _docs(rendered):
        if d["kind"] == "ConfigMap" and d["metadata"]["name"].endswith("-keycloak-realm"):
            return json.loads(d["data"]["realm-export.json"])
    raise AssertionError("no realm ConfigMap")


def _job(rendered: str) -> dict:
    for d in _docs(rendered):
        if d["kind"] == "Job" and d["metadata"]["name"].endswith("-realm-reconcile"):
            return d
    raise AssertionError("no realm-reconcile Job")


def _bodies(rendered: str) -> dict:
    """The realm-reconcile bodies Secret's stringData: every credential-bearing request body, by file name."""
    for d in _docs(rendered):
        if d["kind"] == "Secret" and d["metadata"]["name"].endswith("-realm-reconcile-bodies"):
            return d["stringData"]
    raise AssertionError("no realm-reconcile bodies Secret")


def _script(rendered: str) -> str:
    """The reconcile script: the ConfigMap file the Job mounts at /scripts (it is no longer the container's args)."""
    for d in _docs(rendered):
        if d["kind"] == "ConfigMap" and d["metadata"]["name"].endswith("-realm-reconcile-script"):
            return Render(d["data"]["reconcile.sh"])
    raise AssertionError("no realm-reconcile script ConfigMap")


#: The committed sandbox flips the broker and its truststore ON (chart 0.4.50). The arms below that
#: read `sandbox` were written against the switches OFF and test the off path, so they render it
#: explicitly; `committed` is the values as they roll.
_BROKER_OFF = [*_set("keycloak.brokers.openddil.enabled", False), *_set("keycloak.truststore.enabled", False)]


@pytest.fixture(scope="module")
def sandbox() -> str:
    """The sandbox values with the broker and truststore switches OFF."""
    return _render(*_SANDBOX, *_BROKER_OFF)


@pytest.fixture(scope="module")
def committed() -> str:
    return _render(*_SANDBOX)


@pytest.fixture(scope="module")
def broker() -> str:
    """The sandbox with the OpenDDIL broker switched ON and its Secret named (the rendered broker)."""
    return _render(*_SANDBOX, *_BROKER_ON)


@pytest.fixture(scope="module")
def base() -> str:
    return _render()


@pytest.fixture(scope="module")
def base_sha_base() -> str:
    """The BARE render of the chart as it stood at the base sha (git archive, read-only)."""
    with tempfile.TemporaryDirectory(prefix="ia-oidc-base-") as td:
        tar = subprocess.run(["git", "archive", _BASE_SHA, "--", _CHART], capture_output=True,
                             cwd=str(_REPO), timeout=60)
        rc, n_err = tar.returncode, len(tar.stderr)
        assert rc == 0, f"git archive exited {rc}; stderr {n_err} bytes"
        ex = subprocess.run(["tar", "-x"], input=tar.stdout, capture_output=True, cwd=td, timeout=60)
        rc, n_err = ex.returncode, len(ex.stderr)
        assert rc == 0, f"tar -x exited {rc}; stderr {n_err} bytes"
        r = _helm(str(Path(td) / _CHART))
        rc, stderr_tail = r.returncode, r.stderr[-1500:]
        assert rc == 0, stderr_tail
        return Render(r.stdout)


# ------------------------------------------------------------------ (a) base unchanged

_OIDC_HEAD = "3bae602d"  # the OIDC change's last commit


def _oidc_templates() -> set[str]:
    """The templates the OIDC change itself touched, DERIVED from immutable shas.

    The seal's subject is the OIDC change. A whole-render scope reds on any unrelated chart
    feature (rev 186: #23's Dagster instance config). `_helpers.tpl` is not a document source;
    its changes are seen through the documents of the OIDC templates.
    """
    r = subprocess.run(["git", "diff", "--name-only", _BASE_SHA, _OIDC_HEAD, "--", f"{_CHART}/templates"],
                       capture_output=True, cwd=str(_REPO), timeout=60)
    rc, n_err = r.returncode, len(r.stderr)
    assert rc == 0, f"git diff exited {rc}; stderr {n_err} bytes"
    names = {Path(l.strip()).name for l in r.stdout.decode().splitlines() if l.strip()}
    return names - {"_helpers.tpl"}


def _in_scope(rendered: str, templates: set[str]) -> str:
    """The rendered documents whose `# Source:` header names one of `templates`."""
    keep = []
    for d in re.split(r"^---$", rendered, flags=re.M):
        m = re.search(r"^# Source: [^/\n]+/templates/(\S+)$", d, re.M)
        if m and m.group(1) in templates:
            keep.append(d)
    return "---".join(keep)


def _norm_old(old: str) -> str:
    ver = re.search(r"^version:\s*(\S+)", (_REPO / _CHART / "Chart.yaml").read_text(encoding="utf-8"), re.M).group(1)
    old = re.sub(r"0.4.35", ver, old)
    # 0.4.80 (every image by digest): the base sha rendered the reconcile Job's curl by tag; this chart
    # renders the same tag by the digest `global.imageDigests` pins. That is the one image change.
    import yaml
    rows = yaml.safe_load((_REPO / _CHART / "values.yaml").read_text(encoding="utf-8"))["global"]["imageDigests"]
    return re.sub(r"(image: docker\.io/curlimages/curl):8\.11\.0", lambda m: f"{m.group(1)}@{rows['docker.io/curlimages/curl']}", old)


def _line_diff(a: str, b: str) -> list[str]:
    return [l for l in difflib.unified_diff(a.splitlines(), b.splitlines(), lineterm="", n=0)
            if not l.startswith(("---", "+++", "@@"))]


def test_base_render_differs_from_the_base_sha_only_by_the_explicit_env(base, base_sha_base):
    # The chart version moves with every bump (labels, default image tags); it is not the
    # contract. Normalize the base sha's version to this chart's before diffing.
    old = _norm_old(base_sha_base)
    tpls = _oidc_templates()
    assert {"configmap.yaml", "realm-reconcile-job.yaml"} <= tpls, tpls
    old, new = _in_scope(old, tpls), _in_scope(base, tpls)

    def _split(rendered: str) -> tuple[str, str, str]:
        """(everything but the realm-reconcile objects, the Job plus the ConfigMap that now holds its
        script, the bodies Secret that now holds its credential-bearing request bodies)."""
        docs = [d for d in re.split(r"^---$", rendered, flags=re.M) if d.strip()]
        job = [d for d in docs if re.search(r"^kind: Job$", d, re.M) and "-realm-reconcile" in d]
        script = [d for d in docs if re.search(r"^kind: ConfigMap$", d, re.M) and "-realm-reconcile-script" in d]
        bodies = [d for d in docs if re.search(r"^kind: Secret$", d, re.M) and "-realm-reconcile-bodies" in d]
        n_job, n_script, n_bodies = len(job), len(script), len(bodies)
        assert n_job == 1, n_job
        assert n_script <= 1 and n_bodies <= 1, (n_script, n_bodies)
        moved = job + script + bodies
        return ("---".join(d for d in docs if not any(d is m for m in moved)),
                "---".join(job + script), "".join(bodies))

    _diff = _line_diff
    old_rest, old_job, _ = _split(old)
    new_rest, new_job, new_bodies = _split(new)
    # positive controls: a scoping bug must not empty the comparison
    for rest in (old_rest, new_rest):
        has_config = bool(re.search(r"^kind: ConfigMap$", rest, re.M)) and bool(re.search(r"^  name: \S+-config$", rest, re.M))
        assert has_config, "the -config ConfigMap is missing from the filtered render"
    has_claim = "USER_ENTITLEMENT_CLAIM" in new_rest
    assert has_claim
    # The realm import is compared as DATA, not text: a local human added to the import since the base sha
    # (erin, chris) is the one allowed growth, and only as whole users that are ALSO in localHumanUsers.
    # Every user the base sha imported must be byte-for-byte what it was; the rest of the realm is equal.
    def _blank_realm(rest: str) -> str:
        return re.sub(r"(  realm-export\.json: \|\n)(?:    .*\n|\n)+", r"\1", rest)

    old_realm, new_realm = _realm(old_rest), _realm(new_rest)
    n_old_users = len(old_realm["users"])
    assert n_old_users, "positive control: the base sha imported users"
    by_name = {u["username"]: u for u in new_realm["users"]}
    drifted = sorted(u["username"] for u in old_realm["users"] if by_name[u["username"]] != u)
    assert not drifted, drifted
    added = [u["username"] for u in new_realm["users"] if u["username"] not in {x["username"] for x in old_realm["users"]}]
    assert set(added) <= {u["username"] for u in _values_local_humans()}, added
    # 2026-10-24 (the architect): cortex-ui's wildcard redirect is gone. With no cortexUi ingress to
    # derive from, the default render now emits NO redirect and no origin (fail closed), and adds no
    # attributes. That is the one allowed change to a client; both sides of it are asserted.
    def _cui(realm: dict) -> dict:
        (c,) = [c for c in realm["clients"] if c["clientId"] == "cortex-ui"]
        return c
    old_cui, new_cui = _cui(old_realm), _cui(new_realm)
    old_pair, new_pair = (old_cui["redirectUris"], old_cui["webOrigins"]), (new_cui["redirectUris"], new_cui["webOrigins"])
    assert old_pair == (["*"], ["*"]), old_pair
    assert new_pair == ([], []), new_pair
    no_attrs = "attributes" not in new_cui and "attributes" not in old_cui
    assert no_attrs
    old_realm = copy.deepcopy(old_realm)
    _cui(old_realm).update(redirectUris=[], webOrigins=[])
    differing = sorted(k for k in set(old_realm) | set(new_realm) if k != "users" and old_realm.get(k) != new_realm.get(k))
    assert not differing, differing
    # #427 (GET /menu_blocks): the shared -config ConfigMap names the sample menu-block overlay by default,
    # because an unset MENU_BLOCK_OVERLAY_DIRS serves `composed: false`. It is a line in a template the OIDC change
    # touched, not an OIDC line, and is the one other allowed addition.
    # #495 (no library calls home): the same ConfigMap turns off mem0's analytics, LiteLLM's
    # remote cost-map fetch, DataHub's usage upload and Hugging Face's telemetry for every engine. Also not OIDC lines; the comment is a template comment.
    # #542 (the prompt-capture setting): the same ConfigMap says model text stays out of traces unless
    # a deployment turns it on. Not an OIDC line.
    # The two routing limits (the architect, 2026-11-28): the same ConfigMap writes cortex-bff's wait
    # for /route_intent and engine O's shorter limit on the routing model call. Not OIDC lines;
    # tests/perf/test_the_routing_limits_are_ordered_chart.py seals them.
    # #685: the two Postgres connection keys moved to `templates/secrets.yaml`, so the -config diff also loses them. Only
    # their key names are compared; a failure here names keys, never a line's value.
    config_diff = _diff(_blank_realm(old_rest), _blank_realm(new_rest))
    removed_keys = sorted(l[1:].strip().split(":", 1)[0] for l in config_diff if l.startswith("-"))
    assert removed_keys == ["DATABASE_URL", "LANGGRAPH_POSTGRES_URI"], removed_keys
    added_lines = [l for l in config_diff if not l.startswith("-")]
    expected_added = [
        '+  MEM0_TELEMETRY: "False"',
        '+  LITELLM_LOCAL_MODEL_COST_MAP: "True"',
        '+  DATAHUB_TELEMETRY_ENABLED: "false"',
        '+  HF_HUB_DISABLE_TELEMETRY: "1"',
        '+  MENU_BLOCK_OVERLAY_DIRS: "/app/policy/overlays/sample/menu_blocks"',
        '+  IAGENT_TRACE_MODEL_TEXT: "off"',
        '+  ROUTE_INTENT_TIMEOUT_S: "180"',
        '+  ROUTE_INTENT_MODEL_TIMEOUT_S: "150"',
        '+  USER_ENTITLEMENT_CLAIM: "email"']

    def _key(l: str) -> str:
        return l[1:].strip().split(":", 1)[0]
    unexpected = sorted({_key(l) for l in added_lines if l not in set(expected_added)})
    absent = sorted({_key(l) for l in expected_added if l not in set(added_lines)})
    assert not unexpected and not absent, (unexpected, absent)
    in_order = added_lines == expected_added
    assert in_order, "the added -config lines are the expected ones but not in the expected order"
    # 0.4.38: the reconcile Job's present-branch for an existing authz-id-svc mapper was rewritten
    # (chart-owned stale mapper migrated, not merely counted). The ONLY lines the base render may
    # lose from the Job are the old create-only check and its comment; nothing else is removed.
    removed = {l[1:].strip() for l in _diff(old_job, new_job) if l.startswith("-")}
    # 0.4.86: the script moved into a ConfigMap and every credential-bearing request body into the bodies
    # Secret. A removed line is therefore only (a) one of the Job's own lines that changed on purpose, or
    # (b) a line that now lives, verbatim, in a body of that Secret. Anything else is a real removal.
    (bodies_doc,) = [d for d in yaml.safe_load_all(new_bodies) if d]
    moved_to_bodies = {ln.strip() for body in bodies_doc["stringData"].values() for ln in body.splitlines()}
    n_moved = len(moved_to_bodies)
    assert n_moved, "positive control: the bodies Secret holds the moved request bodies"
    removed = {
        r for r in removed
        if r not in moved_to_bodies
        and not any(r == f"-d '{b}' \\" for b in moved_to_bodies)  # the user-create line, whole body on it
    }
    removed -= {
        'command: ["sh", "-c"]', "args:", "- |",             # the script is no longer the container's argument
        '"$API/clients" -d \'{', "}'",                        # a secretRef client's inline create body
        '"helm.sh/hook": post-install,post-upgrade',          # the phase is now per-release (pre-upgrade on upgrade)
        "# After keycloak is up (restate-init is weight 0); before the syncs that assume identities.",
        "name: t-secrets",                                    # a broker's secretKeyRef moved to the bodies Secret
    }
    # One env entry of the Job changed form: a literal value on the base sha (positive control), a
    # reference now. Compared by NAME. The one removed line allowed for it is that entry's `value:` line,
    # dropped here without being printed. Every env name of the Job is unchanged.
    m = re.search(r"- name: KC_ADMIN_PASSWORD\n\s+(value: .+)\n", old_job)
    assert m, "positive control: the base sha's KC_ADMIN_PASSWORD entry carried a literal value"
    removed.discard(m.group(1).strip())

    def _job_env(rendered: str) -> dict:
        return {e["name"]: e for e in _job(rendered)["spec"]["template"]["spec"]["containers"][0]["env"]}

    old_env, new_env = _job_env(old), _job_env(new)
    old_names, new_names = list(old_env), list(new_env)
    assert new_names == old_names, sorted(set(new_names) ^ set(old_names))
    old_keys, new_keys = sorted(old_env["KC_ADMIN_PASSWORD"]), sorted(new_env["KC_ADMIN_PASSWORD"])
    assert "value" in old_keys and "value" not in new_keys, (old_keys, new_keys)
    ref = new_env["KC_ADMIN_PASSWORD"]["valueFrom"]["secretKeyRef"]
    assert ref["key"] == "admin-password" and ref["name"].endswith("-realm-reconcile-bodies"), sorted(ref)
    held = sorted(bodies_doc["stringData"])
    assert "admin-password" in held, held
    ref_names = [n for n, e in new_env.items() if "secretKeyRef" in e.get("valueFrom", {})]
    assert ref_names == ["KC_ADMIN_PASSWORD"], ref_names
    allowed = {
        "# Keycloak `sub` UUID. Does not overwrite an existing mapper: an operator who",
        "# deliberately changed one should not have it silently reverted by an upgrade.",
        'HAS=$(curl -sf -H "$AUTH" "$API/clients/$UUID/protocol-mappers/models" \\',
        "| grep -c 'authz-id-svc' || true)",
        'if [ "$HAS" = "0" ]; then',
        'echo "   present, mapper ok"',
    }
    extra = removed - allowed
    extra_keys = sorted(l.split(":", 1)[0].strip() for l in extra)
    assert not extra_keys, extra_keys


def test_the_scope_excludes_a_feature_the_oidc_change_never_touched(base, base_sha_base):
    """The fixture distinguishes the rejected rule (whole-render scope).

    The unfiltered bare renders must differ in a document from a template OUTSIDE the OIDC set
    (rev 186: the Dagster documents of #23); the filtered renders must not contain that
    difference. On a branch where no other feature has changed the chart yet there is nothing
    to distinguish, and the test skips.
    """
    old = _norm_old(base_sha_base)
    tpls = _oidc_templates()
    all_tpls = {m.group(1) for m in re.finditer(r"^# Source: [^/\n]+/templates/(\S+)$", old + "\n" + base, re.M)}
    outside = all_tpls - tpls
    out_old, out_new = _in_scope(old, outside), _in_scope(base, outside)
    if out_old == out_new:
        pytest.skip("no template outside the OIDC set differs between the base sha and now")
    n_outside = len(_line_diff(out_old, out_new))
    assert n_outside, "outside-set documents differ but the line diff is empty"
    scoped = _in_scope(old, tpls) != old and _in_scope(base, tpls) != base
    assert scoped
    # the filtered renders carry none of the outside difference
    f_old, f_new = _in_scope(old, tpls), _in_scope(base, tpls)
    outside_lines = {l for l in _line_diff(out_old, out_new) if l[1:].strip()}
    # 0.4.86 gave the realm-reconcile Job a ConfigMap and a Secret volume, plus two hook objects. Those
    # lines are the OIDC templates' own, and generic ones ("volumes:", "configMap:") also appear in the
    # outside difference, so they are DERIVED from the realm-reconcile documents and named, not ignored:
    # whatever else is shared with the outside difference is still a leak.
    rr = {"realm-reconcile-job.yaml"}
    # (the new ConfigMap and Secret repeat the generic metadata lines of the Job, so the Job's old lines do not subtract)
    rr_added = {f"+{l}" for l in _in_scope(base, rr).splitlines()}
    has_mounts = any("volumeMounts:" in l for l in rr_added)
    assert has_mounts, "positive control: the realm-reconcile mount lines are derived"
    leaked = (outside_lines & set(_line_diff(f_old, f_new))) - rr_added
    leaked_keys = sorted({l[1:].split(":", 1)[0].strip() for l in leaked})[:5]
    assert not leaked_keys, leaked_keys


# ------------------------------------------------------------------ (b) one claim name

def test_the_claim_name_is_one_string_for_every_species(sandbox):
    claim = _config(sandbox)["USER_ENTITLEMENT_CLAIM"]
    assert claim == "authz_id"
    realm = _realm(sandbox)

    svc = [c for c in realm["clients"] if c["clientId"].startswith("iagent-")]
    assert svc, "no service clients rendered: the loop below would pass vacuously"
    for c in svc:
        m = {x["name"]: x for x in c["protocolMappers"]}
        assert m["authz-id-svc"]["config"]["claim.name"] == claim, c["clientId"]

    ui = next(c for c in realm["clients"] if c["clientId"] == "cortex-ui")
    um = {x["name"]: x for x in ui["protocolMappers"]}["authz-id-user"]
    assert um["protocolMapper"] == "oidc-usermodel-attribute-mapper"
    assert um["config"]["claim.name"] == claim and um["config"]["user.attribute"] == claim
    assert um["config"]["access.token.claim"] == "true" and um["config"]["id.token.claim"] == "true"

    n_users = len(realm["users"])
    assert n_users, "no import users"
    wrong = sorted(u["username"] for u in realm["users"] if u["attributes"] != {claim: [u["email"]]})
    assert not wrong, wrong


def test_the_brokered_users_attribute_is_the_same_claim(broker):
    script = _script(broker)
    missing = _missing(script, '"user.attribute": "authz_id"', '"claim": "sub"')
    assert not missing, missing


def test_the_bff_and_every_engine_load_the_config_that_carries_the_claim(sandbox):
    carriers = 0
    for d in _docs(sandbox):
        if d["kind"] != "Deployment":
            continue
        for c in d["spec"]["template"]["spec"]["containers"]:
            refs = [e.get("configMapRef", {}).get("name") for e in c.get("envFrom", [])]
            if "t-config" in refs:
                carriers += 1
                assert not any(e.get("name") == "USER_ENTITLEMENT_CLAIM" for e in c.get("env", [])), (
                    f"{d['metadata']['name']} overrides the shared claim env")
    bff = next(d for d in _docs(sandbox) if d["kind"] == "Deployment" and d["metadata"]["name"] == "t-cortex-bff")
    assert any(e.get("configMapRef", {}).get("name") == "t-config"
               for e in bff["spec"]["template"]["spec"]["containers"][0]["envFrom"])
    assert carriers >= 2


def test_local_human_users_list_is_the_import_population(sandbox):
    values = yaml.safe_load((_REPO / _CHART / "values.yaml").read_text(encoding="utf-8"))
    listed = {(u["username"], u["email"]) for u in values["keycloak"]["localHumanUsers"]}
    imported = {(u["username"], u["email"]) for u in _realm(sandbox)["users"]}
    assert listed == imported


def test_reconcile_gives_local_users_and_the_ui_client_the_attribute(sandbox):
    script = _script(sandbox)
    for who in ("alice", "bob", "carol", "agent-user"):
        has_attr = bool(re.search(rf'ensure_attr "{re.escape(who)}" ', script))
        assert has_attr, who
    missing = _missing(script, 'UN="platform-registrar"', "ensure_attr $UN ", "authz-id-user",
                       '"unmanagedAttributePolicy":"ADMIN_EDIT"')
    assert not missing, missing


def test_a_stale_service_mapper_claim_is_a_readback_failure(sandbox):
    s = _script(sandbox)
    # The chart's own pre-flip mapper is migrated; one the chart does not own still FAILS the readback.
    missing = _missing(s, "stale mapper from before the flip", "operator-owned mapper, not migrated")
    assert not missing, missing


# ------------------------------------------------------------------ (c) the IdP in the job

def test_reconcile_renders_the_idp_the_mappers_and_the_first_login_flow(broker):
    s = _script(broker)
    frags = (
        # BODY-specific: the readback loop repeats the short fragments, so they would pass vacuously.
        '"providerId":"oidc","enabled":true,"trustEmail":false,"storeToken":false',
        '"pkceEnabled":"true","pkceMethod":"S256","syncMode":"FORCE"',
        '"firstBrokerLoginFlowAlias":"\'"$BFLOW"\'"', 'BFLOW="openddil-first-login"',
        "/identity-provider/import-config", ".well-known/openid-configuration",
        '"identityProviderMapper": "oidc-user-attribute-idp-mapper"',
        '"identityProviderMapper": "oidc-username-idp-mapper"',
        '"template": "openddil.${CLAIM.preferred_username}"',
        "first%20broker%20login/copy",
        "https://openddil.cortex.edgy-solutions.com/idp/realms/openddil/.well-known",
    )
    missing = _missing(s, *frags)
    assert not missing, missing


def test_the_client_secret_reaches_the_job_only_through_secretkeyref(broker):
    job = _job(broker)
    env = {e["name"]: e for e in job["spec"]["template"]["spec"]["containers"][0]["env"]}
    e = env["BROKER_OPENDDIL_CLIENT_SECRET"]
    has_value = "value" in e
    assert not has_value
    assert e["valueFrom"]["secretKeyRef"] == {"name": "iagent-broker-openddil", "key": "client-secret"}
    leaked = "iagent-broker-openddil" in json.dumps(_config(broker))
    assert not leaked


# ------------------------------------------------------------------ (d) no auto-link survives

_LINK_PROVIDERS = ("idp-review-profile", "idp-auto-link", "idp-confirm-link",
                   "idp-email-verification", "idp-username-password-form")


def test_rendered_guard_names_every_link_path_and_only_ever_writes_disabled(broker):
    s = _script(broker)
    guard = s[s.index("is_guarded() {"):s.index('echo "-- first-login flow')]
    missing = _missing(guard, *[f'"providerId":"{p}"' for p in _LINK_PROVIDERS], '"displayName":"Handle Existing Account"')
    assert not missing, missing
    writes = re.findall(r"""sed 's/"requirement":"\[A-Z\]\*"/"requirement":"([A-Z]+)"/'""", s)
    assert writes and set(writes) == {"DISABLED"}, writes


# A canned executions list shaped like Keycloak's 'first broker login' (compact JSON, no trailing
# newline), plus an auto-link execution in ALTERNATIVE: the one a careless copy leaves enabled.
_EXECUTIONS = [
    {"requirement": "REQUIRED", "displayName": "Review Profile", "providerId": "idp-review-profile", "id": "e1"},
    {"requirement": "REQUIRED", "displayName": "User creation or linking", "authenticationFlow": True, "id": "e2"},
    {"requirement": "ALTERNATIVE", "displayName": "Create User If Unique", "providerId": "idp-create-user-if-unique", "id": "e3"},
    {"requirement": "ALTERNATIVE", "displayName": "Handle Existing Account", "authenticationFlow": True, "id": "e4"},
    {"requirement": "ALTERNATIVE", "displayName": "Automatically set existing user", "providerId": "idp-auto-link", "id": "e5"},
    {"requirement": "REQUIRED", "displayName": "Confirm link existing account", "providerId": "idp-confirm-link", "id": "e6"},
    {"requirement": "ALTERNATIVE", "displayName": "Verify existing account by Email", "providerId": "idp-email-verification", "id": "e7"},
    {"requirement": "REQUIRED", "displayName": "Username Password Form for identity provider reauthentication",
     "providerId": "idp-username-password-form", "id": "e8"},
]


def _find_bash() -> str | None:
    for c in ("C:/Program Files/Git/bin/bash.exe", "/usr/bin/bash", "/bin/bash"):
        if Path(c).exists():
            return c
    return None


_BASH = _find_bash()


@pytest.mark.skipif(_BASH is None, reason="a POSIX bash is not available")
def test_running_the_rendered_guard_disables_every_link_path_and_nothing_else(broker):
    s = _script(broker)
    body = s[s.index("is_guarded() {"):s.index('rm -f "$EXF"') + len('rm -f "$EXF"')]
    # The flow-exists probe and the copy are not under test: start from "present".
    body = body.replace('grep -q "\\"alias\\":\\"$BFLOW\\""', "true")
    executions = json.dumps(_EXECUTIONS, separators=(",", ":"))
    harness = f"""set -eu
AUTH="Authorization: Bearer x"; API="http://kc/admin/realms/r"; BFLOW="openddil-first-login"
EXECS='{executions}'
curl() {{
  case "$*" in
    *"-X PUT"*) while [ $# -gt 0 ]; do [ "$1" = "-d" ] && printf 'PUT %s\n' "$2" >&2; shift; done ;;
    *"/executions"*) printf '%s' "$EXECS" ;;
    *"/authentication/flows"*) printf '[{{"alias":"openddil-first-login"}}]' ;;
  esac
}}
{body}
"""
    r = subprocess.run([_BASH, "-c", harness], capture_output=True, text=True, timeout=60)
    rc, n_err = r.returncode, len(r.stderr)
    assert rc == 0, f"the rendered guard exited {rc}; stderr {n_err} chars"
    found = "disabled:" in r.stdout
    assert found, f"the rendered guard printed no 'disabled:' line; stdout {len(r.stdout)} chars, stderr {n_err} chars"
    sent = [json.loads(l[4:]) for l in r.stderr.splitlines() if l.startswith("PUT ")]
    disabled = {x["id"] for x in sent}
    assert all(x["requirement"] == "DISABLED" for x in sent)
    assert disabled == {"e1", "e4", "e5", "e6", "e7", "e8"}, disabled


# ------------------------------------------------------------------ (f) render failures

def test_enabled_broker_with_empty_issuer_fails_the_render():
    err = _render_fails(*_SANDBOX, *_BROKER_ON, *_set("keycloak.brokers.openddil.issuer", ""))
    assert "issuer is empty" in err and "openddil" in err


def test_enabled_broker_on_the_email_claim_fails_the_render():
    err = _render_fails(*_SANDBOX, *_BROKER_ON, *_set("keycloak.authzClaim", "email"))
    assert "authzClaim" in err and "sub" in err


def _no_broker(out: str) -> None:
    job = json.dumps(_job(out))
    idp = "identity-provider" in _script(out)
    broker_env = "BROKER_OPENDDIL" in job
    assert not idp and not broker_env
    # The one reference a broker-less Job carries is KC_ADMIN_PASSWORD's; any other would be a broker's.
    # Compared by env NAME.
    env = _job(out)["spec"]["template"]["spec"]["containers"][0]["env"]
    refs = sorted(e["name"] for e in env if "secretKeyRef" in e.get("valueFrom", {}))
    leaked = "openddil-first-login" in out
    assert not leaked
    assert refs == ["KC_ADMIN_PASSWORD"], refs


def test_sandbox_renders_no_broker(sandbox, broker):
    _no_broker(sandbox)
    noted = "no existingSecret or clientSecret" in _script(sandbox)
    assert not noted  # disabled says nothing; enabled-without-secret says NOTE
    idp = "identity-provider" in _script(broker)
    assert idp  # the positive control: the same render, broker on


def test_enabled_broker_with_its_secret_renders_idp_mappers_flow_and_the_secretkeyref(broker):
    s = _script(broker)
    missing = _missing(s, "identity-provider", 'BFLOW="openddil-first-login"',
                       '"identityProviderMapper": "oidc-user-attribute-idp-mapper"')
    assert not missing, missing
    env = {e["name"]: e for e in _job(broker)["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert env["BROKER_OPENDDIL_CLIENT_SECRET"]["valueFrom"]["secretKeyRef"] == {
        "name": _SECRET, "key": "client-secret"}
    other = _render(*_SANDBOX, *_BROKER_ON, *_set("keycloak.brokers.openddil.secretKey", "k2"))
    env = {e["name"]: e for e in _job(other)["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert env["BROKER_OPENDDIL_CLIENT_SECRET"]["valueFrom"]["secretKeyRef"]["key"] == "k2"


def test_enabled_broker_without_its_secret_renders_nothing_and_does_not_fail(sandbox):
    out = _render(*_SANDBOX, *_set("keycloak.brokers.openddil.enabled", True),
                  *_set("keycloak.brokers.openddil.publicCA", True),
                  *_set("keycloak.brokers.openddil.existingSecret", ""))
    _no_broker(out)
    skipped = "openddil enabled but no existingSecret or clientSecret: skipped" in _script(out)
    assert skipped
    noted = "enabled but no existingSecret or clientSecret" in _script(sandbox)
    assert not noted  # sandbox (disabled) says nothing


# ------------------------------------------------------------------ (g) onBehalfOf

def test_onbehalfof_names_a_declared_principal_whether_or_not_the_broker_renders(sandbox, broker):
    want = sorted(["11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222", _LIAISON_SUB,
                   "55555555-5555-4555-8555-555555555555"])
    got_broker = _obo(broker, "svc:openddil")
    assert got_broker == want
    got_sandbox = _obo(sandbox, "svc:openddil")
    assert got_sandbox == want  # broker off: still renders
    # A name nobody declares is still refused.
    err = _render_fails(*_SANDBOX, *_set("keycloak.brokers.openddil.principals", []))
    assert "operator.atlantia" in err and "declared keycloak.brokers" in err


def test_the_mirrored_users_are_gone_from_the_non_interactive_list(sandbox):
    values = yaml.safe_load((_REPO / _CHART / "values-sandbox.yaml").read_text(encoding="utf-8"))
    assert [u["username"] for u in values["keycloak"]["nonInteractiveUsers"]] == ["platform-registrar"]


def test_the_openddil_delegate_may_act_for_every_declared_openddil_principal(sandbox):
    """Ruled 2026-10-21 (regioneast joins): the delegate may drop for every OpenDDIL principal.

    Derived from the principals list, so a principal added there and left off onBehalfOf reds here."""
    vs = yaml.safe_load((_REPO / _CHART / "values-sandbox.yaml").read_text(encoding="utf-8"))
    declared = {p["sub"] for p in vs["keycloak"]["brokers"]["openddil"]["principals"]}
    assert "55555555-5555-4555-8555-555555555555" in declared
    got = set(_obo(sandbox, "svc:openddil"))
    assert got == declared


# ------------------------------------------------------------------ (h) grants bind to the sub

def test_policy_binds_the_brokered_liaison_to_its_sub():
    users = yaml.safe_load((_REPO / "policy/users.yaml").read_text(encoding="utf-8"))
    ids = [u["id"] for u in (users["users"] if isinstance(users, dict) else users)]
    assert _LIAISON_SUB in ids and "liaison@example.com" not in ids
    grants = yaml.safe_load((_REPO / "policy/task_grants.yaml").read_text(encoding="utf-8"))
    flat = json.dumps(grants)
    assert "liaison@example.com" not in flat
    def _find(node):
        if isinstance(node, dict):
            if "document_promotion:MAINTENANCE" in node:
                return node["document_promotion:MAINTENANCE"]
            for v in node.values():
                r = _find(v)
                if r is not None:
                    return r
        return None

    block = _find(grants)
    assert block is not None and block["grant_to"] == [_LIAISON_SUB]
    # the join: the sub the policy keys on is the one the chart's principal list declares
    vs = yaml.safe_load((_REPO / _CHART / "values-sandbox.yaml").read_text(encoding="utf-8"))
    p = {x["username"]: x["sub"] for x in vs["keycloak"]["brokers"]["openddil"]["principals"]}
    assert p["liaison.coalition"] == _LIAISON_SUB


def test_regioneast_is_mapped_the_way_borduria_was_and_liaison_holds_the_approval_audience():
    # 2026-10-20 directive item 1. regioneast's sub is OpenDDIL's realm template id (unconfirmed live).
    by_id = {u["id"]: u for u in _users_yaml()}
    borduria = by_id["22222222-2222-4222-8222-222222222222"]
    regioneast = by_id["55555555-5555-4555-8555-555555555555"]
    assert borduria["groups"] == ["openddil-maintainers"]
    # 2026-12-11 architect directive: regioneast also joins the edge-02 choice group.
    assert regioneast["groups"] == ["openddil-maintainers", "maint-approvers-edge-02"]
    assert regioneast["default"] == borduria["default"] == {"persona": "MECHANIC", "domains": ["MAINTENANCE"]}
    liaison = by_id[_LIAISON_SUB]
    # 2026-12-13: liaison is the supervisor: the openddil-supervisors cell, both supervisor groups,
    # and neither approver group (the approvals are the chooser's).
    assert set(liaison["groups"]) == {"openddil-supervisors", "maint-supervisors-edge-01",
                                      "maint-supervisors-edge-02"}
    assert liaison["default"] == {"persona": "MAINTENANCE_SUPERVISOR", "domains": ["MAINTENANCE"]}


def test_the_broker_is_disabled_in_the_base_and_on_by_reference_in_the_sandbox():
    base_v = yaml.safe_load((_REPO / _CHART / "values.yaml").read_text(encoding="utf-8"))
    sb_v = yaml.safe_load((_REPO / _CHART / "values-sandbox.yaml").read_text(encoding="utf-8"))
    assert base_v["keycloak"]["brokers"]["openddil"]["enabled"] is False
    assert base_v["keycloak"]["brokers"]["openddil"]["existingSecret"] == ""
    assert sb_v["keycloak"]["brokers"]["openddil"]["enabled"] is True
    assert sb_v["keycloak"]["brokers"]["openddil"]["existingSecret"] == "openddil-broker-client"
    assert not sb_v["keycloak"]["brokers"]["openddil"].get("clientSecret")


def test_the_committed_sandbox_renders_the_broker_from_the_out_of_band_secret(committed):
    s = _script(committed)
    missing = _missing(s, "identity-provider", 'BFLOW="openddil-first-login"')
    assert not missing, missing
    env = {e["name"]: e for e in _job(committed)["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert env["BROKER_OPENDDIL_CLIENT_SECRET"]["valueFrom"]["secretKeyRef"] == {
        "name": "openddil-broker-client", "key": "client-secret"}
    leaked = "broker-openddil-client-secret" in committed
    assert not leaked


# ------------------------------------------------------------------ (i) authz_id defaults to email

def _local_users(rendered: str) -> dict[str, dict]:
    """Every LOCAL user the render creates, read from the render: the realm import users, and
    every user the reconcile job gives the attribute (ensure_attr) or creates (UN=)."""
    out: dict[str, dict] = {}
    for u in _realm(rendered)["users"]:
        out[u["username"]] = {"email": u["email"], "import": u.get("attributes", {}).get("authz_id", [None])[0]}
    s = _script(rendered)
    for m in re.finditer(r'^\s*UN="([^"]+)"', s, re.M):
        out.setdefault(m.group(1), {})
    for m in re.finditer(r'ensure_attr (?:"([^"]+)"|\$UN) "([^"]*)"', s):
        who = m.group(1) or re.findall(r'UN="([^"]+)"', s[:m.start()])[-1]
        out.setdefault(who, {})["job"] = m.group(2)
    for m in re.finditer(r"-d '(\{[^']*\"username\"[^']*\})'", s):          # the create body of a non-interactive user
        body = json.loads(m.group(1))
        out.setdefault(body["username"], {})["email"] = body["email"]
    return out


def test_every_local_user_gets_authz_id_equal_to_its_email_by_default(sandbox):
    users = _local_users(sandbox)
    n_users = len(users)
    assert n_users >= 5, n_users           # positive control: 4 imported + platform-registrar
    assert {"alice", "bob", "carol", "agent-user", "platform-registrar"} <= set(users)
    for name, u in users.items():
        email = u.get("email")
        assert email, (name, sorted(u))
        got = [v for k, v in u.items() if k in ("import", "job")]
        agree = bool(got) and all(v == u["email"] for v in got)
        assert agree, (name, sorted(u))
    alice_keys, registrar_keys = set(users["alice"]), set(users["platform-registrar"])
    assert alice_keys >= {"import", "job"} and "job" in registrar_keys


def test_an_explicit_authz_id_wins_over_the_email_default():
    out = _render(*_SANDBOX,
                  *_set("keycloak.localHumanUsers", [
                      {"username": "agent-user", "email": "agent@example.com"},
                      {"username": "alice", "email": "alice@example.com", "authzId": "E-1001"},
                      {"username": "bob", "email": "bob@example.com"},
                      {"username": "carol", "email": "carol@example.com"}]),
                  *_set("keycloak.nonInteractiveUsers", [
                      {"username": "platform-registrar", "email": "platform-registrar@example.com", "authzId": "E-9"}]))
    users = {u["username"]: u for u in _realm(out)["users"]}
    assert users["alice"]["attributes"]["authz_id"] == ["E-1001"]
    assert users["bob"]["attributes"]["authz_id"] == ["bob@example.com"]
    s = _script(out)
    missing = _missing(s, 'ensure_attr "alice" "E-1001"', 'ensure_attr $UN "E-9"', 'ensure_attr "bob" "bob@example.com"')
    assert not missing, missing
    got = _obo(out, "svc:case-runner")
    assert got == ["E-9"]


# ------------------------------------------------------------------ (c2) the stale-mapper migration, run

_ENGINE_D = "svc:engine-d"


def _mapper_json(order: str, *, name: str = "email", value: str = _ENGINE_D) -> str:
    """One authz-id-svc mapper as Keycloak returns it: compact, key order NOT fixed."""
    cfg = ('"config":{"claim.name":"%s","claim.value":"%s","jsonType.label":"String",'
           '"access.token.claim":"true"}' % (name, value))
    head = '"id":"m-1234","name":"authz-id-svc"'
    rest = '"protocol":"openid-connect","protocolMapper":"oidc-hardcoded-claim-mapper","consentRequired":false'
    if order == "id-first":
        return "{%s,%s,%s}" % (head, rest, cfg)
    return "{%s,%s,%s}" % (cfg, rest, '"name":"authz-id-svc","id":"m-1234"')  # config first, id last


_OTHER_MAPPER = ('{"id":"m-other","name":"initiator-kind-svc","protocol":"openid-connect",'
                 '"config":{"claim.name":"initiator_kind","claim.value":"delegate"}}')


def _bff_audience() -> str:
    values = yaml.safe_load((_REPO / _CHART / "values-sandbox.yaml").read_text(encoding="utf-8"))
    return values["cortexBff"]["auth"]["realmAudience"]


def _audience_mapper() -> str:
    """The BFF audience mapper as Keycloak returns it, under an operator's name: the repair keys on
    what a mapper emits, so the arms above (about authz-id-svc) run against a realm that has it."""
    return ('{"id":"m-aud","name":"operator-named","protocol":"openid-connect",'
            '"protocolMapper":"oidc-audience-mapper",'
            '"config":{"access.token.claim":"true","included.custom.audience":"%s"}}' % _bff_audience())


def _run_engine_d(sandbox: str, mappers: str) -> subprocess.CompletedProcess:
    s = _script(sandbox)
    start = s.index('CID="iagent-engine-d"')
    body = s[start:s.index('CID="iagent-engine-e"', start)]
    harness = """set -eu
AUTH="Authorization: Bearer x"; API="http://kc/admin/realms/r"
curl() {
  case "$*" in
    *"-X PUT"*|*"-X POST"*)
      _m=""; _u=""; _b=""
      while [ $# -gt 0 ]; do
        case "$1" in -X) _m="$2" ;; -d) _b="$2" ;; http*) _u="$1" ;; esac
        shift
      done
      printf '%s %s %s\n' "$_m" "$_u" "$(printf '%s' "$_b" | tr -d ' \n')" >&2 ;;
    *"clients?clientId"*) printf '[{"id":"uuid-1"}]' ;;
    *"protocol-mappers/models"*) printf '%s' "$MAPPERS" ;;
  esac
}
""" + body
    env = {**os.environ, "MAPPERS": mappers}
    return subprocess.run([_BASH, "-c", harness], capture_output=True, text=True, timeout=60, env=env)


def _writes(r: subprocess.CompletedProcess) -> list[tuple[str, str, dict]]:
    out = []
    for l in r.stderr.splitlines():
        m = re.match(r"(PUT|POST) (\S+) (\{.*\})$", l)
        if m:
            out.append((m.group(1), m.group(2), json.loads(m.group(3))))
    return out


@pytest.mark.skipif(_BASH is None, reason="a POSIX bash is not available")
@pytest.mark.parametrize("order", ["id-first", "id-last"])
def test_a_pre_flip_chart_mapper_is_migrated_in_place(sandbox, order):
    r = _run_engine_d(sandbox, "[%s,%s,%s]" % (_OTHER_MAPPER, _mapper_json(order), _audience_mapper()))
    rc, n_err = r.returncode, len(r.stderr)
    assert rc == 0, f"engine-D script exited {rc}; stderr {n_err} chars"
    w = _writes(r)
    assert [x[0] for x in w] == ["PUT"], w
    _, url, body = w[0]
    assert url == "http://kc/admin/realms/r/clients/uuid-1/protocol-mappers/models/m-1234", url
    assert body["id"] == "m-1234" and body["name"] == "authz-id-svc"
    assert body["config"]["claim.name"] == "authz_id"
    assert body["config"]["claim.value"] == _ENGINE_D
    assert "mapper claim migrated email -> authz_id" in r.stdout


@pytest.mark.skipif(_BASH is None, reason="a POSIX bash is not available")
def test_an_operator_mapper_is_never_touched(sandbox):
    r = _run_engine_d(sandbox, "[%s,%s]" % (_mapper_json("id-first", value="svc:somebody-else"), _audience_mapper()))
    rc, n_err = r.returncode, len(r.stderr)
    assert rc == 0, f"engine-D script exited {rc}; stderr {n_err} chars"
    writes = _writes(r)
    n_writes = len(writes)
    assert n_writes == 0, n_writes
    assert "migrated" not in r.stdout


@pytest.mark.skipif(_BASH is None, reason="a POSIX bash is not available")
def test_a_mapper_already_on_the_claim_is_left_alone(sandbox):
    r = _run_engine_d(sandbox, "[%s,%s]" % (_mapper_json("id-first", name="authz_id"), _audience_mapper()))
    rc, n_err = r.returncode, len(r.stderr)
    assert rc == 0, f"engine-D script exited {rc}; stderr {n_err} chars"
    writes = _writes(r)
    n_writes = len(writes)
    assert n_writes == 0, n_writes
    assert "present, mapper ok" in r.stdout


@pytest.mark.skipif(_BASH is None, reason="a POSIX bash is not available")
def test_a_missing_mapper_is_still_created(sandbox):
    r = _run_engine_d(sandbox, "[%s,%s]" % (_OTHER_MAPPER, _audience_mapper()))
    rc, n_err = r.returncode, len(r.stderr)
    assert rc == 0, f"engine-D script exited {rc}; stderr {n_err} chars"
    w = _writes(r)
    assert [x[0] for x in w] == ["POST"], w
    assert w[0][1].endswith("/clients/uuid-1/protocol-mappers/models")
    assert w[0][2]["config"]["claim.name"] == "authz_id" and w[0][2]["config"]["claim.value"] == _ENGINE_D


@pytest.mark.skipif(_BASH is None, reason="a POSIX bash is not available")
def test_a_missing_bff_audience_mapper_is_added_with_the_served_audience(sandbox):
    """Without it on a service client the BFF refuses that client's tokens after the roll."""
    r = _run_engine_d(sandbox, "[%s,%s]" % (_mapper_json("id-first", name="authz_id"), _OTHER_MAPPER))
    rc, n_err = r.returncode, len(r.stderr)
    assert rc == 0, f"engine-D script exited {rc}; stderr {n_err} chars"
    w = _writes(r)
    assert [x[0] for x in w] == ["POST"], w
    _, url, body = w[0]
    assert url.endswith("/clients/uuid-1/protocol-mappers/models"), url
    assert body["protocolMapper"] == "oidc-audience-mapper"
    assert body["config"]["included.custom.audience"] == _bff_audience()
    assert body["config"]["access.token.claim"] == "true"


@pytest.mark.skipif(_BASH is None, reason="a POSIX bash is not available")
def test_control_a_present_bff_audience_mapper_is_left_alone(sandbox):
    """Control for the arm above: the same realm plus a mapper emitting the audience, under an
    operator's name. No write: the repair keys on what is emitted, never on the name."""
    r = _run_engine_d(sandbox, "[%s,%s,%s]" % (_mapper_json("id-first", name="authz_id"), _OTHER_MAPPER,
                                              _audience_mapper()))
    rc, n_err = r.returncode, len(r.stderr)
    assert rc == 0, f"engine-D script exited {rc}; stderr {n_err} chars"
    writes = _writes(r)
    n_writes = len(writes)
    assert n_writes == 0, n_writes


# ------------------------------------------------------------------ (i) local humans: create, parity, join, groups
# erin and chris are the walkers: alice's nine groups by the GROUP path only. The live sandbox realm
# already exists and the realm import never re-runs, so the reconcile job must CREATE a local human
# the realm lacks -- under any authzClaim (the attribute stays claim-gated; the user does not).

def _values_local_humans() -> list[dict]:
    values = yaml.safe_load((_REPO / _CHART / "values.yaml").read_text(encoding="utf-8"))
    return values["keycloak"]["localHumanUsers"]


def _create_lines(script: str, username: str) -> list[str]:
    """The create-if-absent blocks for `username`: a `HU="<name>"` header and a POST to /users after it."""
    out = []
    for m in re.finditer(rf'^\s*HU="{re.escape(username)}"\n(?P<body>(?:(?!^\s*HU=).*\n){{0,12}})', script, re.M):
        if 'curl -sf -X POST' in m.group("body") and '"$API/users"' in m.group("body"):
            out.append(m.group(0))
    return out


@pytest.fixture(scope="module")
def email_claim() -> str:
    # the broker refuses the email claim, so this is the switches-OFF sandbox under it
    return _render(*_SANDBOX, *_BROKER_OFF, *_set("keycloak.authzClaim", "email"))


@pytest.mark.parametrize("who", ["erin", "chris"])
def test_reconcile_creates_a_missing_local_human_under_either_claim(sandbox, email_claim, who):
    for label, rendered in (("authz_id", sandbox), ("email", email_claim)):
        blocks = _create_lines(_script(rendered), who)
        n_blocks = len(blocks)
        assert n_blocks == 1, f"{who} has no create-if-absent in the reconcile job under claim {label}"
        # the create body carries the demo password, so it is a file in the bodies Secret; the script sends it
        sends = _missing(blocks[0], f'-d @"$BODIES/user-{who}.json"')
        assert not sends, sends
        body = _bodies(rendered)[f"user-{who}.json"]
        missing = _missing(body, f'"username":"{who}"', f'"email":"{who}@example.com"', '"enabled":true', '"temporary":false')
        assert not missing, missing


def test_every_local_human_is_in_the_import_and_in_a_reconcile_create(sandbox):
    listed = [u["username"] for u in _values_local_humans()]
    assert {"erin", "chris", "alice", "bob", "carol", "agent-user"} <= set(listed)   # positive control
    imported = {u["username"] for u in _realm(sandbox)["users"]}
    script = _script(sandbox)
    for name in listed:
        assert name in imported, f"{name} is in localHumanUsers but not in the realm import"
        n_creates = len(_create_lines(script, name))
        assert n_creates, f"{name} is in localHumanUsers but the reconcile never creates it"


def _users_yaml() -> list[dict]:
    return yaml.safe_load((_REPO / "policy" / "users.yaml").read_text(encoding="utf-8"))["users"]


# agent-user's realm email is agent@example.com and users.yaml says the same, so the join below
# needs no exemption today; this set exists so a REAL divergence is named, not silently skipped.
_JOIN_EXEMPT: set[str] = set()


def test_users_yaml_humans_and_the_realm_import_are_the_same_population(sandbox):
    humans = {u["id"] for u in _users_yaml() if re.fullmatch(r"[^@\s]+@example\.com", str(u["id"]))}
    imported = {u["email"] for u in _realm(sandbox)["users"]}
    assert {"alice@example.com", "bob@example.com", "carol@example.com", "agent@example.com",
            "erin@example.com", "chris@example.com"} <= humans          # positive control
    assert humans - _JOIN_EXEMPT == imported - _JOIN_EXEMPT, (
        f"users.yaml only: {sorted(humans - imported)}; realm import only: {sorted(imported - humans)}")


#: The one group a walker holds that alice does not. Chris approved erin joining maintenance-tier-org
#: (decision 4, 2026-12-12) so the ORG-tier maintenance audiences have a member whose cell is a MAINTENANCE
#: one (the task-audience cell check); chris holds no extra. Not a subset check: an unlisted extra, or erin
#: losing this one, reds below.
_WALKER_EXTRA = {"erin": {"maintenance-tier-org"}}


@pytest.mark.parametrize("who", ["erin", "chris"])
def test_the_walkers_hold_alices_groups_and_default_and_nothing_else(who):
    by_id = {u["id"]: u for u in _users_yaml()}
    alice, walker = by_id["alice@example.com"], by_id[f"{who}@example.com"]
    # CAPABILITY-ONLY groups are exempt (ruled 2026-10-31): a group with no persona.domain cell that a
    # capability row grants to. Membership is a capability fixture (alice's alert-processors, alice's and
    # bob's mcp-callers), not part of the persona set a walker mirrors. Derived from the rail, never listed.
    cells = yaml.safe_load((_REPO / "policy" / "groups.yaml").read_text(encoding="utf-8"))["groups"]
    rows = yaml.safe_load((_REPO / "policy" / "capability_grants.yaml").read_text(encoding="utf-8"))["capabilities"]
    cap_only = {g for r in rows.values() for g in (r.get("grant_to_groups") or []) if not cells.get(g)}
    assert cap_only & set(alice["groups"]), "positive control: alice holds a capability-only group"
    mirrored = [g for g in alice["groups"] if g not in cap_only]
    assert len(mirrored) == 10, mirrored                                 # positive control: the set is non-trivial (10: the two maint-tier-ack groups, 11 and 12 before, were retired on 2026-12-10, unused since 2026-10-28; incl. obsolescence-deciders, ruling 2026-11-10 "the walkers mirror alice")
    held = [g for g in walker["groups"] if g not in cap_only]
    extras = _WALKER_EXTRA.get(who, set())
    assert len(held) == len(set(held)), held
    assert set(held) == set(mirrored) | extras and len(held) == len(mirrored) + len(extras), (held, mirrored, extras)
    # each ruled extra is a group that grants no cell, so it widens nobody's reach
    assert all(not cells.get(g) for g in extras), extras
    assert walker["default"] == alice["default"]
    # NO DIRECT GRANT. The only rows naming a walker are the capability rows whose grant_to is DERIVED from
    # group membership (the two derived-invoker seals pin each such row to the derived set exactly, both
    # ways, so a missing or an extra walker reds there). Here: erin and chris name the same rows; none is
    # in task or asset grants; and every row naming one also names alice, whose groups they hold.
    def _rows(fname: str, who_id: str) -> set[str]:
        doc = yaml.safe_load((_REPO / "policy" / fname).read_text(encoding="utf-8"))
        text = (_REPO / "policy" / fname).read_text(encoding="utf-8")
        assert "alice@example.com" in text                              # positive control: the file is read
        found: set[str] = set()
        def walk(node, key=None):
            if isinstance(node, dict):
                for k, v in node.items():
                    if k in ("grant_to", "subject") and (v == who_id or (isinstance(v, list) and who_id in v)):
                        found.add(str(key))
                    walk(v, k if isinstance(v, dict) else key)
            elif isinstance(node, list):
                for v in node:
                    walk(v, key)
        walk(doc)
        return found

    me, other = f"{who}@example.com", ("chris" if who == "erin" else "erin") + "@example.com"
    assert _rows("capability_grants.yaml", "alice@example.com"), "positive control: alice names capability rows"
    mine = _rows("capability_grants.yaml", me)
    assert mine and mine == _rows("capability_grants.yaml", other), mine
    assert mine <= _rows("capability_grants.yaml", "alice@example.com"), mine
    assert not _rows("task_grants.yaml", me) and not _rows("asset_grants.yaml", me), who


# ------------------------------------------------------------------ keycloak.truststore (ruled 2026-10-12)
# There is no lab CA: OpenDDIL's issuer is a self-signed leaf, pinned by trusting exactly that leaf. The
# leaf PEM lives in a Secret created out of band (existingSecret); the chart never carries the cert.
_TRUST_ON = [*_set("keycloak.truststore.enabled", True),
             *_set("keycloak.truststore.existingSecret", "leaf-trust"),
             *_set("keycloak.truststore.key", "ca.pem")]


def _kc_pod(rendered: str) -> dict:
    (sts,) = [d for d in _docs(rendered) if d["kind"] == "StatefulSet" and d["metadata"]["name"] == "t-keycloak"]
    return sts["spec"]["template"]


def test_truststore_a_existing_secret_mounts_a_secret_volume_and_renders_no_configmap():
    out = _render(*_SANDBOX, *_TRUST_ON)
    pod = _kc_pod(out)
    c = pod["spec"]["containers"][0]
    env = {e["name"]: e.get("value") for e in c["env"]}
    assert env["KC_TRUSTSTORE_PATHS"] == "/opt/keycloak/conf/truststores/ca.pem"
    (m,) = [m for m in c["volumeMounts"] if m["name"] == "truststore"]
    assert m["readOnly"] is True
    (v,) = [v for v in pod["spec"]["volumes"] if v["name"] == "truststore"]
    assert v.get("secret") == {"secretName": "leaf-trust"} and "configMap" not in v, v
    ts_docs = sorted(d["metadata"]["name"] for d in _docs(out) if "truststore" in d["metadata"]["name"])
    assert not ts_docs, ts_docs
    assert "checksum/truststore" in pod["metadata"]["annotations"]


def test_truststore_b_enabled_with_no_source_fails_the_render():
    err = _render_fails(*_SANDBOX, *_set("keycloak.truststore.enabled", True),
                        *_set("keycloak.truststore.existingSecret", ""))
    assert "existingSecret" in err and "existingConfigMap" in err and "exactly one" in err


def test_truststore_c_enabled_with_both_sources_fails_the_render():
    err = _render_fails(*_SANDBOX, *_TRUST_ON, *_set("keycloak.truststore.existingConfigMap", "cm"))
    assert "existingSecret" in err and "existingConfigMap" in err and "exactly one" in err


def test_truststore_c2_the_configmap_alone_is_still_a_source():
    out = _render(*_SANDBOX, *_set("keycloak.truststore.enabled", True),
                  *_set("keycloak.truststore.existingSecret", ""),
                  *_set("keycloak.truststore.existingConfigMap", "cm"))
    (v,) = [v for v in _kc_pod(out)["spec"]["volumes"] if v["name"] == "truststore"]
    assert v.get("configMap") == {"name": "cm"} and "secret" not in v, v


def test_truststore_d_setting_capem_fails_with_the_removal_message():
    err = _render_fails(*_SANDBOX, *_TRUST_ON, *_set("keycloak.truststore.caPem", "x"))
    said = "caPem was removed" in err and "keycloak.truststore.existingSecret" in err
    assert said


def test_truststore_e_disabled_renders_no_truststore_volume_or_env(sandbox):
    out = sandbox
    pod = _kc_pod(out)
    hit = "KC_TRUSTSTORE_PATHS" in out
    assert not hit
    assert all(v["name"] != "truststore" for v in pod["spec"]["volumes"])
    assert "annotations" not in pod["metadata"] or "checksum/truststore" not in pod["metadata"]["annotations"]


def test_truststore_f_committed_sandbox_values_trust_the_lab_ca_secret(committed):
    v = yaml.safe_load((_REPO / _CHART / "values-sandbox.yaml").read_text(encoding="utf-8"))["keycloak"]
    t = v["truststore"]
    assert t["existingSecret"] == "keycloak-openddil-trust" and t["key"] == "ca.pem", t
    assert t["enabled"] is True and v["brokers"]["openddil"]["enabled"] is True
    assert "caPem" not in t and not t.get("existingConfigMap")
    (vol,) = [x for x in _kc_pod(committed)["spec"]["volumes"] if x["name"] == "truststore"]
    assert vol["secret"]["secretName"] == "keycloak-openddil-trust"
