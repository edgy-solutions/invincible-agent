"""VERSION CENSUS — what commit is each service actually running?

WHY THIS EXISTS. On 2026-09-08, twice, "is the fix on the pod?" was answered by a person
squinting at pod age and then importing a symbol by hand. Pod age tells you nothing under
`:latest`: a pod started an hour ago may be running an image built a week ago, and a pod
started a week ago may have been running the newest image the whole time. Two rolls that day
were verified by `kubectl exec ... python -c "import ..."`, which works and is not a check
anyone will run for twelve services.

THE THREE READINGS, AND THEY ARE NOT THE SAME QUESTION:

    spec      what the Deployment ASKED for            `.spec...containers[].image`
    resolved  what the kubelet actually PULLED         `.status...imageID` (a digest)
    process   what the RUNNING CODE says it is         `IAGENT_GIT_SHA`, baked at build

Only the third can be trusted, and only because it is baked into the image at build time
rather than injected by the chart. A chart-injected tag is a claim about what was requested;
under `:latest` it is not even that. See the `ARG GIT_SHA` block in
`.github/workflows/build-containers.yml`.

A DISAGREEMENT BETWEEN THEM IS THE FINDING, not noise. Spec says a sha and the process
reports another: the pod did not restart, or an init container is serving. Spec says
`latest`: nothing is pinned and the resolved digest is the only identity there is.

USAGE

    uv run --frozen python scripts/version_census.py --namespace sandbox
    uv run --frozen python scripts/version_census.py --namespace sandbox --expect HEAD
    uv run --frozen python scripts/version_census.py -n d4-sandbox --expect origin/master

`--expect` DEFAULTS TO THE TAG THE RELEASE WAS ROLLED WITH (`global.imageTag`, read from
helm), because the default question has to be the right one. `--expect HEAD` is the WRONG
question and was asked twice in one day: you roll, commit something else, and HEAD has moved
past the fleet — the census then reports 17 STALE services against a perfectly uniform fleet
and the reader spends minutes disproving their own instrument. Pass `--expect` to override.

FOUR EXIT CODES, BECAUSE A RUN-LEVEL CODE CANNOT CARRY A PER-CLAIM VERDICT. This census makes
TWO claims — every service is at the expected sha, and no service predates the last prime —
so one code would always be speaking for one of them:

    0  every claim checked, every claim passed
    1  a claim was checked and FAILED
    2  could not look at all (no deployments, unresolvable ref)
    3  checked what it could; at least one claim is UNCHECKED

UNCHECKED is not a failure and not a pass. Failing on a missing prime mark would fail a claim
that succeeded, so the unknown lives in the exit code's VOCABULARY rather than on the
pass/fail axis — the same distinction as returning None for "could not look" instead of False
for "the answer is no".

IT SHELLS OUT TO kubectl ON PURPOSE — no in-cluster client, no kubeconfig parsing, no new
dependency. It runs from a laptop against whatever context is current, which is where the
question actually gets asked.
"""
from __future__ import annotations

import argparse
import json
import ast
import re
import subprocess
import sys
import time
import datetime as _dt
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

#: The env var the images stamp. Read from the RUNNING process, never from the pod spec.
SHA_ENV = "IAGENT_GIT_SHA"

#: Images built from this repo. A deployment whose image is not one of ours is skipped
#: rather than reported unknown — postgres and restate have their own versioning and
#: reporting them as "not current" would be noise that trains people to ignore the census.
OUR_PREFIX = "invincible-agent/"


def _kubectl(args: List[str], timeout: int = 120) -> Tuple[int, str]:
    proc = subprocess.run(
        ["kubectl", *args], capture_output=True, text=True, timeout=timeout
    )
    return proc.returncode, (proc.stdout or proc.returncode and proc.stderr or "")


def _git_sha(ref: str) -> Optional[str]:
    proc = subprocess.run(
        ["git", "rev-parse", ref], capture_output=True, text=True
    )
    return proc.stdout.strip() if proc.returncode == 0 else None


def _divergence(deployed: str, expected: str) -> str:
    """AHEAD or STALE — a sha that differs from the record is not automatically behind.

    ADDED 2026-09-11, after the census called the three NEWEST pods in the fleet STALE.
    Three engines had been rolled to master while the Helm release still recorded the
    previous tag, so they diverged from the record by being *in front of it*, and the label
    said the opposite of what was true.

    **A LABEL THAT CAN ONLY SAY "BEHIND" WILL SAY IT ABOUT EVERYTHING THAT DIFFERS**, and a
    reader acting on it would have rolled the fix backwards. The exit code is unchanged in
    either direction — divergence from the record is what this census exists to report, and
    being ahead of the record is still a lie in the record — but the OPERATOR needs to know
    which way, because the remedies are opposite.

    Ancestry from git, not string comparison: if the expected sha is an ancestor of what is
    deployed, the deployment is ahead. Unknown shas (a build from a branch nobody has, a
    shallow clone) report neither rather than guessing.
    """
    import subprocess
    if not deployed or not expected or deployed.startswith(expected[:12]):
        return ""
    def _known(sha: str) -> bool:
        return subprocess.run(["git", "cat-file", "-e", f"{sha}^{{commit}}"],
                              capture_output=True).returncode == 0
    if not (_known(deployed) and _known(expected)):
        return "DIVERGED"          # both real, ancestry unknowable here
    anc = subprocess.run(["git", "merge-base", "--is-ancestor", expected, deployed],
                         capture_output=True).returncode == 0
    if anc:
        return "AHEAD"
    rev = subprocess.run(["git", "merge-base", "--is-ancestor", deployed, expected],
                         capture_output=True).returncode == 0
    return "STALE" if rev else "DIVERGED"


def _short(sha: str) -> str:
    return sha[:12] if sha and len(sha) > 12 else (sha or "")


def _deployments(namespace: str) -> List[Dict[str, Any]]:
    rc, out = _kubectl(["-n", namespace, "get", "deploy", "-o", "json"])
    if rc != 0:
        print(f"kubectl failed: {out.strip()[:400]}", file=sys.stderr)
        raise SystemExit(2)
    return json.loads(out).get("items", [])


def _pod_for(namespace: str, deploy: str) -> Optional[str]:
    """The pod actually SERVING, resolved through endpoints where a Service exists.

    Not `deploy/<name>`, and not the newest pod: during a rollout both answer, and the one
    that answers a request is the one behind the Service. This is the same resolution used
    to verify two rolls by hand on 2026-09-08.
    """
    rc, out = _kubectl(
        ["-n", namespace, "get", "endpoints", deploy, "-o",
         "jsonpath={.subsets[0].addresses[0].targetRef.name}"]
    )
    if rc == 0 and out.strip():
        return out.strip()
    rc, out = _kubectl(
        ["-n", namespace, "get", "pods", "-l", f"app={deploy}", "-o",
         "jsonpath={.items[0].metadata.name}"]
    )
    return out.strip() or None


def _fleet_report(namespace: str, bff_deploy: str = "iagent-cortex-bff") -> Dict[str, dict]:
    """`component -> /version payload`, via the gateway's aggregator — ONE exec, not N.

    The gateway asks every service directly and returns the lot, so the fleet is read the
    way a person would read it if they could curl inside the cluster. Falls back to nothing
    (not to a lie) when the aggregator is absent, which is what an old BFF image looks like;
    the caller then drops to per-pod `printenv`.

    UNREACHABLE SERVICES COME BACK NAMED rather than missing — the aggregator does that on
    purpose, and dropping them here would undo it.
    """
    pod = _pod_for(namespace, bff_deploy)
    if not pod:
        return {}
    rc, out = _kubectl(
        ["-n", namespace, "exec", pod, "--", "python", "-c",
         "import json,urllib.request as u;"
         "print(json.dumps(json.load(u.urlopen('http://localhost:8090/fleet/version',"
         "timeout=20))))"],
        timeout=120,
    )
    if rc != 0 or not out.strip().startswith("{"):
        return {}
    try:
        doc = json.loads(out[out.index("{"):])
    except Exception:  # noqa: BLE001
        return {}
    report: Dict[str, dict] = dict(doc.get("services") or {})
    if doc.get("self"):
        report["cortex-bff"] = doc["self"]
    return report


def _rolled_image_tag(namespace: str, release: str = "iagent") -> Optional[str]:
    """The sha this helm release was actually rolled with, from `global.imageTag`.

    The authoritative answer to "what is the fleet supposed to be running", and it lives in
    the cluster rather than in anyone's working tree — so it stays correct when HEAD moves
    after a roll, which is the case that produced a 17-service false STALE report.
    """
    rc, out = _kubectl_raw(["helm", "get", "values", release, "-n", namespace, "-o", "json"])
    if rc != 0 or not out.strip().startswith("{"):
        return None
    try:
        tag = (json.loads(out[out.index("{"):]).get("global") or {}).get("imageTag") or ""
    except Exception:  # noqa: BLE001
        return None
    tag = tag.strip()
    # A 40-hex sha is a pin; ':latest' or empty is not something to hold a fleet to.
    return tag if len(tag) == 40 and all(c in "0123456789abcdef" for c in tag) else None


def _kubectl_raw(argv: List[str]) -> Tuple[int, str]:
    """Run a command verbatim (helm, not kubectl) and return (rc, stdout)."""
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=60)
        return p.returncode, p.stdout
    except Exception:  # noqa: BLE001
        return 1, ""


def _prime_run_from_graph(namespace: str, bff_deploy: str = "iagent-cortex-bff"):
    """The newest `:PrimeRun` row — epoch seconds, or None.

    THE RECORD IS WRITTEN BY THE ACT. `setup/prime_databases.py` writes this row when it
    finishes, so it is evidence rather than a claim — the same principle as reading the rolled
    tag from `helm get values` instead of from a file somebody maintains.

    It replaces reading the hook Job's completionTime, which could not work: the Job is deleted
    by its hook-delete-policy and the Pod is reaped with it, so within the hour nothing in the
    cluster remembered that a prime had happened at all.

    Returns None — never 0, never "now" — when it cannot look. A wrong timestamp here marks
    every engine as fresh, which is the one answer that must not be guessed.
    """
    pod = _pod_for(namespace, bff_deploy)
    if not pod:
        return None
    snippet = (
        "import os,json,base64,urllib.request as u;"
        "usr=os.environ.get('NEO4J_USER') or os.environ.get('NEO4J_USERNAME') or 'neo4j';"
        "tok=base64.b64encode((usr+':'+os.environ.get('NEO4J_PASSWORD','')).encode()).decode();"
        "q={'statements':[{'statement':"
        "'MATCH (p:PrimeRun) RETURN max(p.completed_at_epoch) AS t'}]};"
        "r=u.Request('http://iagent-neo4j:7474/db/neo4j/tx/commit',"
        "data=json.dumps(q).encode(),"
        "headers={'Content-Type':'application/json','Authorization':'Basic '+tok});"
        "d=json.load(u.urlopen(r,timeout=20));"
        "print(json.dumps(d['results'][0]['data'][0]['row'][0] if d.get('results') "
        "and d['results'][0]['data'] else None))"
    )
    rc, out = _kubectl(["-n", namespace, "exec", pod, "--", "python", "-c", snippet], timeout=90)
    if rc != 0:
        return None
    try:
        val = json.loads(out.strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        return None
    return float(val) if isinstance(val, (int, float)) else None


#: Where the snapshot lives. Beside the census rather than in the repo tree: it is a RECORD OF
#: WHAT WAS SEEN, not a declaration, and committing it would invite someone to edit it to make a
#: diff go away.
_VERB_SNAPSHOT = Path.home() / ".iagent" / "verb_snapshot.json"

#: The sources `_declared_verbs` actually walked on its last call, so an UNATTRIBUTED verb can
#: name the DIRECTION this census is blind in rather than reporting a number.
_WALKED_SOURCES: "list[str]" = []


def _declared_verbs(repo: Path) -> "dict[str, str]":
    """`mesh:verb -> where it is declared`, from BOTH sources. Derived, never listed.

    TWO SOURCES, AND READING ONLY THE FIRST IS THE DEFECT THIS EXISTS TO CLOSE.
    `invincible-agent-22` measured it: they diffed live `db.relationshipTypes()` against verbs
    derived from every engine's `CATALOGUE` and `finProgramBrief` came back **unaccounted** —
    not because it is undeclared, but because **a graph-host verb comes from a RATIFIED ROW in
    `policy/graphs/`, and there is nowhere in an engine catalogue for it to be.** Any derivation
    reading catalogues alone is blind to it *by construction*, and that blindness grows with
    every graph engine-lg admits.

    THIS IS AN EXCLUSION, NOT AN INCLUSION LIST, AND THE DIFFERENCE IS WHICH WAY IT FAILS. A
    hardcoded entry for graph-host verbs would make today's answer right and go silently blind on
    the third graph. Deriving from the sources means a verb from a source nobody taught this
    function about is reported **UNATTRIBUTED** — loudly, by name — rather than omitted.
    """
    out: "dict[str, str]" = {}
    walked: "list[str]" = []
    _cat = sorted((repo / "agent_fleet").glob("*/main.py"))
    _rows = sorted((repo / "policy" / "graphs").glob("*.yaml"))
    walked.append(f"engine catalogues (agent_fleet/*/main.py, {len(_cat)} file(s))")
    walked.append(f"ratified graph rows (policy/graphs/*.yaml, {len(_rows)} file(s))")
    walked.append("registration call sites (agent_fleet/** + src/iagent/**, alias-resolved)")
    _WALKED_SOURCES.clear()
    _WALKED_SOURCES.extend(walked)
    for pyf in _cat:
        try:
            text = pyf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for m in re.finditer(r'"verb"\s*:\s*"(mesh:[A-Za-z_][A-Za-z0-9_]*)"', text):
            out.setdefault(m.group(1), f"catalogue: {pyf.parent.name}")

    # THIRD SOURCE: THE REGISTRATION CALL SITES, via the SHARED SCANNER.
    #
    # The inline AST walk that used to live here was the census's own second implementation of
    # "who registers what" - and the exclusion seal had a THIRD, as a regex, and the two
    # disagreed. `iagent_pure.registration_sites` is now the one derivation both read.
    #
    # WHY IT IS NOT A REGEX: matching `"verb": "mesh:X"` and not the keyword form
    # `verb="mesh:X"` hid THIRTEEN live verbs, one of them in a file this function already
    # walked. Matching the helper by NAME and not by ALIAS hid the gateway's two entirely.
    sys.path.insert(0, str(repo / "src"))
    try:
        from iagent_pure.registration_sites import registered_verbs as _registered
    except Exception:  # noqa: BLE001 - a census must report, never fail to run
        _registered = None
    _reg = None
    if _registered is not None:
        # the shared REGISTRY: literal sites plus the named per-file resolved tables
        try:
            _reg = _registered(repo)
        except Exception as _e:  # noqa: BLE001 - report the blindness, never fail to run
            walked.append(f"registration registry UNREADABLE ({type(_e).__name__}): blind to it")
            _WALKED_SOURCES.clear()
            _WALKED_SOURCES.extend(walked)
            _reg = None
    if _reg is not None:
        for _v, _where in _reg.verbs.items():
            out.setdefault(_v, "registration: " + _where)
        if _reg.unresolved_without_resolver:
            walked.append("registration files with a computed verb and NO resolver (blind): "
                          + ", ".join(_reg.unresolved_without_resolver))
            _WALKED_SOURCES.clear()
            _WALKED_SOURCES.extend(walked)

    # FOURTH SOURCE: THE PRIMED ONTOLOGIES. A structural relation - subClassOf, hasPart,
    # rendersAs - is declared in a TTL and REGISTERED BY NOBODY, so every call-site source
    # above is blind to it by construction. The census's own rule says these belong in a
    # declaration source; the TTL is that source.
    _ttl = sorted((repo / "setup" / "ontologies").glob("*.ttl"))
    walked.append(f"primed ontologies (setup/ontologies/*.ttl, {len(_ttl)} file(s))")
    _WALKED_SOURCES.clear()
    _WALKED_SOURCES.extend(walked)
    for ttl in _ttl:
        try:
            text = ttl.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for m in re.finditer(r"[\s;,(]mesh:([A-Za-z_][A-Za-z0-9_]*)", text):
            out.setdefault("mesh:" + m.group(1), "ontology: " + ttl.name)
            out.setdefault(m.group(1), "ontology: " + ttl.name)

    return out


def _live_relationship_types(namespace: str) -> "Optional[list[str]]":
    """Every relationship type in the graph, or None if it could not be read."""
    pod = _pod_for(namespace, "iagent-cortex-bff")
    if not pod:
        return None
    snippet = (
        "import os,json,base64,urllib.request as u;"
        "usr=os.environ.get('NEO4J_USER') or os.environ.get('NEO4J_USERNAME') or 'neo4j';"
        "tok=base64.b64encode((usr+':'+os.environ.get('NEO4J_PASSWORD','')).encode()).decode();"
        "q={'statements':[{'statement':'CALL db.relationshipTypes()'}]};"
        "r=u.Request('http://iagent-neo4j:7474/db/neo4j/tx/commit',"
        "data=json.dumps(q).encode(),"
        "headers={'Content-Type':'application/json','Authorization':'Basic '+tok});"
        "d=json.load(u.urlopen(r,timeout=20));"
        "print(json.dumps([x['row'][0] for x in d['results'][0]['data']]))"
    )
    rc, out = _kubectl(["-n", namespace, "exec", pod, "--", "python", "-c", snippet], timeout=90)
    if rc != 0:
        return None
    try:
        return json.loads(out.strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        return None


#: The live verb registry: every predicate edge between two ontology classes that carries a verb
#: IRI. The same query that measured 202 / 57 / 147 by hand on 2026-10-24 (report §2a).
_VERB_REGISTRY_CYPHER = (
    "MATCH (:OntologyClass)-[r]->(:OntologyClass) WHERE r.iri IS NOT NULL "
    "RETURN count(r) AS verb_edges, count(DISTINCT r.iri) AS verbs, "
    "count(DISTINCT r.provider) AS providers, collect(DISTINCT r.iri) AS iris"
)


def _live_verb_registry(namespace: str) -> "Optional[dict]":
    """`{verb_edges, verbs, providers, iris}` from the live graph, or None if it could not be read."""
    pod = _pod_for(namespace, "iagent-cortex-bff")
    if not pod:
        return None
    snippet = (
        "import os,json,base64,urllib.request as u;"
        "usr=os.environ.get('NEO4J_USER') or os.environ.get('NEO4J_USERNAME') or 'neo4j';"
        "tok=base64.b64encode((usr+':'+os.environ.get('NEO4J_PASSWORD','')).encode()).decode();"
        f"q={{'statements':[{{'statement':{_VERB_REGISTRY_CYPHER!r}}}]}};"
        "r=u.Request('http://iagent-neo4j:7474/db/neo4j/tx/commit',"
        "data=json.dumps(q).encode(),"
        "headers={'Content-Type':'application/json','Authorization':'Basic '+tok});"
        "d=json.load(u.urlopen(r,timeout=20));"
        "row=d['results'][0]['data'][0]['row'];"
        "print(json.dumps(dict(zip(['verb_edges','verbs','providers','iris'],row))))"
    )
    rc, out = _kubectl(["-n", namespace, "exec", pod, "--", "python", "-c", snippet], timeout=90)
    if rc != 0:
        return None
    try:
        val = json.loads(out.strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        return None
    return val if isinstance(val, dict) else None


def verb_health(live: "Optional[dict]", declared: "dict[str, str]") -> int:
    """The verb HEALTH check (architect ruling 2026-10-24, report §2b): print the live verb-edge,
    verb and provider counts; FAIL on zero, and FAIL on any verb an engine DECLARES that no edge
    carries.

    WHY A HEALTH CHECK AND NOT A HOOK ORDER. Rev 216's prime failed and helm skipped the hooks after
    it, reregister among them. Whatever the cause, the outcome is the same: engines with no verbs,
    and a fleet that answers from the cold-start fallback. This measures the outcome.

    "Declared" is the engine catalogues and the registration call sites only: a verb an ENGINE says
    it registers. The primed ontologies' structural relations are registered by nobody, so they are
    not owed an edge. Returns 0 (healthy), 1 (zero, or a declared verb missing) or 3 (could not
    look: UNCHECKED, never a pass).
    """
    if live is None:
        print("\nVERB HEALTH: UNCHECKED - the live verb registry could not be read.")
        return 3
    edges, verbs, providers = (int(live.get(k) or 0) for k in ("verb_edges", "verbs", "providers"))
    print(f"\nVERB HEALTH: {edges} verb edge(s), {verbs} distinct verb(s), {providers} provider(s).")
    rc = 0
    if not (edges and verbs and providers):
        print("       FAILED: a zero count. Engines hold no verbs, so every question falls back to "
              "the cold-start ontology. Re-run the engine-reregister step; do not ship on this.")
        rc = 1
    live_iris = set(live.get("iris") or [])
    owed = {v: src for v, src in declared.items()
            if v.startswith("mesh:") and src.startswith(("catalogue:", "registration:"))}
    missing = sorted(v for v in owed if v not in live_iris)
    if missing:
        print(f"       FAILED: {len(missing)} declared verb(s) carried by no live edge:")
        for v in missing:
            print(f"           {v}   <- {owed[v]}")
        rc = 1
    elif rc == 0:
        print(f"       every one of the {len(owed)} declared verb(s) is registered.")
    return rc


def report_verb_delta(namespace: str, repo: Path) -> int:
    """Name what the verb set gained or lost since the last run, and attribute each addition.

    **A COUNT THAT MOVED AND CANNOT BE ATTRIBUTED IS THE NO-OP-PIN FINDING IN A NEW COSTUME.**
    `db.relationshipTypes()` went 63 -> 64 and nobody could say which verb the 64th was, which
    is a fact nobody can act on. So this reports BY NAME and says where each new verb was
    declared.

    Returns 0 (nothing new, or everything attributed), 2 (could not look), or 3 (an addition
    this function cannot attribute — a source it does not know how to read).
    """
    live = _live_relationship_types(namespace)
    if live is None:
        print("VERBS: could not read db.relationshipTypes() — NOT a clean sweep, a blind one.")
        return 2
    live_set = sorted(set(live))

    previous: "Optional[list[str]]" = None
    try:
        previous = json.loads(_VERB_SNAPSHOT.read_text(encoding="utf-8")).get("types")
    except Exception:  # noqa: BLE001
        previous = None

    declared = _declared_verbs(repo)
    print(f"\nVERBS: {len(live_set)} relationship type(s) live.")

    if previous is None:
        print("       No previous snapshot — this run establishes the baseline. A first run "
              "cannot report a delta and must not pretend to.")
    else:
        added = [t for t in live_set if t not in set(previous)]
        removed = [t for t in previous if t not in set(live_set)]
        if not added and not removed:
            print("       unchanged since the last snapshot.")
        for t in removed:
            print(f"       REMOVED  {t}")
        unattributed = []
        for t in added:
            src = declared.get(t) or declared.get(f"mesh:{t}")
            if src:
                print(f"       ADDED    {t}   <- {src}")
            else:
                print(f"       ADDED    {t}   <- UNATTRIBUTED")
                unattributed.append(t)
        if unattributed:
            # NAME THE DIRECTION, NOT THE COUNT. "+1, unattributed" reads as a limitation of
            # COUNTING and never as a source the census cannot see — and it degrades: seen
            # twice it looks like arithmetic. An instrument reporting its own gap as a small
            # number is the most expensive way to report a gap, because it looks like
            # PRECISION. Same shape as the abstention diagnostic that printed `source` where
            # `domains` belonged. Listing what WAS walked makes the omission legible: a reader
            # can see that their source is not on the list.
            print(
                f"\n       {len(unattributed)} addition(s) matched NO declaration in any "
                f"source this census walks: {', '.join(unattributed)}."
            )
            for src in _WALKED_SOURCES:
                print(f"           walked: {src}")
            print(
                "       If a verb above is real and declared somewhere else, THIS CENSUS IS "
                "BLIND IN THAT DIRECTION and the list above is what it can see. Structural "
                "edges (HAS_PART, INSTANCE_OF) belong here; a camelCase verb does not."
            )

    # -- STANDING STATE, PRINTED EVERY RUN --------------------------------------------
    #
    # EVERYTHING ABOVE IS A DELTA, AND A DELTA ANNOUNCES A GAP EXACTLY ONCE.
    # `PARAMETERISED_BY` was reported as an unattributed ADDITION on the roll that introduced
    # it and was never mentioned again - the next run said "unchanged since the last snapshot"
    # and printed nothing, because the gap had stopped being NEWS while remaining entirely
    # TRUE.
    #
    # An instrument that reports only change cannot report a standing condition, and the
    # condition it stops reporting is the one that has been true longest. So the undeclared
    # set is printed as STATE: every run, whether or not it moved.
    #
    # IT DOES NOT CHANGE THE EXIT CODE. A NEW undeclared verb is news and still exits 3; a
    # standing one is a fact about today that a reader should see without it re-alarming every
    # run. Collapsing those makes a census cry wolf until someone stops reading it.
    undeclared = sorted(
        t for t in live_set
        if not (declared.get(t) or declared.get("mesh:" + t))
    )
    if undeclared:
        print("")
        print(f"       UNDECLARED: {len(undeclared)} live relationship type(s) match no "
              f"declaration in any source this census walks.")
        for t in undeclared:
            print(f"           {t}")
        # NAME THE WALK BESIDE THE FINDING, and name its SCOPE. `invincible-agent-28`
        # measured the cost of not doing it: their write census walked THIS REPO and would
        # have concluded "five edge types have no writer" when the writer is one repo over,
        # in doc-tools' ingest. A CENSUS ANSWERS ABOUT WHAT IT WALKED, and the sentence it
        # produces does not say so unless you make it. The addition branch above already
        # lists the sources; the STATE branch said "any source this census walks" and left
        # the reader to guess which, which is the same omission one line smaller.
        for src in _WALKED_SOURCES:
            print(f"           walked: {src}")
        print(f"           walked: THIS REPOSITORY ONLY ({repo.name}) - an edge type "
              f"written by another repo's ingest is reported here as claimed by nobody.")
        print("       This is STATE, not news - printed every run, and it does NOT change the "
              "exit code. A type here is either structural (and belongs in a declaration "
              "source the census walks), declared somewhere this census cannot see, or "
              "written by a repo outside the walk above.")
    else:
        print("")
        print("       UNDECLARED: none - every live relationship type is attributable.")

    _VERB_SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
    _VERB_SNAPSHOT.write_text(
        json.dumps({"types": live_set, "at": time.time()}, indent=2), encoding="utf-8")
    if previous is not None and any(
        not (declared.get(t) or declared.get(f"mesh:{t}"))
        for t in live_set if t not in set(previous)
    ):
        return 3
    return 0


#: The roster snapshot, beside the verb one and for the same reason: it is a RECORD OF WHAT WAS
#: SEEN, not a declaration. Committing it would invite someone to edit it to make a diff go away.
_ROSTER_SNAPSHOT = Path.home() / ".iagent" / "roster_snapshot.json"


def _report_roster(present: "list[str]") -> int:
    """Compare the PRESENT deployment set against the last census's set. Name disappearances.

    WHY THIS EXISTS, measured 2026-09-12. A roll deleted the `engine-lg` deployment — the fleet
    went 17 services to 16 — and this census printed::

        OK: all 16 service(s) at 5fb7ae4...

    **True of all sixteen, and CLEANER than the run before it.** The population shrank and the
    report improved. That is the worst instrument shape there is: an instrument whose reading
    gets better as its subject gets worse, because the missing thing left the denominator with it.

    AND THE VERB COUNT COULD NOT SAVE IT. Registration PERSISTS in the graph, so `65 relationship
    types, unchanged since the last snapshot` was also true — with a host gone. A question routing
    to `finProgramBrief` still resolves, still picks a verb, and fails at DISPATCH: the furthest
    possible point from the cause, with a clean census standing behind it.

    THE SAME EXCLUSION-NOT-INCLUSION RULE THE VERB SNAPSHOT ALREADY FOLLOWS, APPLIED TO THE
    ROSTER. A hardcoded expected-fleet list would make today's answer right and go blind the next
    time an engine is legitimately added. Comparing against WHAT WAS SEEN LAST TIME means a
    disappearance is reported **by name**, and a first run says it cannot report a delta rather
    than pretending the current set is the expected one.

    A DISAPPEARANCE IS NOT AUTOMATICALLY A DEFECT and this does not claim it is: a deployment can
    be retired on purpose. It returns 3 — *look at this* — never 1, because the census cannot tell
    a retirement from a regression and must not pretend to. What it CAN do is refuse to let the
    change pass unmentioned.
    """
    present_set = sorted(set(present))
    previous: "Optional[list[str]]" = None
    try:
        previous = json.loads(_ROSTER_SNAPSHOT.read_text(encoding="utf-8")).get("deployments")
    except Exception:  # noqa: BLE001
        previous = None

    rc = 0
    print(f"\nROSTER: {len(present_set)} deployment(s) present.")
    if previous is None:
        print("        No previous snapshot — this run establishes the baseline. A first run "
              "cannot report a delta and must not pretend to.")
    else:
        gone = [d for d in previous if d not in set(present_set)]
        new = [d for d in present_set if d not in set(previous)]
        if not gone and not new:
            print("        unchanged since the last snapshot.")
        for d in new:
            print(f"        APPEARED    {d}")
        for d in gone:
            print(f"        DISAPPEARED {d}")
        if gone:
            rc = 3
            print(
                f"\n        {len(gone)} deployment(s) present at the last census are GONE: "
                f"{', '.join(gone)}."
            )
            print(
                "        A retirement and a regression look identical from here, so this is a "
                "LOOK-AT-THIS and not a verdict. What it is not is silent: without it the fleet "
                "shrinks and the report reads 'OK: all N', which is true of the N that remain."
            )
            print(
                "        If the deployment was meant to go, the roster snapshot updates itself "
                "on this run and the next census is quiet. If it was NOT meant to go, check "
                "whether its `enabled` lived in a tracked values file or only in a --set: a "
                "--set survives exactly one release and `upgrade-sandbox.sh` refuses "
                "--reuse-values on purpose."
            )
            print(
                "        NOTE THE VERB COUNT CANNOT CORROBORATE THIS. Registration persists in "
                "the graph after its host is gone, so verbs read 'unchanged' while a verb has "
                "no process to answer it."
            )

    _ROSTER_SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
    _ROSTER_SNAPSHOT.write_text(
        json.dumps({"deployments": present_set, "at": time.time()}, indent=2), encoding="utf-8")
    return rc


def _last_prime_completion(namespace: str) -> Optional[float]:
    """Epoch seconds at which the most recent prime-substrate hook COMPLETED, or None.

    RULED 2026-09-11 — registration-forces-restart is an INVARIANT, not a side-effect of the
    weight-20 hook. An invariant that exists only because a hook happens to restart deployments
    is one hook edit away from not existing, and its absence has no symptom: every engine keeps
    reporting healthy while the router answers from the ontology it loaded before the prime.

    MEASURED 2026-09-10. engine-o did not restart across a prime and /resolve answered
    MaintenanceWorkOrderRecord at 0.78 with no planning class in the candidate pool, CONFIDENTLY,
    while the census reported every service current. After the restart: idp#Portfolio at 0.95.
    The census could not see the difference, because a sha is not a statement about WHEN the
    process started reading the substrate.
    """
    rc, out = _kubectl([
        "-n", namespace, "get", "job", "-l", "app.kubernetes.io/component=prime-substrate",
        "-o", "jsonpath={range .items[*]}{.status.completionTime}{\"\n\"}{end}",
    ], timeout=60)
    if rc != 0:
        return None
    best = None
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            t = _dt.datetime.strptime(line, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=_dt.timezone.utc).timestamp()
        except ValueError:
            continue
        best = t if best is None else max(best, t)
    return best


def _process_sha(namespace: str, pod: str) -> Optional[str]:
    """Ask the RUNNING process, via its own environment.

    `printenv` rather than `kubectl get pod -o jsonpath` on the env block: the pod spec
    reports what was CONFIGURED, and the whole point of this column is to read what the
    process actually has. An image built before the stamp existed reports nothing, which is
    honest and is exactly what a stale pod looks like.
    """
    rc, out = _kubectl(["-n", namespace, "exec", pod, "--", "printenv", SHA_ENV], timeout=60)
    val = (out or "").strip()
    return val if rc == 0 and val and val != "unknown" else None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("-n", "--namespace", default="sandbox")
    ap.add_argument(
        "--expect",
        help="git ref every service must match (e.g. HEAD, origin/master, a sha). "
             "Exit 1 on any disagreement.",
    )
    ap.add_argument(
        "--repo", action="append", metavar="NAME=PATH",
        help="another repository a service reports itself from, e.g. "
             "cortex-ui=../cortex-ui. Its services are compared to THAT repo's head. "
             "A repo with no path given is reported but never judged — holding a "
             "separately-rolled frontend to this repo's sha would call a correct deploy "
             "stale.",
    )
    ap.add_argument(
        "--skip-exec", action="store_true",
        help="spec and resolved digest only — no exec into pods. Faster, and the honest "
             "choice where exec is not permitted; the process column reads 'n/a' rather "
             "than being silently omitted.",
    )
    args = ap.parse_args()

    # ── THE DEFAULT QUESTION IS THE RIGHT ONE. RULED 2026-09-11 ────────────
    #
    # `--expect HEAD` is the wrong question and it was asked twice in one day. You roll, then
    # commit something else, and HEAD has moved past the sha the fleet is running — the census
    # correctly reports 17 STALE services against a fleet that is perfectly uniform, and the
    # reader spends minutes proving their own instrument wrong.
    #
    # THE CLUSTER ALREADY KNOWS WHAT WAS ROLLED. `helm get values` carries `global.imageTag`,
    # which is the sha helm actually deployed — authoritative, needs no state file to go stale,
    # and correct from any checkout at any commit. So that is the DEFAULT, and `--expect` is
    # the override for "hold the fleet to this instead".
    #
    # The alternative considered and rejected: the roll script writing its sha to a file. That
    # is a second source of truth about the same fact, which is the shape that drifts.
    expected = None
    if args.expect:
        expected = _git_sha(args.expect)
        if not expected:
            print(f"cannot resolve git ref {args.expect!r}", file=sys.stderr)
            return 2
    else:
        rolled = _rolled_image_tag(args.namespace)
        if rolled:
            expected = rolled
            args.expect = rolled
            print(f"(expecting {_short(rolled)} — the tag this release was rolled with; "
                  f"pass --expect to override)")

    # ── ONE CALL FIRST ─────────────────────────────────────────────────────
    # Thirteen execs is a command nobody runs. The aggregator turns it into one, and the
    # per-pod path below stays as the fallback for a fleet whose BFF predates it.
    fleet = {} if args.skip_exec else _fleet_report(args.namespace)
    if fleet:
        print(f"(read {len(fleet)} service report(s) via the gateway aggregator)")

    # EACH SERVICE AGAINST ITS OWN REPO'S HEAD. The frontend is a separate repository with
    # its own roll; holding it to this repo's sha would report a correct deploy as stale.
    # A repo we were given no path for is reported, never judged.
    repo_head: Dict[str, Optional[str]] = {"invincible-agent": expected}
    for spec in (args.repo or []):
        if "=" not in spec:
            print(f"--repo needs name=path, got {spec!r}", file=sys.stderr)
            return 2
        rname, rpath = spec.split("=", 1)
        proc = subprocess.run(
            ["git", "-C", rpath, "rev-parse", args.expect or "HEAD"],
            capture_output=True, text=True,
        )
        repo_head[rname] = proc.stdout.strip() or None

    rows: List[Tuple[str, str, str, str]] = []
    for item in _deployments(args.namespace):
        name = item["metadata"]["name"]
        containers = item["spec"]["template"]["spec"]["containers"]
        image = containers[0].get("image", "")
        if OUR_PREFIX not in image:
            continue
        spec_tag = image.rsplit(":", 1)[-1] if ":" in image else "?"
        # AN EXACT JOIN, NOT A SUFFIX GUESS. The first live census showed six services with
        # no sha while every one of them was reporting correctly: the heuristic matched
        # `iagent-engine-a` to the key "a" by luck and failed to match `iagent-engine-o` to
        # "ontology" at all. Worse than the misses, a suffix rule can MATCH THE WRONG
        # SERVICE and report one pod's sha under another's name, which reads as a
        # successful census.
        #
        # The aggregator now keys by the component each service reports for ITSELF
        # (`engine-o`), and a deployment is `iagent-` plus that. Exact, and a service whose
        # name does not follow the convention is MISSED VISIBLY rather than mismatched.
        _key = name[len("iagent-"):] if name.startswith("iagent-") else name
        report = fleet.get(_key)
        proc = (report or {}).get("git_sha")
        # THE STATE, NOT JUST THE SHA. `no_endpoint` (not rolled yet), `unstamped` (rolled,
        # built before the stamp), `unreachable` (down) and `error` all arrive with a null
        # sha and have DIFFERENT REPAIRS. Reporting one dash for all four is the collapse
        # cortex-ui-60's header made the same night, on the same data.
        state = (report or {}).get("state") or ""
        pod = None
        if proc is None and not args.skip_exec and not fleet:
            pod = _pod_for(args.namespace, name)
            proc = _process_sha(args.namespace, pod) if pod else None
        _shown = proc or {
            "no_endpoint": "not-rolled",
            "unstamped": "unstamped",
            "unreachable": "DOWN",
            "error": "error",
        }.get(state, "n/a" if args.skip_exec else "-")
        rows.append((name, spec_tag, _shown,
                     (report or {}).get("repo") or "invincible-agent",
                     (report or {}).get("uptime_s")))

    if not rows:
        print(f"no {OUR_PREFIX} deployments in namespace {args.namespace!r}")
        return 2

    w = max(len(r[0]) for r in rows)
    print(f"{'DEPLOYMENT':<{w}}  {'SPEC TAG':<14}  {'PROCESS SHA':<14}  {'SINCE PRIME':<12}  VERDICT")
    print("-" * (w + 64))

    # REGISTRATION RECENCY, BESIDE THE SHA. A sha says WHAT is running and nothing about
    # WHEN that process last read the substrate — different facts. An engine whose process
    # predates the last prime runs the right code against an ontology it has not re-read,
    # which is the engine-o defect: /resolve answered from the maintenance ontology at 0.78,
    # CONFIDENTLY, while a sha-only census reported every service current.
    # THE GRAPH FIRST, THE REAPED JOB AS A FALLBACK. The PrimeRun row is written BY the
    # prime when it finishes, so it survives the hook-delete-policy that removes the Job
    # and the Pod. The Job read stays only for clusters primed before that row existed —
    # it answers for about an hour and then cannot.
    _primed_at = _prime_run_from_graph(args.namespace)
    _prime_src = "PrimeRun row"
    if _primed_at is None:
        _primed_at = _last_prime_completion(args.namespace)
        _prime_src = "hook Job (legacy; reaped within the hour)"
    _now = _dt.datetime.now(_dt.timezone.utc).timestamp()
    if _primed_at is None:
        print("  (no prime-substrate completion found — registration recency NOT checked)")
    stale_reg: List[str] = []
    bad: List[str] = []
    for name, spec_tag, proc, repo, uptime in sorted(rows):
        # "-" IS HONEST ABSENCE, NOT A PASS. A service that reports no uptime cannot be
        # placed against the prime, and calling that fresh is the vacuous green this
        # column exists to prevent.
        # TWO DIFFERENT UNKNOWNS, TWO DIFFERENT MARKS. Collapsing them into one glyph
        # loses which instrument failed: `no-prime` means WE cannot place anything (no
        # prime timestamp exists), `no-uptime` means THIS service did not answer with one.
        # invincible-agent-91's rule, from a seal that returns None for "could not look"
        # and False for "the graph says no" — collapsing those is how a probe reports a
        # finding when it simply could not look.
        if _primed_at is None:
            reg = "no-prime"
        elif uptime is None:
            reg = "no-uptime"
        else:
            started = _now - float(uptime)
            reg = "restarted" if started >= _primed_at else "BEFORE PRIME"
            if reg == "BEFORE PRIME":
                stale_reg.append(name)
        verdict = ""
        want = repo_head.get(repo)
        if want is None and repo != "invincible-agent":
            # REPORTED, NOT JUDGED. Pass `--repo <name>=<path>` to hold it to a head.
            print(f"{name:<{w}}  {spec_tag:<14}  {_short(proc):<14}  "
                  f"(repo {repo}, no head given)")
            continue
        expected = want or expected
        if expected:
            # THE PROCESS IS AUTHORITATIVE. A matching spec tag with a stale process is
            # still stale — that is the case this census exists to catch.
            if proc not in ("-", "n/a"):
                ok = proc.startswith(expected[:12]) or expected.startswith(proc[:12])
                verdict = "current" if ok else (
                    f"{_divergence(proc, expected) or 'STALE'} of record "
                    f"({_short(expected)})")
                if not ok:
                    bad.append(name)
            elif spec_tag not in ("latest", "?"):
                ok = expected.startswith(spec_tag[:12]) or spec_tag.startswith(expected[:12])
                verdict = "current (by tag)" if ok else (
                    f"{_divergence(spec_tag, expected) or 'STALE'} of record "
                    f"({_short(expected)}, by tag)")
                if not ok:
                    bad.append(name)
            else:
                # UNKNOWABLE IS NOT CURRENT. `:latest` with no stamp cannot be placed, and
                # reporting it as passing is how a census becomes decoration.
                verdict = "UNKNOWN (no stamp, unpinned tag)"
                bad.append(name)
        print(f"{name:<{w}}  {spec_tag:<14}  {_short(proc):<14}  {reg:<12}  {verdict}")

    unpinned = [r[0] for r in rows if r[1] == "latest"]
    if unpinned:
        print(
            f"\n{len(unpinned)} of {len(rows)} on ':latest' — the spec tag identifies "
            f"nothing. Pin with `--set global.imageTag=$(git rev-parse HEAD)`."
        )
    # THE VERB DELTA RUNS BEFORE THE SHA VERDICT RETURNS, so it is reported even on a FAILED
    # census. A fleet at the wrong sha is exactly when you most want to know which verbs moved,
    # and folding this after an early `return 1` would make the report available only when
    # nothing was wrong.
    verb_rc = report_verb_delta(args.namespace, Path(__file__).resolve().parents[1])
    health_rc = verb_health(_live_verb_registry(args.namespace),
                            _declared_verbs(Path(__file__).resolve().parents[1]))

    # THE ROSTER DELTA RUNS HERE FOR THE SAME REASON, and it is the one that catches a
    # fleet that got SMALLER. `OK: all N` is true of the N that remain, so a
    # disappearance has to be named against the last census's set rather than inferred
    # from a count that shrank with it.
    roster_rc = _report_roster([r[0] for r in rows])

    # LANES, as STATE. The roster above answers "what is deployed"; this answers "who has work
    # they have not picked up", which went unprinted all week and cost two days on the brief and
    # the safety walk. It never changes the exit code — a lane being behind is a scheduling fact,
    # and a census that failed on it would be turned off.
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from _lane_census import report_lanes

        report_lanes(Path(__file__).resolve().parents[1])
    except Exception as exc:  # noqa: BLE001 — reporting must not take the census down
        print(f"\nLANES: unavailable ({type(exc).__name__}) — NOT a claim that lanes are current.")

    if expected and bad:
        print(f"\nFAILED: {len(bad)} service(s) not at {args.expect} ({_short(expected)}): "
              f"{', '.join(sorted(bad))}")
        return 1
    if health_rc == 1:
        print("\nFAILED: verb health (above) - the fleet's verb registry is empty or short.")
        return 1
    if expected:
        print(f"\nOK: all {len(rows)} service(s) at {args.expect} ({_short(expected)}).")
    if roster_rc == 3:
        print("\nNOTE: exit 3 — sha checked and PASSED; the DEPLOYMENT SET changed since the "
              "last census. A service that was present and is now gone appears in NO "
              "per-service verdict above: every remaining service can be current while the "
              "fleet is a host short.")
        return 3
    if verb_rc == 3:
        print("\nNOTE: exit 3 — sha checked and PASSED; a verb addition could not be "
              "attributed to any declaration this census reads.")
        return 3
    if health_rc == 3:
        print("\nNOTE: exit 3 — sha checked and PASSED; verb health UNCHECKED (the live verb "
              "registry could not be read). Not a claim that the engines hold their verbs.")
        return 3

    # THREE OUTCOMES, BECAUSE THERE ARE THREE. invincible-agent-91's resolution, and the
    # reasoning is that a run-level exit code cannot carry a PER-CLAIM verdict. This census
    # makes TWO claims — every service is at the expected sha, and no service predates the last
    # prime — so one exit code means one of them is always being spoken for.
    #
    # FAILING ON A MISSING PRIME MARK WOULD FAIL A CLAIM THAT SUCCEEDED. The unknown belongs in
    # the exit code's VOCABULARY, not on the pass/fail axis — the same distinction as returning
    # None for "could not look" rather than False for "the answer is no", one level up.
    #
    #   0  every claim checked, every claim passed
    #   1  a claim was checked and FAILED
    #   2  could not look at all (no deployments, unresolvable ref)
    #   3  checked what it could; at least one claim is UNCHECKED
    if _primed_at is None:
        print("NOTE: exit 3 — sha checked; registration recency UNCHECKED (no prime-substrate "
              "completion found). The table is PARTIAL, and a reader taking 0 from it would be "
              "taking a pass on a claim nobody made.")
        return 3

    # THE SECOND CLAIM WAS BEING COLLECTED AND THROWN AWAY. Found 2026-09-12, on the first
    # uniform roll this census was built for: `stale_reg` was populated at the row loop and
    # referenced NOWHERE ELSE, so `BEFORE PRIME` printed in a column and reached no exit code.
    # A dead variable is a guard that cannot fire, and this one sat inside the instrument whose
    # whole purpose is to notice that elsewhere.
    #
    # IT IS 3 AND NOT 1, AND THE REASON IS THE POPULATION. The engine-reregister hook restarts
    # only the engines that REGISTER — ten of them. `engine-o` and `cortex-bff` are not on that
    # list and are not meant to be: they read the graph rather than registering into it, and
    # engine-o's resolver cache carries a 30s TTL precisely so it does not need a restart to see
    # a new provider. So a service predating the prime is a FAILURE for a registering engine and
    # ROUTINE for those two, and this census cannot tell which it is looking at.
    #
    # Reporting it as a failure would cry wolf on every clean roll. Reporting nothing is what it
    # did. Naming them and exiting 3 says the true thing: the claim was looked at, and for these
    # services it could not be settled here.
    if stale_reg:
        print("")
        print(
            f"NOTE: exit 3 — sha checked and PASSED; registration recency UNSETTLED for "
            f"{len(stale_reg)} service(s): {', '.join(sorted(stale_reg))}."
        )
        print(
            "      Each started BEFORE the last prime completed. That is a DEFECT for an "
            "engine that registers at startup and ROUTINE for one that does not — and this "
            "census cannot tell them apart."
        )
        print(
            "      Check against the engine-reregister hook's own list: a name on it that "
            "appears here did not get its restart."
        )
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
