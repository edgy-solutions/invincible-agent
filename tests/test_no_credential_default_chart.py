"""THE CHART SHIPS NO DEFAULT FOR A CREDENTIAL (0.4.94).

A Keycloak client secret, an admin password or a bucket key with a literal default in
`values.yaml` or a template is a credential published with the chart: every deployment that
did not override it ran on a value anyone could read, and every new realm was imported with it.

So there is no default. Each reader `required`s its key, an unset key stops the render and the
message NAMES the key. Keys covered: the 16 `keycloak.*ClientSecret` keys (15 read by
`secrets.yaml`, `docToolsClientSecret` read only by the realm import, `caseRunnerClientSecret`
once defaulted only inside a template) and 7 non-client keys.

Existing realms keep the secret they were imported with; reconcile never rotates one, so this
protects a NEW realm only. Rotation is a separate decision.

The suite renders with `scripts/values-render-placeholders.yaml` (tests/conftest.py inserts it
into every `helm template`). THIS file turns that off so it can see the refusal.

An assertion message here names a key and never a value.

Run: uv run --frozen pytest tests/test_no_credential_default_chart.py -v
"""
from __future__ import annotations

import copy
import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[1]
_CHART = "helm/invincible-agent"
_OVERLAY = _REPO / "scripts" / "values-render-placeholders.yaml"

pytestmark = pytest.mark.skipif(shutil.which("helm") is None, reason="helm not installed")


def _flat(d: dict, prefix: str = "") -> dict[str, object]:
    out: dict[str, object] = {}
    for k, v in d.items():
        p = f"{prefix}{k}"
        if isinstance(v, dict):
            out.update(_flat(v, p + "."))
        else:
            out[p] = v
    return out


_OVERLAY_DOC = yaml.safe_load(_OVERLAY.read_text(encoding="utf-8"))
KEYS = sorted(_flat(_OVERLAY_DOC))
CLIENT_KEYS = [k for k in KEYS if k.endswith("ClientSecret")]


def _render(values: dict | None, tmp_path: Path, monkeypatch) -> subprocess.CompletedProcess:
    monkeypatch.setenv("IAGENT_NO_RENDER_OVERLAY", "1")
    cmd = ["helm", "template", "t", _CHART]
    if values is not None:
        f = tmp_path / "v.yaml"
        f.write_text(yaml.safe_dump(values), encoding="utf-8")
        cmd += ["-f", str(f)]
    return subprocess.run(cmd, capture_output=True, text=True, cwd=str(_REPO), timeout=300)


def _without(doc: dict, dotted: str, blank: bool) -> dict:
    d = copy.deepcopy(doc)
    *parents, leaf = dotted.split(".")
    node = d
    for p in parents:
        node = node[p]
    if blank:
        node[leaf] = ""
    else:
        del node[leaf]
    return d


# ── the shape of the set ─────────────────────────────────────────────────────────────────────
def test_the_set_is_sixteen_client_keys_and_eight_others():
    assert len(CLIENT_KEYS) == 16, CLIENT_KEYS
    assert len(KEYS) - len(CLIENT_KEYS) == 8, [k for k in KEYS if k not in CLIENT_KEYS]


# ── control: it renders when every key is set; refuses when none is ──────────────────────────
def test_with_every_key_set_the_chart_renders(tmp_path, monkeypatch):
    r = _render(_OVERLAY_DOC, tmp_path, monkeypatch)
    assert r.returncode == 0, r.stderr[-500:]
    assert "kind: Secret" in r.stdout


def test_on_bare_defaults_the_render_refuses_and_names_a_key(tmp_path, monkeypatch):
    r = _render(None, tmp_path, monkeypatch)
    assert r.returncode != 0
    assert any(k in r.stderr for k in KEYS), r.stderr[-400:]
    assert "is unset" in r.stderr


# ── each key, unset or empty, stops the render and is named ──────────────────────────────────
@pytest.mark.parametrize("blank", [False, True], ids=["absent", "empty-string"])
@pytest.mark.parametrize("key", KEYS)
def test_an_unset_key_refuses_and_names_itself(key, blank, tmp_path, monkeypatch):
    r = _render(_without(_OVERLAY_DOC, key, blank), tmp_path, monkeypatch)
    assert r.returncode != 0, f"{key} unset ({'empty' if blank else 'absent'}) still rendered"
    assert f"{key} is unset" in r.stderr, f"refusal did not name {key}: {r.stderr[-300:]}"


# ── nothing tracked supplies a default ───────────────────────────────────────────────────────
def _get(doc: dict, dotted: str):
    for p in dotted.split("."):
        if not isinstance(doc, dict) or p not in doc:
            return None
        doc = doc[p]
    return doc


def test_values_yaml_carries_no_value_for_any_key():
    doc = yaml.safe_load((_REPO / _CHART / "values.yaml").read_text(encoding="utf-8"))
    set_ = [k for k in KEYS if _get(doc, k) not in (None, "")]
    assert not set_, f"values.yaml still ships a default for: {set_}"


def test_the_tracked_sandbox_values_carry_no_credential():
    """Not a client secret, not the neo4j or fuseki password: the sandbox sets them all in its
    secret file (values-sandbox.secret.yaml), which is never tracked."""
    doc = yaml.safe_load((_REPO / _CHART / "values-sandbox.yaml").read_text(encoding="utf-8"))
    set_ = [k for k in KEYS if _get(doc, k) not in (None, "")]
    assert not set_, f"values-sandbox.yaml tracks a credential: {set_}"


@pytest.mark.parametrize("key", ["neo4j.auth.password", "fuseki.auth.adminPassword"])
def test_removing_the_sandbox_literal_leaves_the_base_map_in_place(key):
    """A bare `auth:` (null) in a later values file DELETES the base map, and the template then
    fails on a nil pointer rather than naming the key. The sandbox file keeps no empty parent."""
    doc = yaml.safe_load((_REPO / _CHART / "values-sandbox.yaml").read_text(encoding="utf-8"))
    parent = _get(doc, key.rsplit(".", 1)[0])
    assert parent is None or isinstance(parent, dict), f"{key}: parent is {type(parent).__name__}"


def test_no_template_defaults_a_key_it_requires():
    # Whole dotted paths: a bare leaf such as `secretKey` is also a Kubernetes Secret KEY NAME.
    full = "|".join(re.escape(k) for k in KEYS)
    pat = re.compile(r"\.Values\.(%s)[^}]*\|\s*default" % full)
    hits = []
    for p in sorted((_REPO / _CHART / "templates").glob("*")):
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if pat.search(line):
                hits.append(f"{p.name}:{n}")
    assert not hits, f"a template defaults a credential key at: {hits}"


# ── the realm import and the Secret read the same value ──────────────────────────────────────
def test_every_client_secret_reaches_the_realm_import_and_the_secret_agrees(tmp_path, monkeypatch):
    r = _render(_OVERLAY_DOC, tmp_path, monkeypatch)
    assert r.returncode == 0, r.stderr[-300:]
    docs = r.stdout.split("\n---\n")
    realm = [d for d in docs if "kind: ConfigMap" in d and '"clients"' in d]
    secret = [d for d in docs if "kind: Secret" in d and "-secrets" in d.split("name:", 1)[-1][:40]]
    assert realm, "no ConfigMap carrying the realm clients"
    assert secret, "no -secrets Secret"
    realm_text, secret_text = "\n".join(realm), "\n".join(secret)
    # caseRunnerClientSecret: the iagent-case-runner CLIENT is declared in values-sandbox.yaml, not
    # in the chart's base clients, so the base realm import does not carry it.
    missing_realm = [k for k in CLIENT_KEYS
                     if not k.endswith("caseRunnerClientSecret")
                     and f"render-only-{k.split('.')[-1]}" not in realm_text]
    assert not missing_realm, f"the realm import does not carry: {missing_realm}"
    # docToolsClientSecret is read only by the realm import; the Secret carries the other 15.
    missing_secret = [k for k in CLIENT_KEYS
                      if not k.endswith("docToolsClientSecret")
                      and f"render-only-{k.split('.')[-1]}" not in secret_text]
    assert not missing_secret, f"the -secrets Secret does not carry: {missing_secret}"


# ── the CLASS seal: independent of the overlay (gov's item 3 on #586) ─────────────────────────
# The seal above takes its census from the overlay, so a credential the overlay omits is invisible
# to it. This one reads every tracked values file and every template for the CLASS: a leaf named
# like a credential, with a value, and a `default "<literal>"` on such a read.
#
# A leaf that is a Kubernetes object or key NAME is not a credential; the allowlist names those by
# FULL PATH, never by leaf: `secretKey` names a key at keycloak.brokers.openddil.secretKey and is a
# credential at minioBucketInit.secretKey.
# api_key / apikey and token leaves are credentials too (gov's item 2 on #586): K14a and K14b put a
# literal under an openaiApiKey leaf and the seal passed. Widen the regex; exclude by FULL PATH.
_CRED_LEAF = re.compile(r"(?i)(password|secret|accesskey|access_key|aws_\w*key|api_?key|token)")
# Leaves that name a Secret object or a key in one, throughout the chart.
_NAME_LEAVES = {"secretref", "secretname", "existingsecret", "pgpasswordsecretkey"}
# Full paths whose value is a NAME.
_NAME_PATHS = {
    "primeSubstrate.caBundle.secretKey",
    "cortexBff.tlsTrust.secretKey",
    "keycloak.brokers.openddil.secretKey",
}
# Not a secret, by full path: the OpenAI-compatible client refuses to start without SOME api key, and
# the model host ignores it, so the sandbox sends the public placeholder string.
_PUBLIC_PLACEHOLDER = {"agentFleet.env.LLM_API_KEY"}
# Not a secret, by full path: the address a service asks for a token, not a token.
_TOKEN_ADDRESS = {"dataAnalyst.env.KEYCLOAK_TOKEN_URL"}
_ALLOW = _NAME_PATHS | _PUBLIC_PLACEHOLDER | _TOKEN_ADDRESS
_TRACKED_VALUES = ("values.yaml", "values-sandbox.yaml")


def _is_cred_leaf(path: str) -> bool:
    leaf = path.rsplit(".", 1)[-1]
    return bool(_CRED_LEAF.search(leaf)) and leaf.lower() not in _NAME_LEAVES


def _walk(d, p=""):
    if isinstance(d, dict):
        for k, v in d.items():
            yield from _walk(v, f"{p}{k}.")
    elif isinstance(d, list):
        for i, v in enumerate(d):
            yield from _walk(v, f"{p}{i}.")
    else:
        yield p[:-1], d


def _literal_credentials(doc) -> list[str]:
    """Full paths in one values document that carry a non-empty scalar under a credential-like leaf
    and are not on the allowlist. Paths only: never the value."""
    return sorted(p for p, v in _walk(doc)
                  if _is_cred_leaf(p) and v not in (None, "") and p not in _ALLOW)


_DEFAULT_AFTER = re.compile(r"\.Values\.([\w.]+)[^}]*?\|\s*default\s+\"[^\"]+\"")
_DEFAULT_BEFORE = re.compile(r"default\s+\"[^\"]+\"\s+\.Values\.([\w.]+)")


def _defaulted_credential_reads(text: str) -> list[int]:
    """Line numbers where a credential-like `.Values` read is piped into `default "<literal>"`."""
    hits = []
    for n, line in enumerate(text.splitlines(), 1):
        for rx in (_DEFAULT_AFTER, _DEFAULT_BEFORE):
            for m in rx.finditer(line):
                if _is_cred_leaf(m.group(1)):
                    hits.append(n)
    return sorted(set(hits))


@pytest.mark.parametrize("name", _TRACKED_VALUES)
def test_no_tracked_values_file_carries_a_credential_literal(name):
    doc = yaml.safe_load((_REPO / _CHART / name).read_text(encoding="utf-8"))
    assert not _literal_credentials(doc), (
        f"{name} carries a non-empty value under a credential-like key at: {_literal_credentials(doc)}")


def test_the_class_allowlist_has_no_stale_entry():
    """Every allowlisted path is still a non-empty leaf in a tracked file; an entry that matches
    nothing hides the next literal that takes its place."""
    present = set()
    for name in _TRACKED_VALUES:
        doc = yaml.safe_load((_REPO / _CHART / name).read_text(encoding="utf-8"))
        present |= {p for p, v in _walk(doc) if v not in (None, "")}
    stale = sorted(_ALLOW - present)
    assert not stale, f"allowlisted paths that no tracked values file sets: {stale}"


def test_no_template_pipes_a_credential_read_into_a_literal_default():
    hits = []
    for p in sorted((_REPO / _CHART / "templates").glob("*")):
        for n in _defaulted_credential_reads(p.read_text(encoding="utf-8")):
            hits.append(f"{p.name}:{n}")
    assert not hits, f"a template defaults a credential-like read to a literal at: {hits}"


def test_the_class_seal_fires_on_a_literal_put_back():
    """CONTROL. The seal must see the literal that was removed from values.yaml (userDeployments
    pub-tools codeLocation.env AWS_SECRET_ACCESS_KEY), a key the overlay does not name."""
    doc = yaml.safe_load((_REPO / _CHART / "values.yaml").read_text(encoding="utf-8"))
    env = doc["userDeployments"]["pub-tools"]["codeLocation"]["env"]
    assert "AWS_SECRET_ACCESS_KEY" in env and _literal_credentials(doc) == []
    env["AWS_SECRET_ACCESS_KEY"] = "x"
    assert _literal_credentials(doc) == ["userDeployments.pub-tools.codeLocation.env.AWS_SECRET_ACCESS_KEY"]


@pytest.mark.parametrize("line", [
    '{{ .Values.domainBroker.s3AccessKey | default "x" | quote }}',
    '{{ default "x" .Values.someDeployment.apiPassword }}',
])
def test_the_template_seal_fires_on_a_literal_default(line):
    """CONTROL for the template half of the class seal."""
    assert _defaulted_credential_reads(line) == [1]


def test_the_template_seal_lets_a_name_default_through():
    assert _defaulted_credential_reads('{{ default "password" .Values.electric.db.secret.key }}') == []
    assert _defaulted_credential_reads('{{ .Values.domainBroker.pgPasswordSecretKey | default "x" }}') == []


# ── the MinIO pair has ONE home (gov's item 1) ─────────────────────────────────────────────
def _render_files(extra: list[str], tmp_path: Path, monkeypatch, values: dict | None = None):
    monkeypatch.setenv("IAGENT_NO_RENDER_OVERLAY", "1")
    cmd = ["helm", "template", "t", _CHART, "-f", str(_OVERLAY), *extra]
    if values is not None:
        f = tmp_path / "v2.yaml"
        f.write_text(yaml.safe_dump(values), encoding="utf-8")
        cmd += ["-f", str(f)]
    return subprocess.run(cmd, capture_output=True, text=True, cwd=str(_REPO), timeout=300)


def test_every_minio_consumer_takes_the_one_pair(tmp_path, monkeypatch):
    """Seven sites carried the pair as literals: four userDeployments env maps, agentFleet.env,
    cortexBff.env and domainBroker's access-key default. All now resolve from
    minioBucketInit.accessKey / .secretKey, so a rotation of two values moves all of them."""
    r = _render_files(["-f", str(_REPO / _CHART / "values-sandbox.yaml")], tmp_path, monkeypatch)
    assert r.returncode == 0, r.stderr[-400:]
    assert not _retired_token_lines(r.stdout, _retired_pairs()), "a rendered object still carries a retired MinIO literal"
    acc = r.stdout.count("render-only-minioBucketInit-accessKey")
    sec = r.stdout.count("render-only-minioBucketInit-secretKey")
    # access key: the bucket-init job + 7 sites; secret key: the job + the 6 env sites + the domain
    # broker's S3_SECRET_KEY, which defaults to it.
    assert acc >= 8, f"access key reaches {acc} places, expected the job and seven consumers"
    assert sec >= 8, f"secret key reaches {sec} places, expected the job and seven consumers"


@pytest.mark.parametrize("key", ["accessKey", "secretKey"])
def test_an_unset_minio_pair_refuses_and_names_itself(key, tmp_path, monkeypatch):
    r = _render_files(["-f", str(_REPO / _CHART / "values-sandbox.yaml")], tmp_path, monkeypatch,
                      {"minioBucketInit": {key: ""}})
    assert r.returncode != 0
    assert f"minioBucketInit.{key} is unset" in r.stderr, r.stderr[-300:]


# ── externalNeo4j.password (gov's item 2) ───────────────────────────────────────────────────
def test_an_external_neo4j_without_a_password_refuses_and_names_it(tmp_path, monkeypatch):
    base = {"neo4j": {"enabled": False}, "externalNeo4j": {"uri": "bolt://external:7687"}}
    r = _render_files([], tmp_path, monkeypatch, base)
    assert r.returncode != 0
    assert "externalNeo4j.password is unset" in r.stderr, r.stderr[-300:]
    ok = _render_files([], tmp_path, monkeypatch,
                       {**base, "externalNeo4j": {**base["externalNeo4j"], "password": "render-only-ext"}})
    assert ok.returncode == 0, ok.stderr[-300:]


# ── the realm import is the ONLY guard when reconcile is off (gov's item 4) ──────────────────
def test_with_reconcile_off_the_realm_import_alone_refuses_an_unset_doc_tools_secret(tmp_path, monkeypatch):
    """`keycloak.docToolsClientSecret` is read only by the realm import (keycloak-configmap.yaml)
    and the reconcile helper; `secrets.yaml` does not carry it. With reconcile OFF the realm
    import's `required` is its only guard, so dropping it renders `"secret": ""`. The parametrized
    case above (reconcile on) cannot see that, because the helper refuses first.

    Reconcile ALONE (the helper's `required` dropped, the realm import's kept) is equivalent by
    reach, judged by reading and not by measurement: realm-reconcile-job.yaml renders only under
    keycloak.enabled AND reconcileClients.enabled, while keycloak-configmap.yaml renders under
    keycloak.enabled and ranges over the same $allServiceClients. Wherever the helper renders, the
    realm import's `required` fires first on the same key. Do not re-chase it."""
    doc = copy.deepcopy(_OVERLAY_DOC)
    doc["keycloak"]["reconcileClients"] = {"enabled": False}
    doc["keycloak"]["docToolsClientSecret"] = ""
    r = _render(doc, tmp_path, monkeypatch)
    assert r.returncode != 0, "reconcile off and an empty docToolsClientSecret still rendered"
    assert "keycloak.docToolsClientSecret is unset" in r.stderr, r.stderr[-300:]


# ── the retired MinIO pair stays out of tracked text (gov's item 1 on #586) ─────────────────────
# The class seal walks parsed YAML, so a comment can bring the retired pair back unseen. This one
# slides a window of each retired literal's length over every line of the tracked text under
# helm/, scripts/ and tests/, hashes each window, and compares (length, sha256 prefix) with the
# retired pairs; it fails with path:line. There is no tokenizer, so no form of a line (a shell
# default, URL userinfo, markdown, trailing punctuation) can hide a literal. A window never spans
# whitespace: a credential holds none. It never holds the values: this file must not spell them.
#
# Out of scope, named, and pending other owners (rotation packet, not this seal): the pair is the
# os.getenv default of the cortex-bff image proxy in src/iagent/gateway.py (the `_MINIO_ACCESS_KEY`
# and `_MINIO_SECRET_KEY` module constants), and the access key alone sits in a table header in
# docs/plans/broker-advertises-unminted-credential.md. Neither file is scanned.
# The base Postgres password is also the default of PROJECTOR_POSTGRES_DSN in
# src/iagent/projector/apply_loop.py (a DSN with userinfo); src/ is outside the scan roots and is
# listed in the PR for its owner.
_RETIRED_MINIO = {(13, "08a8f62b"), (20, "37d0fd1b")}
# The four Postgres literals values.yaml and values-sandbox.yaml carried (application and superuser
# password, base and sandbox). None is left out: each is 15 characters or more and the census found
# no unrelated text that hashes to one. The user name and the database name (6 characters) are not
# credentials and are too short for a window table.
_RETIRED_POSTGRES = {(15, "42584588"), (17, "c2b00a3f"), (23, "08423f02"), (25, "04570734")}
_RETIRED_PAIRS = _RETIRED_MINIO | _RETIRED_POSTGRES
_SCAN_ROOTS = ("helm/", "scripts/", "tests/")
_WS = re.compile(r"\s+")


def _sha8(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:8]


def _retired_pairs() -> set[tuple[int, str]]:
    """The retired pairs, plus any `SEAL_EXTRA_RETIRED=<len>:<sha8>,...` a control registers.
    The hook only ever ADDS pairs: it can make the seal stricter, never weaker."""
    pairs = set(_RETIRED_PAIRS)
    for item in filter(None, os.environ.get("SEAL_EXTRA_RETIRED", "").split(",")):
        n, h = item.split(":")
        pairs.add((int(n), h))
    return pairs


def _retired_token_lines(text: str, pairs: set[tuple[int, str]]) -> list[int]:
    """1-based line numbers where a window of a retired literal's length hashes to a retired pair.
    The window slides inside each whitespace-free run, one hash per window. A literal embedded in a
    longer word (`xLITERALx`) is a hit too: deliberate, an embedding is still the literal."""
    lengths = sorted({n for n, _ in pairs})
    return [lineno for lineno, line in enumerate(text.split("\n"), 1)
            if any((n, _sha8(run[i:i + n])) in pairs
                   for run in _WS.split(line) if len(run) >= lengths[0]
                   for n in lengths if len(run) >= n
                   for i in range(len(run) - n + 1))]


def _tracked_text_hits(pairs: set[tuple[int, str]]) -> list[str]:
    files = subprocess.run(["git", "ls-files", *_SCAN_ROOTS], capture_output=True, text=True,
                           cwd=str(_REPO), timeout=60, check=True).stdout.splitlines()
    hits = []
    for f in files:
        if f.endswith(".lock"):
            continue
        try:
            raw = (_REPO / f).read_bytes()
            if b"\0" in raw:
                continue
            text = raw.decode("utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        hits += [f"{f}:{n}" for n in _retired_token_lines(text, pairs)]
    return hits


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_no_tracked_text_carries_a_retired_minio_literal():
    hits = _tracked_text_hits(_retired_pairs())
    assert not hits, f"tracked text under {_SCAN_ROOTS} holds a retired credential literal at: {hits}"


def test_the_hash_seal_fires_on_a_planted_token_and_on_no_other():
    """CONTROL. The token is built here at run time and its own (length, sha8) is registered, so the
    tree never holds a real literal. Every form gov measured must fire: bare, quoted, `K=tok`, a
    comma list, `{{ tok }}`, `${X:-tok}`, URL userinfo as the user and as the password,
    `tok/bucket`, `tok.`, `tok!`, `**tok**` and `_tok_`. A token one character short, a different
    token, or one split by whitespace must not. A token embedded in a longer word (`xtokx`) DOES
    fire, on purpose: an embedding is still the literal."""
    tok = "synthetic-" + "q" * 9
    pairs = {(len(tok), _sha8(tok))}
    forms = [
        f"# a comment naming {tok} in prose",
        f"{tok}",
        f'  s3AccessKey: "{tok}"',
        f"  AWS_ACCESS_KEY_ID={tok} \\",
        f"a, b, {tok}, c",
        f"value: {{{{ {tok} }}}}",
        f"KEY=${{X:-{tok}}}",
        f"http://{tok}:pw@host/",
        f"http://user:{tok}@host/",
        f"s3://{tok}/bucket",
        f"the key is {tok}.",
        f"never {tok}!",
        f"**{tok}**",
        f"_{tok}_",
        f"x{tok}x is embedded and still the literal",
    ]
    assert _retired_token_lines("\n".join(forms), pairs) == list(range(1, len(forms) + 1))
    clean = ["# a clean line", f"# {tok[:-1]} is one character short",
             f"# {tok[:-1]}z is a different token", f"# {tok[:5]} {tok[5:]} is split on whitespace"]
    assert _retired_token_lines("\n".join(clean), pairs) == []
    assert _retired_token_lines("\n".join(forms), {(len(tok), "00000000")}) == []


def test_the_walk_reaches_every_root_every_yaml_file_and_a_run_shorter_than_the_longest_literal(tmp_path, monkeypatch):
    """CONTROL for the walk, not the hash (gov's follow-up on #586). Two lengths are registered and the
    SHORTER token sits as a bare word in a `.yaml` file under each of the three roots, in a small git
    tree of its own, with a decoy outside the roots. Exactly those three path:line hits must come back:
    a walk that scans only `helm/`, that skips `.yaml`, or that skips a run shorter than the longest
    registered literal each lose at least one of them."""
    short = "synthetic-" + "q" * 5
    long_ = "synthetic-" + "z" * 15
    pairs = {(len(short), _sha8(short)), (len(long_), _sha8(long_))}
    assert len(short) < len(long_)
    for root in (*_SCAN_ROOTS, "docs/"):
        (tmp_path / root).mkdir(parents=True)
        (tmp_path / root / "x.yaml").write_text(short + "\n", encoding="utf-8")
    for cmd in (["init", "-q"], ["add", "-A"]):
        subprocess.run(["git", *cmd], cwd=str(tmp_path), check=True, capture_output=True, timeout=60)
    monkeypatch.setitem(globals(), "_REPO", tmp_path)
    assert sorted(_tracked_text_hits(pairs)) == ["helm/x.yaml:1", "scripts/x.yaml:1", "tests/x.yaml:1"]


def test_the_retired_pairs_are_the_two_minio_and_the_four_postgres_the_chart_retired():
    """The registered pairs are what gov measured at b72e0922 (an access key of 13 characters and a
    secret key of 20) and the four Postgres passwords the values files carried (15, 17, 23, 25).
    A hash that drifted would turn the seal into a no-op."""
    assert sorted(_RETIRED_MINIO) == [(13, "08a8f62b"), (20, "37d0fd1b")]
    assert sorted(_RETIRED_POSTGRES) == [(15, "42584588"), (17, "c2b00a3f"), (23, "08423f02"), (25, "04570734")]
    assert _RETIRED_PAIRS == _RETIRED_MINIO | _RETIRED_POSTGRES


# ── the class seal reads api-key and token leaves too (gov's item 2) ─────────────────────────────
@pytest.mark.parametrize("path", [
    "agentFleet.secrets.openaiApiKey",      # K14a
    "secrets.openaiApiKey",                 # K14b
    "secrets.hfToken",
    "secrets.datahubToken",
    "agentFleet.env.SUPERSET_ACCESS_TOKEN",
])
def test_the_class_seal_fires_on_an_api_key_or_token_leaf(path):
    doc: dict = {}
    node = doc
    *parents, leaf = path.split(".")
    for p in parents:
        node = node.setdefault(p, {})
    node[leaf] = "x"
    assert _literal_credentials(doc) == [path]


def test_the_public_placeholder_is_allowlisted_by_full_path_only():
    assert _literal_credentials({"agentFleet": {"env": {"LLM_API_KEY": "x"}}}) == []
    assert _literal_credentials({"other": {"env": {"LLM_API_KEY": "x"}}}) == ["other.env.LLM_API_KEY"]


# ── an explicit value still wins over the derived one (gov's item 3, K7) ─────────────────────────
def _configmap_data(stdout: str, name: str = "t-config") -> dict:
    docs = [d for d in yaml.safe_load_all(stdout) if isinstance(d, dict)]
    (cm,) = [d for d in docs if d.get("kind") == "ConfigMap" and d["metadata"]["name"] == name]
    return cm["data"]


def test_an_explicit_minio_name_in_agent_fleet_env_wins_and_the_other_three_derive(tmp_path, monkeypatch):
    explicit = "an-explicit-object-store-access-key"
    r = _render_files(["--show-only", "templates/configmap.yaml",
                       "-f", str(_REPO / _CHART / "values-sandbox.yaml")], tmp_path, monkeypatch,
                      {"agentFleet": {"env": {"MINIO_ACCESS_KEY": explicit, "AWS_ACCESS_KEY_ID": "",
                                              "AWS_SECRET_ACCESS_KEY": "", "MINIO_SECRET_KEY": ""}}})
    assert r.returncode == 0, r.stderr[-400:]
    data = _configmap_data(r.stdout)
    assert data["MINIO_ACCESS_KEY"] == explicit, "an explicit value no longer wins over the derived pair"
    assert data["AWS_ACCESS_KEY_ID"] == "render-only-minioBucketInit-accessKey"
    assert data["AWS_SECRET_ACCESS_KEY"] == "render-only-minioBucketInit-secretKey"
    assert data["MINIO_SECRET_KEY"] == "render-only-minioBucketInit-secretKey"


# ── domainBroker.s3SecretKey defaults to the pair's secret, as the access key does (gov, not blocking) ──
_BROKER_SECRET = re.compile(r"name: S3_SECRET_KEY\s+value: \"([^\"]*)\"")


def _broker_s3_secret(tmp_path, monkeypatch, values: dict | None):
    r = _render_files(["--show-only", "templates/domain-broker.yaml",
                       "-f", str(_REPO / _CHART / "values-sandbox.yaml")], tmp_path, monkeypatch, values)
    assert r.returncode == 0, r.stderr[-400:]
    return _BROKER_SECRET.findall(r.stdout)


def test_the_broker_s3_secret_defaults_to_the_pairs_secret(tmp_path, monkeypatch):
    assert _broker_s3_secret(tmp_path, monkeypatch, None) == ["render-only-minioBucketInit-secretKey"]


def test_an_explicit_broker_s3_secret_still_wins(tmp_path, monkeypatch):
    assert _broker_s3_secret(tmp_path, monkeypatch,
                             {"domainBroker": {"s3SecretKey": "an-explicit-broker-secret"}}) == ["an-explicit-broker-secret"]


def _empty_minio_secret_env_entries(node, path=()):
    """Every `MINIO_SECRET_KEY` / `AWS_SECRET_ACCESS_KEY` entry a values file declares empty (it
    would derive from the pair), as {path: ...} so a test can give each an explicit value."""
    out: dict = {}
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("MINIO_SECRET_KEY", "AWS_SECRET_ACCESS_KEY") and not v:
                out[path + (k,)] = "an-explicit-env-secret"
            else:
                out.update(_empty_minio_secret_env_entries(v, path + (k,)))
    return out


def test_the_brokers_own_required_refuses_when_the_bucket_job_is_off_and_the_pair_is_empty(tmp_path, monkeypatch):
    """S3 SEAL. With `minioBucketInit.enabled` true, the bucket job's own `required` refuses first and
    the broker's is never reached. An installation with its own MinIO runs with the job off; there
    the broker's `required` is the only guard, so it is sealed alone: job off, the pair's secret
    empty, every env entry that would derive from it given an explicit value, the broker on. The
    render must refuse and name `domainBroker.s3SecretKey`."""
    values: dict = {"minioBucketInit": {"enabled": False, "secretKey": ""}, "domainBroker": {"enabled": True, "s3SecretKey": ""}}
    for f in ("values.yaml", "values-sandbox.yaml"):
        doc = yaml.safe_load((_REPO / _CHART / f).read_text(encoding="utf-8"))
        for path, v in _empty_minio_secret_env_entries(doc).items():
            node = values
            for p in path[:-1]:
                node = node.setdefault(p, {})
            node[path[-1]] = v
    r = _render_files(["-f", str(_REPO / _CHART / "values-sandbox.yaml")], tmp_path, monkeypatch, values)
    assert r.returncode != 0, "the broker rendered with no secret at all"
    assert "domainBroker.s3SecretKey is unset" in r.stderr, r.stderr[-400:]


# ── the Postgres passwords: required where read, and no template reads the value directly ──────────
def _render_pg(tmp_path, monkeypatch, values: dict | None = None, *, overlay_pg: bool = True):
    """The chart under the render-only overlay, then `values` on top. `overlay_pg=False` removes the
    overlay's application password first, so a case can leave it unset."""
    doc = copy.deepcopy(_OVERLAY_DOC)
    if not overlay_pg:
        doc["postgresql"]["auth"].pop("password")
    for k, v in (values or {}).items():
        doc.setdefault(k, {})
        for k2, v2 in v.items():
            if isinstance(v2, dict):
                doc[k].setdefault(k2, {}).update(v2)
            else:
                doc[k][k2] = v2
    return _render(doc, tmp_path, monkeypatch)


def test_an_empty_superuser_password_refuses_and_names_it_even_with_the_application_password_set(tmp_path, monkeypatch):
    """`postgresql.auth.postgresPassword` is required and does not fall back to the application
    password: the `postgres` role's password need not equal it, and the hooks connect with this one."""
    r = _render_pg(tmp_path, monkeypatch)
    assert r.returncode == 0, r.stderr[-400:]
    for blank in ("", None):
        doc = copy.deepcopy(_OVERLAY_DOC)
        if blank is None:
            del doc["postgresql"]["auth"]["postgresPassword"]
        else:
            doc["postgresql"]["auth"]["postgresPassword"] = blank
        r = _render(doc, tmp_path, monkeypatch)
        assert r.returncode != 0, "an unset postgresql.auth.postgresPassword rendered"
        assert "postgresql.auth.postgresPassword is unset" in r.stderr, r.stderr[-300:]


def test_an_empty_application_password_refuses_even_with_a_superuser_password_set(tmp_path, monkeypatch):
    r = _render_pg(tmp_path, monkeypatch, overlay_pg=False)
    assert r.returncode != 0, "an unset postgresql.auth.password rendered"
    assert "postgresql.auth.password is unset" in r.stderr, r.stderr[-300:]


def test_the_external_postgres_password_is_required_when_the_bundled_one_is_off(tmp_path, monkeypatch):
    values = {"postgresql": {"enabled": False}, "externalPostgresql": {"host": "pg.example.invalid"}}
    r = _render_pg(tmp_path, monkeypatch, values)
    assert r.returncode != 0, "externalPostgresql.password unset still rendered"
    assert "externalPostgresql.password is unset" in r.stderr, r.stderr[-300:]
    r = _render_pg(tmp_path, monkeypatch, {**values, "externalPostgresql": {"host": "pg.example.invalid",
                                                                           "password": "an-explicit-external-pw"}})
    assert r.returncode == 0, r.stderr[-400:]


_PG_DIRECT = re.compile(r"\.Values\.(postgresql\.auth\.(password|postgresPassword)|externalPostgresql\.password)")


def test_no_template_reads_a_postgres_password_except_the_helpers():
    """Every read goes through `pgAuthPassword`, `pgSuperPassword` or `pgPassword` in _helpers.tpl,
    which carry the `required`. A new direct read would bring back a silent empty (or a default)."""
    hits = []
    for f in sorted((_REPO / _CHART / "templates").glob("*")):
        if f.name == "_helpers.tpl" or not f.is_file():
            continue
        for n, line in enumerate(f.read_text(encoding="utf-8").split("\n"), 1):
            if _PG_DIRECT.search(line) and not line.lstrip().startswith(("#", "{{/*", "*")):
                hits.append(f"{f.name}:{n}")
    assert not hits, f"a template reads a Postgres password directly, past the required: {hits}"


# ── which password each site gets (gov's P5 to P10 on #606) ───────────────────────────────────────
# Every test above asks whether a key refuses. None asked WHICH value a container receives, and
# swapping the two is the mistake that locks a deployment out of its own database. Render with two
# different, obviously-test values and compare each site.
_PG_APP = "test-app-password-AAAA1111"
_PG_SUP = "test-super-password-BBBB2222"
_PG_ENVS = {"PGPASSWORD", "POSTGRESQL_PASSWORD", "POSTGRESQL_POSTGRES_PASSWORD", "POSTGRES_PASSWORD"}


def _containers(node):
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("containers", "initContainers") and isinstance(v, list):
                yield from v
            else:
                yield from _containers(v)
    elif isinstance(node, list):
        for v in node:
            yield from _containers(v)


_PG_URIS = ("LANGGRAPH_POSTGRES_URI", "DATABASE_URL")


def _pg_sites(stdout: str) -> dict[str, str]:
    """site -> 'APP' | 'SUP' (or 'OTHER'), for every container env, the fleet secret, and the two URIs (which the secret holds)."""
    label = {_PG_APP: "APP", _PG_SUP: "SUP"}
    out: dict[str, str] = {}
    for d in yaml.safe_load_all(stdout):
        if not isinstance(d, dict):
            continue
        kind, name = d.get("kind"), d["metadata"]["name"]
        for c in _containers(d):
            for e in c.get("env") or []:
                if e.get("name") in _PG_ENVS and "value" in e:
                    out[f"{kind}/{name}/{c['name']}/{e['name']}"] = label.get(e["value"], "OTHER")
        data = d.get("stringData") or d.get("data") or {}
        if kind == "Secret" and "BPMN_POSTGRES_PASSWORD" in data:
            out[f"Secret/{name}/BPMN_POSTGRES_PASSWORD"] = label.get(data["BPMN_POSTGRES_PASSWORD"], "OTHER")
        if kind == "Secret":
            for k in _PG_URIS:
                if k in data:
                    v = data[k]
                    out[f"Secret/{name}/{k}"] = ("APP" if _PG_APP in v else "?") + ("+SUP" if _PG_SUP in v else "")
    return out


_PG_SITES_BITNAMI = {
    "StatefulSet/t-postgresql/postgresql/POSTGRESQL_PASSWORD": "APP",
    "StatefulSet/t-postgresql/postgresql/POSTGRESQL_POSTGRES_PASSWORD": "SUP",
}
_PG_SITES_POSTGRES = {
    "StatefulSet/t-postgresql/postgresql/POSTGRES_PASSWORD": "APP",
}


# The database-split and checkpoints-database hook Jobs are part of the population. The checkpoints Job
# refuses to render without Electric's role (`electric.db.enabled`), so they are on in the `role` mode only.
_JOBS_ON = {
    "grant": {},
    "role": {"databaseSplit": {"enabled": True}, "graphHost": {"checkpointsDatabase": {"enabled": True}}},
}


# Electric's superuser connection is made by the Deployment's `grant-replication` init container, or, when
# `electric.db.enabled`, by the `electric-role` Job instead (and the init container goes away).
@pytest.mark.parametrize("mode", ["grant", "role"])
@pytest.mark.parametrize("style", ["bitnami", "postgres"])
def test_each_postgres_site_gets_its_own_password_not_the_other(style, mode, tmp_path, monkeypatch):
    r = _render_pg(tmp_path, monkeypatch, {"postgresql": {"imageStyle": style,
                   "auth": {"password": _PG_APP, "postgresPassword": _PG_SUP}},
                   "electric": {"db": {"enabled": mode == "role"}},
                   **_JOBS_ON[mode]})
    assert r.returncode == 0, r.stderr[-300:]
    got = _pg_sites(r.stdout)
    # the superuser connections (Electric, its role hook, db-init) take the superuser value on the
    # bitnami image and the application value on the plain one, where there is no separate role.
    sup = "SUP" if style == "bitnami" else "APP"
    expected = dict(_PG_SITES_BITNAMI if style == "bitnami" else _PG_SITES_POSTGRES)
    expected.update({
        "Job/t-db-init/apply-schema/PGPASSWORD": sup,
        ("Job/t-electric-role/electric-role/PGPASSWORD" if mode == "role"
         else "Deployment/t-electric/grant-replication/PGPASSWORD"): sup,
        "Secret/t-secrets/BPMN_POSTGRES_PASSWORD": "APP",
        "Secret/t-secrets/LANGGRAPH_POSTGRES_URI": "APP",
        "Secret/t-secrets/DATABASE_URL": "APP",
    })
    if mode == "role":
        # the two database hook Jobs connect as the superuser, as the electric-role Job does
        expected["Job/t-checkpoints-database/checkpoints-database/PGPASSWORD"] = sup
        expected["Job/t-database-split/database-split/PGPASSWORD"] = sup
    diff = {k: (got.get(k), expected.get(k)) for k in sorted(set(got) | set(expected)) if got.get(k) != expected.get(k)}
    assert got == expected, f"differs (got, expected): {diff}; population: {sorted(got.items())}"


@pytest.mark.parametrize("style", ["bitnami", "postgres"])
def test_no_configmap_holds_a_password_bearing_postgres_address(style, tmp_path, monkeypatch):
    """The two Postgres addresses carry the password, so they sit in the Secret, never a ConfigMap."""
    r = _render_pg(tmp_path, monkeypatch, {"postgresql": {"imageStyle": style,
                   "auth": {"password": _PG_APP, "postgresPassword": _PG_SUP}}})
    assert r.returncode == 0, r.stderr[-300:]
    docs = [d for d in yaml.safe_load_all(r.stdout) if isinstance(d, dict)]
    cms = [d for d in docs if d.get("kind") == "ConfigMap"]
    assert cms, "control: ConfigMaps render"
    for d in cms:
        for k in _PG_URIS:
            assert k not in (d.get("data") or {}), f"ConfigMap/{d['metadata']['name']} holds {k}"
        for k, v in (d.get("data") or {}).items():
            assert _PG_APP not in str(v) and _PG_SUP not in str(v), f"ConfigMap/{d['metadata']['name']}/{k}"
    secret_keys = {k for d in docs if d.get("kind") == "Secret" for k in (d.get("stringData") or {})}
    assert set(_PG_URIS) <= secret_keys, "control: the Secret carries both"


# ── an external Postgres: the external keys alone are enough, an explicit `auth` pair keeps its meaning ──
_EXT_USER, _EXT_PW, _AUTH_USER = "ext-user", "test-external-password-CCCC3333", "auth-user"


def _envs(stdout: str) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for d in yaml.safe_load_all(stdout):
        if isinstance(d, dict):
            for c in _containers(d):
                out[f"{d.get('kind')}/{d['metadata']['name']}/{c['name']}"] = {
                    e["name"]: e["value"] for e in (c.get("env") or []) if "value" in e}
    return out


def _render_ext(tmp_path, monkeypatch, style, mode, auth=None, ext_pw=_EXT_PW, broker=None, database="iagent"):
    doc = copy.deepcopy(_OVERLAY_DOC)
    doc["postgresql"]["auth"].pop("password", None)
    doc["postgresql"]["auth"].pop("postgresPassword", None)
    doc["postgresql"].update({"enabled": False, "imageStyle": style})
    doc["postgresql"]["auth"].update(auth or {})
    doc["electric"] = {**doc.get("electric", {}), "enabled": mode != "off", "db": {"enabled": mode == "role"}}
    if mode == "role":  # the checkpoints Job needs Electric's role; both database hook Jobs are then rendered
        doc.setdefault("databaseSplit", {})["enabled"] = True
        doc.setdefault("graphHost", {}).setdefault("checkpointsDatabase", {})["enabled"] = True
    doc["domainBroker"] = {**doc.get("domainBroker", {}), **(broker or {})}
    doc["externalPostgresql"] = {"host": "pg.example.invalid", "username": _EXT_USER, "port": 6543, "database": database,
                                 **({"password": ext_pw} if ext_pw else {})}
    return _render(doc, tmp_path, monkeypatch)


def _ext_pairs(stdout: str) -> dict[str, tuple[str, str]]:
    """(PGUSER, PGPASSWORD) at each hook that connects with one."""
    got = {}
    for k, env in _envs(stdout).items():
        if "PGPASSWORD" in env and ("db-init" in k or "electric" in k or k.endswith(("/checkpoints-database", "/database-split"))):
            got[k] = (env["PGUSER"], env["PGPASSWORD"])
    return got


@pytest.mark.parametrize("mode", ["off", "grant", "role"])
@pytest.mark.parametrize("style", ["bitnami", "postgres"])
def test_an_external_postgres_renders_on_the_external_keys_alone(style, mode, tmp_path, monkeypatch):
    r = _render_ext(tmp_path, monkeypatch, style, mode)
    assert r.returncode == 0, r.stderr[-400:]
    got = _ext_pairs(r.stdout)
    want = {"Job/t-db-init/apply-schema": (_EXT_USER, _EXT_PW)}
    if mode == "grant":
        want["Deployment/t-electric/grant-replication"] = (_EXT_USER, _EXT_PW)
    if mode == "role":
        want["Job/t-electric-role/electric-role"] = (_EXT_USER, _EXT_PW)
        want["Job/t-checkpoints-database/checkpoints-database"] = (_EXT_USER, _EXT_PW)
        want["Job/t-database-split/database-split"] = (_EXT_USER, _EXT_PW)
    assert {k: v for k, v in got.items() if k in want} == want, sorted(got)
    assert _PG_APP not in r.stdout and _PG_SUP not in r.stdout


@pytest.mark.parametrize("mode", ["grant", "role"])
@pytest.mark.parametrize("style,auth,electric_pw", [
    ("bitnami", {"password": _PG_APP, "postgresPassword": _PG_SUP}, _PG_SUP),
    ("bitnami", {"password": _PG_APP}, _PG_APP),
    ("postgres", {"password": _PG_APP, "postgresPassword": _PG_SUP}, _PG_APP),
])
def test_an_external_postgres_with_the_auth_pair_set_renders_what_master_did(style, auth, electric_pw, mode,
                                                                            tmp_path, monkeypatch):
    """c6496fae: db-init connected as `auth.username` with `auth.password`; Electric's two hooks as `postgres`
    with `auth.postgresPassword` (bitnami style) else `auth.password`."""
    r = _render_ext(tmp_path, monkeypatch, style, mode, {**auth, "username": _AUTH_USER})
    assert r.returncode == 0, r.stderr[-400:]
    got = _ext_pairs(r.stdout)
    assert got["Job/t-db-init/apply-schema"] == (_AUTH_USER, _PG_APP)
    site = "Job/t-electric-role/electric-role" if mode == "role" else "Deployment/t-electric/grant-replication"
    assert got[site] == ("postgres", electric_pw)
    if mode == "role":  # the two database hook Jobs take the same pair as the electric-role Job
        assert got["Job/t-checkpoints-database/checkpoints-database"] == ("postgres", electric_pw)
        assert got["Job/t-database-split/database-split"] == ("postgres", electric_pw)


@pytest.mark.parametrize("style", ["bitnami", "postgres"])
@pytest.mark.parametrize("auth", [None, {"password": _PG_APP, "postgresPassword": _PG_SUP}])
def test_an_external_postgres_without_its_own_password_refuses_and_names_it(style, auth, tmp_path, monkeypatch):
    r = _render_ext(tmp_path, monkeypatch, style, "grant", auth, ext_pw="")
    assert r.returncode != 0
    assert "externalPostgresql.password is unset" in r.stderr, r.stderr[-300:]
    assert _PG_APP not in r.stderr and _PG_SUP not in r.stderr


@pytest.mark.parametrize("mode", ["grant", "role"])
@pytest.mark.parametrize("style", ["bitnami", "postgres"])
def test_an_external_postgres_with_only_the_superuser_password_set(style, mode, tmp_path, monkeypatch):
    """`postgresPassword` set, `password` unset, on an external database. The bitnami image has a `postgres`
    role and that key is its password, so Electric's hooks connect as `postgres` with it. The plain image has
    no such role, so the key does not apply and the hooks use the external pair. `db-init` has no
    `auth.password`, so it uses the external pair in both styles. No rendering splits a pair (the user from
    one source and the password from another), and the application password never appears."""
    r = _render_ext(tmp_path, monkeypatch, style, mode, {"postgresPassword": _PG_SUP})
    assert r.returncode == 0, r.stderr[-400:]
    got = _ext_pairs(r.stdout)
    site = "Job/t-electric-role/electric-role" if mode == "role" else "Deployment/t-electric/grant-replication"
    assert got["Job/t-db-init/apply-schema"] == (_EXT_USER, _EXT_PW)
    assert got[site] == (("postgres", _PG_SUP) if style == "bitnami" else (_EXT_USER, _EXT_PW))
    assert _PG_APP not in r.stdout


_EXT_BROKER_DB = "ext-db"  # not the bundled `iagent`, so a fallback to that literal shows


def _broker_pg(stdout: str) -> dict[str, str]:
    envs = {k: v for k, v in _envs(stdout).items() if k.startswith("Deployment/t-domain-broker/")}
    assert len(envs) == 1, sorted(envs)
    env = next(iter(envs.values()))
    return {k: env[k] for k in ("PG_HOST", "PG_PORT", "PG_USER", "PG_DATABASE")}


@pytest.mark.parametrize("style", ["bitnami", "postgres"])
def test_the_domain_broker_follows_an_external_postgres(style, tmp_path, monkeypatch):
    """The broker's four connection settings had literal defaults that named the bundled service and the
    `iagent` pair, so a deployment that moved to an external database kept a broker pointing at a service
    that no longer exists. They now come from the same helpers as the config map's BPMN_POSTGRES_* keys,
    and no rendered object names the bundled service."""
    # each external value differs from the bundled fallback (t-postgresql, 5432, iagent, iagent)
    r = _render_ext(tmp_path, monkeypatch, style, "grant", database=_EXT_BROKER_DB)
    assert r.returncode == 0, r.stderr[-400:]
    assert _broker_pg(r.stdout) == {"PG_HOST": "pg.example.invalid", "PG_PORT": "6543",
                                    "PG_USER": _EXT_USER, "PG_DATABASE": _EXT_BROKER_DB}
    assert not re.search(r"(?<![\w-])t-postgresql", r.stdout)  # the bundled service name, not a substring of another name


def test_an_explicit_broker_postgres_setting_still_wins_on_an_external_database(tmp_path, monkeypatch):
    # each override differs from the external value (pg.example.invalid, 6543, ext-user, ext-db) and from the
    # bundled fallback (t-postgresql, 5432, iagent, iagent)
    r = _render_ext(tmp_path, monkeypatch, "bitnami", "grant", database=_EXT_BROKER_DB,
                    broker={"pgHost": "other.example.invalid", "pgPort": 7654, "pgUser": "b-user", "pgDatabase": "b-db"})
    assert r.returncode == 0, r.stderr[-400:]
    assert _broker_pg(r.stdout) == {"PG_HOST": "other.example.invalid", "PG_PORT": "7654",
                                    "PG_USER": "b-user", "PG_DATABASE": "b-db"}


def test_the_domain_broker_on_the_bundled_postgres_keeps_its_defaults(tmp_path, monkeypatch):
    r = _render_pg(tmp_path, monkeypatch, {"postgresql": {"auth": {"password": _PG_APP, "postgresPassword": _PG_SUP}}})
    assert r.returncode == 0, r.stderr[-400:]
    assert _broker_pg(r.stdout) == {"PG_HOST": "t-postgresql", "PG_PORT": "5432",
                                    "PG_USER": "iagent", "PG_DATABASE": "iagent"}
