"""The sandbox roll lock refuses a second lane's roll, and every roll script takes it first.

Ruled 2026-10-24 (the architect): before any helm upgrade on the sandbox the roller creates
ConfigMap sandbox/roll-lock {lane, started, expected_end}; every roll script refuses to start
while it exists and is younger than 90 minutes; the roller deletes it when the gates pass.
Amended the same day: stale = max(90 min, the declared expected_end). The
occasion was iagent rev 216: doc-tools rolled inside iagent's prime, and prime's ingests run in the
doc-tools code location, so the roll killed one.

These arms RUN scripts/roll-lock.sh against a stub kubectl that keeps the ConfigMap in a temp
directory. The bash a bare subprocess gets on this box cannot `set -o pipefail` (see
test_helm_timeout_guard_reads_the_resolved_value.py), so Git for Windows' bash is named
explicitly there; elsewhere `bash` on PATH is used.

Run: uv run --frozen pytest tests/test_roll_lock.py -v
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "scripts" / "roll-lock.sh"
UPGRADE = ROOT / "scripts" / "upgrade-sandbox.sh"
LITANY = ROOT / "scripts" / "roll-litany.sh"


def _bash() -> str | None:
    if sys.platform == "win32":
        for p in (r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files\Git\usr\bin\bash.exe"):
            if Path(p).is_file():
                return p
        return None
    return shutil.which("bash")


BASH = _bash()
needs_bash = pytest.mark.skipif(BASH is None, reason="no bash that can run the script")

# A kubectl that understands exactly the five calls roll-lock.sh makes, and logs every call.
# `patch` honours the JSON patch `test` op on /data/lane the way the API server does: a mismatch
# rejects the whole patch. STUB_TAKEOVER=<lane> makes another lane take the lock over between the
# script's read and its patch -- the race renew's compare-and-set exists for.
STUB = r"""#!/usr/bin/env bash
d="$STUB_DIR"; echo "$*" >> "$d/calls"
if [ -n "${STUB_LITANY:-}" ]; then
  case " $* " in
    *" rollout "*) exit 0 ;;
    *" get endpoints "*) printf pod-1; exit 0 ;;
    *" get pod "*imageID*) printf "reg/img@sha256:0123456789abcdef0123"; exit 0 ;;
    *" get pod "*) printf "reg/img:abc123"; exit 0 ;;
    *" get deploy "*) printf 8000; exit 0 ;;
    *" logs "*) [ -f "$d/logs" ] && cat "$d/logs"; exit 0 ;;
    *" exec "*importlib*) echo 0.9.0; exit 0 ;;
    *" exec "*urllib*)
      # door probe: argv is <mode> <METHOD> <URL>; answer per mode. Keep the snippet text.
      printf "%s\n" "$*" >> "$d/door_snippets"
      m="${@: -3:1}"; if [ "$m" = anon ]; then echo "${STUB_DOOR_ANON:-401}"; else echo "${STUB_DOOR_FORGED:-401}"; fi
      exit 0 ;;
  esac
fi
[ -n "${STUB_FAIL_GET:-}" ] && [[ " $* " == *" get "* ]] && { echo "connection refused" >&2; exit 1; }
f="$d/cm"
case " $* " in
  *" patch configmap roll-lock "*)
    [ -f "$f" ] || { echo 'Error from server (NotFound)' >&2; exit 1; }
    [ -n "${STUB_TAKEOVER:-}" ] && sed -i "1s|.*|${STUB_TAKEOVER}|" "$f"
    p=""; take=""; for a in "$@"; do [ -n "$take" ] && { p="$a"; take=""; }; [ "$a" = "-p" ] && take=1; done
    tl="$(printf '%s' "$p" | sed -n 's|.*"op":"test","path":"/data/lane","value":"\([^"]*\)".*|\1|p')"
    ne="$(printf '%s' "$p" | sed -n 's|.*"path":"/data/expected_end","value":"\([^"]*\)".*|\1|p')"
    if [ -n "$tl" ] && [ "$tl" != "$(sed -n 1p "$f")" ]; then
      echo 'The request is invalid: the server rejected our request due to an error in our request' >&2; exit 1
    fi
    [ -n "$ne" ] && sed -i "3s|.*|$ne|" "$f"
    exit 0 ;;
  *" get configmap roll-lock "*)
    [ -f "$f" ] && printf '%s\t%s\t%s\t%s' "$(sed -n 1p "$f")" "$(sed -n 2p "$f")" "$(sed -n 3p "$f")" "$(sed -n 4p "$f")"
    exit 0 ;;
  *" create configmap roll-lock "*)
    [ -f "$f" ] && { echo 'Error from server (AlreadyExists)' >&2; exit 1; }
    for a in "$@"; do case "$a" in
      --from-literal=lane=*) l="${a#--from-literal=lane=}" ;;
      --from-literal=started=*) s="${a#--from-literal=started=}" ;;
      --from-literal=expected_end=*) e="${a#--from-literal=expected_end=}" ;;
    esac; done
    printf '%s\n%s\n%s\n%s\n' "$l" "$s" "$e" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$f"; exit 0 ;;
  *" delete configmap roll-lock "*) rm -f "$f"; exit 0 ;;
esac
echo "stub kubectl: unexpected call: $*" >&2; exit 9
"""


@pytest.fixture
def stub(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    k = bindir / "kubectl"
    k.write_bytes(STUB.encode())
    k.chmod(0o755)
    state = tmp_path / "state"
    state.mkdir()
    return bindir, state


def _run(stub, *args, lane="invincible-agent/lane/01", **env):
    bindir, state = stub
    e = dict(os.environ)
    e["PATH"] = str(bindir) + os.pathsep + e.get("PATH", "")
    e["STUB_DIR"] = state.as_posix() if sys.platform != "win32" else _posix(state)
    e.pop("HELM_KUBECONTEXT", None)
    if lane is not None:
        e["ROLL_LANE"] = lane
    e.update(env)
    return subprocess.run([BASH, LOCK.as_posix(), *args], capture_output=True, text=True, env=e, timeout=60)


def _posix(p: Path) -> str:
    s = p.as_posix()
    m = re.match(r"^([A-Za-z]):/(.*)$", s)
    return f"/{m.group(1).lower()}/{m.group(2)}" if m else s


def _hold(stub, lane: str, age_min: int, end_in_min: int | None = None, end: str | None = None):
    """Seed a lock created `age_min` ago. Its expected_end is `end_in_min` from now when given,
    the literal `end` when given, and otherwise its creation time (a declared end that never
    outlasts the 90-minute floor)."""
    now = datetime.now(timezone.utc)
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    created = (now - timedelta(minutes=age_min)).strftime(fmt)
    if end is None:
        end = created if end_in_min is None else (now + timedelta(minutes=end_in_min)).strftime(fmt)
    (stub[1] / "cm").write_text(f"{lane}\n{created}\n{end}\n{created}\n", newline="\n")


def _holder(stub) -> str | None:
    f = stub[1] / "cm"
    return f.read_text().splitlines()[0] if f.exists() else None


@needs_bash
def test_acquire_on_a_free_sandbox_records_lane_started_and_expected_end(stub):
    r = _run(stub, "acquire", "--minutes", "100")
    assert r.returncode == 0, r.stderr
    lane, started, end, _ = (stub[1] / "cm").read_text().splitlines()
    assert lane == "invincible-agent/lane/01"
    t0 = datetime.strptime(started, "%Y-%m-%dT%H:%M:%SZ")
    t1 = datetime.strptime(end, "%Y-%m-%dT%H:%M:%SZ")
    assert timedelta(minutes=99) <= t1 - t0 <= timedelta(minutes=101)


@needs_bash
def test_another_lanes_live_lock_refuses_and_is_left_alone(stub):
    _hold(stub, "doc-tools/lane/7f", age_min=89)
    r = _run(stub, "acquire")
    assert r.returncode == 3
    assert "REFUSING TO ROLL" in r.stderr and "doc-tools/lane/7f" in r.stderr
    assert _holder(stub) == "doc-tools/lane/7f"
    assert _run(stub, "check").returncode == 3


@needs_bash
def test_a_lock_past_90_minutes_and_its_declared_end_is_stale_and_taken_over_loudly(stub):
    _hold(stub, "doc-tools/lane/7f", age_min=91)
    assert _run(stub, "check").returncode == 0
    r = _run(stub, "acquire")
    assert r.returncode == 0, r.stderr
    assert "STALE" in r.stderr and "doc-tools/lane/7f" in r.stderr
    assert _holder(stub) == "invincible-agent/lane/01"


# Ruled 2026-10-24: stale = max(90 min, declared expected_end). upgrade-sandbox declares its helm
# timeout (100m by default), so a prime in its 91st-100th minute must still hold the lock.
@needs_bash
def test_a_declared_end_past_90_minutes_keeps_the_lock_live(stub):
    _hold(stub, "doc-tools/lane/7f", age_min=95, end_in_min=5)
    r = _run(stub, "acquire")
    assert r.returncode == 3, (r.returncode, r.stderr)
    assert "REFUSING TO ROLL" in r.stderr and "stale in 5 min" in r.stderr
    assert _holder(stub) == "doc-tools/lane/7f"
    assert _run(stub, "check").returncode == 3


@needs_bash
def test_a_lock_past_its_declared_end_beyond_90_minutes_is_stale(stub):
    _hold(stub, "doc-tools/lane/7f", age_min=120, end_in_min=-1)
    assert _run(stub, "check").returncode == 0
    r = _run(stub, "acquire")
    assert r.returncode == 0, r.stderr
    assert "STALE" in r.stderr and _holder(stub) == "invincible-agent/lane/01"


@needs_bash
def test_an_early_declared_end_does_not_shorten_the_90_minute_floor(stub):
    # roll-litany declares 30 minutes; at 60 minutes its lock is past its end and still live.
    _hold(stub, "doc-tools/lane/7f", age_min=60, end_in_min=-30)
    r = _run(stub, "acquire")
    assert r.returncode == 3, (r.returncode, r.stderr)
    assert _holder(stub) == "doc-tools/lane/7f"


@needs_bash
@pytest.mark.parametrize("end", ["", "not-a-time"])
def test_an_unreadable_expected_end_leaves_the_floor_in_force_and_says_so(stub, end):
    _hold(stub, "doc-tools/lane/7f", age_min=89, end=end)
    r = _run(stub, "acquire")
    assert r.returncode == 3, (r.returncode, r.stderr)
    assert "no readable expected_end" in r.stderr
    _hold(stub, "doc-tools/lane/7f", age_min=91, end=end)
    r = _run(stub, "acquire")
    assert r.returncode == 0, r.stderr
    assert "STALE" in r.stderr and _holder(stub) == "invincible-agent/lane/01"


@needs_bash
def test_the_holders_own_lock_does_not_refuse_it_and_is_not_restarted(stub):
    _hold(stub, "invincible-agent/lane/01", age_min=40)
    before = (stub[1] / "cm").read_text()
    r = _run(stub, "acquire")
    assert r.returncode == 0, r.stderr
    assert (stub[1] / "cm").read_text() == before


@needs_bash
def test_release_deletes_only_this_lanes_lock(stub):
    _hold(stub, "doc-tools/lane/7f", age_min=10)
    r = _run(stub, "release")
    assert r.returncode == 3 and _holder(stub) == "doc-tools/lane/7f"
    _hold(stub, "invincible-agent/lane/01", age_min=10)
    assert _run(stub, "release").returncode == 0
    assert _holder(stub) is None


@needs_bash
def test_an_unreadable_lock_is_not_a_free_one(stub):
    r = _run(stub, "check", STUB_FAIL_GET="1")
    assert r.returncode == 4, (r.returncode, r.stderr)
    r = _run(stub, "acquire", STUB_FAIL_GET="1")
    assert r.returncode == 4
    assert _holder(stub) is None


@needs_bash
def test_create_is_the_atomic_step_never_apply_or_replace(stub):
    _run(stub, "acquire")
    calls = (stub[1] / "calls").read_text()
    assert " create configmap roll-lock " in f" {calls} "
    assert "apply" not in calls and "replace" not in calls


@needs_bash
def test_the_lock_follows_helms_context(stub):
    _run(stub, "show", HELM_KUBECONTEXT="some-ctx")
    first = (stub[1] / "calls").read_text().splitlines()[0]
    assert first.startswith("--context some-ctx -n sandbox ")


def _run_litany(stub, *args, lane="invincible-agent/lane/01", **env):
    bindir, state = stub
    e = dict(os.environ)
    e["PATH"] = str(bindir) + os.pathsep + e.get("PATH", "")
    e["STUB_DIR"] = state.as_posix() if sys.platform != "win32" else _posix(state)
    e.pop("HELM_KUBECONTEXT", None)
    if lane is not None:
        e["ROLL_LANE"] = lane
    e.update(env)
    return subprocess.run([BASH, LITANY.as_posix(), *args], capture_output=True, text=True, env=e, timeout=60)


@needs_bash
def test_the_litany_follows_helms_context(stub):
    # The stub exits 9 on the rollout calls, so the litany stops at LEG1; the calls are all we read.
    _run_litany(stub, "iagent-engine-w", HELM_KUBECONTEXT="some-ctx")
    calls = (stub[1] / "calls").read_text().splitlines()
    assert any("rollout restart deploy/iagent-engine-w" in c for c in calls), calls
    assert all(c.startswith("--context some-ctx ") for c in calls), calls


@needs_bash
def test_without_the_variable_the_litany_names_no_context(stub):
    _run_litany(stub, "iagent-engine-w")
    calls = (stub[1] / "calls").read_text().splitlines()
    assert any("rollout restart deploy/iagent-engine-w" in c for c in calls), calls
    assert not any("--context" in c for c in calls), calls


def test_every_litany_kubectl_call_goes_through_the_context_array():
    # The two runs above stop at LEG1, so they exercise only the rollout calls. This covers the
    # other legs: outside comments, the only bare `kubectl` in the script is the array's own
    # definition, and every call site invokes the array. A call written as plain `kubectl` on
    # any leg would go to the machine's default context instead of the upgrade's cluster.
    code = [ln for ln in LITANY.read_text(encoding="utf-8").splitlines()
            if not ln.lstrip().startswith("#")]
    bare = [ln for ln in code if re.search(r"(?<![\w\[\"])kubectl\b", ln)]
    assert bare == ["KUBECTL=(kubectl)"], bare
    sites = sum(ln.count('"${KUBECTL[@]}"') for ln in code)
    assert sites == 19, sites


@needs_bash
def test_the_lane_is_derived_as_repo_slash_branch(stub):
    r = _run(stub, "acquire", lane=None)
    branch = subprocess.run(["git", "-C", str(ROOT), "branch", "--show-current"],
                            capture_output=True, text=True).stdout.strip()
    if not branch:
        assert r.returncode == 2  # detached: refuses rather than guessing
        return
    url = subprocess.run(["git", "-C", str(ROOT), "remote", "get-url", "origin"],
                         capture_output=True, text=True).stdout.strip()
    repo = url.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git")
    assert r.returncode == 0, r.stderr
    assert _holder(stub) == f"{repo}/{branch}"


# ── the roll scripts take the lock before they roll anything ─────────────────────────────

def test_upgrade_sandbox_takes_the_lock_after_every_guard_and_before_helm():
    src = UPGRADE.read_text()
    acquire = src.index('roll-lock.sh"')
    acq_call = src.index('acquire --minutes', acquire)
    exec_helm = src.index("exec helm upgrade")
    assert acq_call < exec_helm
    # every refusal above must come first, so a refused upgrade never leaves a lock behind
    for guard in ("REFUSING: effective helm --timeout", "REFUSING: global.imageTag"):
        assert src.index(guard) < acq_call, guard
    assert "|| exit 3" in src[acq_call:exec_helm]


def test_upgrade_sandbox_dry_run_only_reports_the_lock():
    src = UPGRADE.read_text()
    block = src[src.index("_dry=\"\""):src.index("exec helm upgrade")]
    assert "--dry-run|--dry-run=*) _dry=1" in block
    dry_arm = block[block.index('if [ -n "${_dry}" ]'):block.index("else")]
    assert "show" in dry_arm and "acquire" not in dry_arm


def test_roll_litany_takes_the_lock_then_renews_it_before_its_first_rollout():
    src = LITANY.read_text()
    assert re.search(r'^_lock="\$\(dirname "\$\{BASH_SOURCE\[0\]\}"\)/roll-lock\.sh"$', src, re.M)
    acq = src.index('bash "${_lock}" acquire --minutes 30')
    ren = src.index('bash "${_lock}" renew --minutes 30')
    assert acq < ren < src.index("\"${KUBECTL[@]}\" -n \"$NS\" rollout restart")
    for at in (acq, ren):
        assert src[at:src.index("\n", at)].endswith("|| exit 3")


def _end(stub) -> datetime:
    return datetime.strptime((stub[1] / "cm").read_text().splitlines()[2], "%Y-%m-%dT%H:%M:%SZ")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# Ruled 2026-10-24: build `renew` for the lock holder.
@needs_bash
def test_the_holder_renews_its_expected_end_and_nothing_else(stub):
    _hold(stub, "invincible-agent/lane/01", age_min=95, end_in_min=5)
    lane, started, _, created = (stub[1] / "cm").read_text().splitlines()
    r = _run(stub, "renew", "--minutes", "40")
    assert r.returncode == 0, r.stderr
    assert "renewed" in r.stdout
    assert timedelta(minutes=39) <= _end(stub) - _utcnow() <= timedelta(minutes=41)
    after = (stub[1] / "cm").read_text().splitlines()
    assert (after[0], after[1], after[3]) == (lane, started, created)  # same lock, not a new one
    calls = (stub[1] / "calls").read_text()
    assert " patch configmap roll-lock --type json " in f" {calls} "
    assert "create" not in calls and "delete" not in calls
    # and the renewed end is what keeps it live: another lane is refused at minute 95
    assert _run(stub, "acquire", lane="doc-tools/lane/7f").returncode == 3


@needs_bash
def test_renew_never_shortens_the_lock(stub):
    _hold(stub, "invincible-agent/lane/01", age_min=5, end_in_min=95)
    before = (stub[1] / "cm").read_text()
    r = _run(stub, "renew", "--minutes", "30")
    assert r.returncode == 0, r.stderr
    assert "never shortens" in r.stdout
    assert (stub[1] / "cm").read_text() == before
    assert "patch" not in (stub[1] / "calls").read_text()


@needs_bash
def test_renew_refuses_another_lanes_lock_and_a_free_one(stub):
    _hold(stub, "doc-tools/lane/7f", age_min=10, end_in_min=20)
    before = (stub[1] / "cm").read_text()
    r = _run(stub, "renew", "--minutes", "60")
    assert r.returncode == 3 and "another lane" in r.stderr
    assert (stub[1] / "cm").read_text() == before
    (stub[1] / "cm").unlink()
    r = _run(stub, "renew")
    assert r.returncode == 3 and "free" in r.stderr
    assert not (stub[1] / "cm").exists()
    assert "create" not in (stub[1] / "calls").read_text()


@needs_bash
def test_a_takeover_between_read_and_write_fails_the_renew_and_extends_nobody(stub):
    _hold(stub, "invincible-agent/lane/01", age_min=95, end_in_min=-1)
    r = _run(stub, "renew", "--minutes", "60", STUB_TAKEOVER="doc-tools/lane/7f")
    assert r.returncode == 3, (r.returncode, r.stdout, r.stderr)
    assert "changed while renewing" in r.stderr
    assert _holder(stub) == "doc-tools/lane/7f"
    assert _end(stub) < _utcnow()  # the new holder's lock was not extended by us


@needs_bash
def test_an_unreadable_lock_is_not_renewed(stub):
    r = _run(stub, "renew", STUB_FAIL_GET="1")
    assert r.returncode == 4
    assert "patch" not in (stub[1] / "calls").read_text()


def test_the_stale_bound_is_the_ruled_90_minutes():
    assert re.search(r"^STALE_MIN=90$", LOCK.read_text(), re.M)


# ── the litany checks a user-plane service on its own plane ──────────────────────────────

def _litany_ok(stub, dep, logs="", **env):
    (stub[1] / "logs").write_text(logs, newline="\n")
    return _run_litany(stub, dep, STUB_LITANY="1", **env)


@needs_bash
def test_the_gateway_is_checked_on_its_own_plane(stub):
    r = _litany_ok(stub, "iagent-cortex-bff", logs="transport auth: OBSERVE\nmesh registration: OK\n")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "LEG4 door      : ok" in r.stdout and "LEG5 door      : ok" in r.stdout
    assert "transport auth" not in r.stdout
    assert "acceptance is the e2e's" in r.stdout
    snippet = (stub[1] / "door_snippets").read_text()
    assert "generate_private_key" in snippet and "@" not in snippet


@needs_bash
def test_an_open_door_stops_the_litany(stub):
    r = _litany_ok(stub, "iagent-cortex-bff", STUB_DOOR_ANON="200")
    assert r.returncode != 0
    assert "LEG4 door      : FAIL" in r.stdout


@needs_bash
def test_a_door_that_accepts_a_forgery_fails(stub):
    r = _litany_ok(stub, "iagent-cortex-bff", STUB_DOOR_ANON="401", STUB_DOOR_FORGED="200")
    assert "LEG4 door      : ok" in r.stdout
    assert "LEG5 door      : FAIL" in r.stdout
    assert r.returncode != 0


@needs_bash
def test_an_engine_still_needs_its_posture_line(stub):
    r = _litany_ok(stub, "iagent-engine-w", logs="")
    assert "STOPPING: no posture announcement" in r.stdout
    assert "door" not in r.stdout
    assert r.returncode != 0


def test_the_user_plane_list_is_the_ruled_exclusion():
    # Each excluded file must be given its deployment here; a new exclusion fails this test
    # until the litany's user_plane_door() knows it.
    deployments = {"src/iagent/gateway.py": "iagent-cortex-bff"}
    src = (ROOT / "tests" / "test_transport_auth_applied_everywhere.py").read_text(encoding="utf-8")
    block = re.search(r"^_EXCLUDED = \{(.*?)^\}", src, re.M | re.S).group(1)
    excluded = set(re.findall(r'^\s{4}"([^"]+)":', block, re.M))
    assert excluded, "could not parse _EXCLUDED"
    assert excluded <= set(deployments), excluded - set(deployments)
    script = LITANY.read_text(encoding="utf-8")
    fn = re.search(r"^user_plane_door\(\) \{(.*?)^\}", script, re.M | re.S).group(1)
    arms = set(re.findall(r'^\s+(iagent-[\w-]+)\)', fn, re.M))
    assert arms == {deployments[p] for p in excluded}, arms


@needs_bash
def test_a_door_probe_that_cannot_build_the_bearer_fails(stub):
    r = _litany_ok(stub, "iagent-cortex-bff", STUB_DOOR_ANON="401", STUB_DOOR_FORGED="NOKEY")
    assert "LEG4 door      : ok" in r.stdout
    # the dash is not asserted: text=True decodes the child's UTF-8 as the console codepage on Windows
    assert re.search(r"LEG5 door      : FAIL \S+ cannot build the throwaway-signed bearer", r.stdout)
    assert r.returncode != 0
    # control: a forged probe that answers 401 still passes
    ok = _litany_ok(stub, "iagent-cortex-bff", STUB_DOOR_ANON="401", STUB_DOOR_FORGED="401")
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert "LEG5 door      : ok" in ok.stdout


# ── the real DOOR_PY, run against a local server ─────────────────────────────────────────

_MUTANT_LINE = '    h["Authorization"] = "Bearer " + tok'


def _door_py() -> str:
    text = LITANY.read_text(encoding="utf-8")
    m = re.search(r"^DOOR_PY='\n(.*?)\n'$", text, re.M | re.S)
    assert m, "DOOR_PY block not found in roll-litany.sh"
    body = m.group(1)
    assert body and "urllib.request" in body
    return body


def _probe_door(door_py: str, mode: str):
    import http.server
    import threading

    seen: list[dict] = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append({"method": self.command, "path": self.path, "headers": dict(self.headers)})
            self.send_response(401)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        port = srv.server_address[1]
        p = subprocess.run(
            [sys.executable, "-c", door_py, mode, "GET", f"http://127.0.0.1:{port}/mesh/config"],
            capture_output=True, text=True, timeout=60,
        )
    finally:
        srv.shutdown()
        srv.server_close()
    assert len(seen) == 1, (seen, p.stderr)
    return p.stdout.strip(), seen[0]


def _need(mod: str):
    try:
        return __import__(mod)
    except ImportError as e:  # no skip: the assertion is worthless without it
        pytest.fail(f"module {mod!r} is not importable in this venv: {e}")


def _auth(headers: dict) -> str | None:
    for k, v in headers.items():
        if k.lower() == "authorization":
            return v
    return None


def test_the_forged_probe_carries_a_throwaway_bearer_and_the_anonymous_one_none():
    jwt = _need("jwt")
    _need("cryptography")
    door = _door_py()
    out, req = _probe_door(door, "anon")
    assert out == "401" and req["path"] == "/mesh/config"
    assert _auth(req["headers"]) is None
    out, req = _probe_door(door, "forged")
    assert out == "401"
    auth = _auth(req["headers"])
    assert auth and auth.startswith("Bearer "), req["headers"]
    tok = auth[len("Bearer "):]
    assert jwt.get_unverified_header(tok)["alg"] == "RS256"
    claims = jwt.decode(tok, options={"verify_signature": False})
    assert claims["sub"] == "roll-litany-throwaway"
    for c in ("sub", "iss", "aud"):
        assert "@" not in str(claims[c])


def test_control_a_probe_without_the_bearer_line_arrives_without_the_header():
    _need("jwt")
    _need("cryptography")
    door = _door_py()
    assert door.count(_MUTANT_LINE) == 1
    mutant = door.replace(_MUTANT_LINE, "    pass")
    out, req = _probe_door(mutant, "forged")
    assert out == "401"
    assert _auth(req["headers"]) is None
