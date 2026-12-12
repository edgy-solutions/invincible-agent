#!/usr/bin/env bash
# Roll litany — one service at a time, six legs, stop at the first failure.
#
#   usage: scripts/roll-litany.sh iagent-engine-w [iagent-engine-o ...]
#   the cluster is HELM_KUBECONTEXT when set, else kubectl's current context, as for the upgrade.
#
# WHY STOP-AT-FIRST-FAILURE. A defect found at population size one costs nothing: Kubernetes'
# rolling update keeps the old ready pod serving while the new ReplicaSet crashloops, so the
# failing roll is free. Rolling twelve first means any failure arrives as fleet noise — twelve
# pods' symptoms against N candidate causes. This is why narrow-first is mandatory, not
# cautious.
#
# PODS ARE ADDRESSED BY NAME, NEVER BY LIST POSITION. During a roll the list always contains a
# corpse, and `items[0]` returned the terminating pod once already — reporting a stale digest
# and a missing module as if they were the new pod's, which read as a defect in the change
# under test. The instrument's own view of "which pod" is part of the measurement.
set -uo pipefail
NS="${NS:-sandbox}"

# THE CLUSTER is the one helm will talk to: HELM_KUBECONTEXT when set, else kubectl's current
# context. kubectl does not read HELM_KUBECONTEXT, so without this the litany's legs could land on
# a different cluster than the upgrade and the lock they gate; a machine-wide default context must
# never decide it.
KUBECTL=(kubectl)
[ -n "${HELM_KUBECONTEXT:-}" ] && KUBECTL+=(--context "${HELM_KUBECONTEXT}")

# LEG 5 PROBES A NON-EXEMPT PATH, and this map is why the leg exists at all.
#
# It used to probe /health. Then /health became EXEMPT (SDK v0.2.2), so the leg read zero gauge
# lines for every service and COULD NO LONGER FAIL — the instrument built to catch
# guard-gone-quiet, silenced by its own project's fix. A leg that cannot go red is not a check.
#
# So each service names a route that is real, cheap, and NOT exempt. `_EXPECT` is the status
# that means "the dependency ran": under OBSERVE a gated route serves normally (200) or rejects
# on its own terms (422 for a missing body) — either way the gauge line is what we assert on,
# not the status.
probe_path() {
  # METHOD and PATH, both. Carrying only the path was a real defect: the probe POSTed to
  # engine-o's GET-only /personas, FastAPI returned 405 BEFORE running app dependencies, and
  # leg 5 reported "no gauge line" — correctly, but for a reason that was the instrument's
  # fault rather than the fleet's. A 405 short-circuits the dependency exactly like a 404 does.
  #
  # Paths verified by enumerating each app's live routes, not from the README: engine-e serves
  # /query_graph, NOT the /query_proxy this map used to claim.
  case "$1" in
    iagent-mesh-registrar) echo "POST /v1/register" ;;
    iagent-domain-broker)  echo "POST /api/v1/internal/resolve" ;;
    iagent-engine-w)       echo "POST /query_knowledge" ;;
    iagent-engine-o)       echo "GET /personas" ;;
    # engine-p had NO mapping, so leg 5 could not run for it at all — the exact
    # silence this map exists to prevent. /resolve_instance is real, cheap, and
    # non-exempt; an empty body is rejected 422 on the route's own terms, which
    # is a gauge line either way. NOT /measure/<fn>: those run a measure.
    iagent-engine-p)       echo "POST /resolve_instance" ;;
    # engine-cost was the THIRD unmapped service and it surfaced the only way an unmapped
    # service ever does: leg 5 said "NO PROBE PATH MAPPED" on the 2026-09-11 roll, after
    # engine-cost had been serving for nine days. The map is not self-maintaining -- a
    # service added to the fleet is UNCHECKED by this litany until someone adds a row, and
    # the leg reporting that honestly is the only thing that makes the gap visible.
    #
    # Routes verified off the LIVE app object in the serving pod, per this map's own rule:
    #   GET /version · POST /resolve_instance · POST /enumerate_instances
    #   POST /measure/{fn_name} · GET /verbs · GET /health (exempt)
    # /resolve_instance for the same reason as engine-p and engine-fin: real, cheap,
    # non-exempt, and an empty body is refused 422 on the route's own terms -- a gauge line
    # either way. NOT /measure/{fn}, which would RUN a measure.
    iagent-engine-cost)    echo "POST /resolve_instance" ;;
    # engine-fin was the OTHER unmapped service, and the only one besides engine-p:
    # diffing sandbox deployments against this map found 15 unmapped, of which
    # exactly ONE announces a posture (leg 4's criterion, and so the litany's real
    # population). The other 14 -- redis, topaz, the dagster trio, cortex-ui,
    # electric, projector, the broker pairs -- would stop at leg 4 regardless.
    #
    # Routes verified off the live app object, per this map's own rule. engine-fin
    # serves /health (exempt), /verbs, /measure/{fn}, /resolve_instance and
    # /enumerate_instances -- the same shape as engine-p.
    #
    # NOTE ON A KNOWN BUG THAT DOES NOT INVALIDATE THIS PROBE: engine-fin's
    # /resolve_instance has a contract mismatch on its field names. Leg 5 asserts a
    # GAUGE LINE, not a correct answer, and the empty {} body this script sends is
    # rejected 422 on the route's own terms either way. The probe measures transport,
    # which is what it claims to measure.
    iagent-engine-fin)     echo "POST /resolve_instance" ;;
    iagent-engine-d)       echo "POST /query_metadata" ;;
    iagent-engine-e)       echo "POST /query_graph" ;;
    iagent-engine-f)       echo "POST /render_ui" ;;
    iagent-engine-a)       echo "POST /analyze" ;;
    iagent-data-analyst)   echo "POST /analyze_data" ;;
    *)                     echo "" ;;
  esac
}

# A user-plane service: its front door is a person's verified bearer, not service transport.
# Maps a deployment to "METHOD PATH" on a route guarded by get_current_user; empty for every
# other deployment.
#
# This is the mirror of `_EXCLUDED` in tests/test_transport_auth_applied_everywhere.py, and a
# test (test_the_user_plane_list_is_the_ruled_exclusion) keeps the two equal.
#
# Such a service has no service-transport posture line, by ruling. Its posture is that its
# front door refuses a request that is not a verified person's. Grepping it for
# `transport auth:` is a check that can never pass, and a check that never passes hides a
# real failure (it failed every cortex-bff roll from 2026-10-26 on and told us nothing).
user_plane_door() {
  case "$1" in
    iagent-cortex-bff) echo "GET /mesh/config" ;;
    *)                 echo "" ;;
  esac
}

# Door probe, run INSIDE the pod. Prints only the HTTP status (ERR on a non-HTTP failure).
# argv: mode ("anon" = no Authorization header; "forged" = an RS256 JWT signed with a key
# generated per run and discarded: never written, never printed, and the claims name no
# person), METHOD, URL. Prints NOKEY if jwt/cryptography cannot be imported in the pod.
DOOR_PY='
import sys, time, urllib.request, urllib.error
mode, method, url = sys.argv[1], sys.argv[2], sys.argv[3]
h = {}
if mode == "forged":
    try:
        import jwt
        from cryptography.hazmat.primitives.asymmetric import rsa
        k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        tok = jwt.encode({"sub": "roll-litany-throwaway", "iss": "roll-litany", "aud": "roll-litany",
                          "exp": int(time.time()) + 300}, k, algorithm="RS256",
                         headers={"kid": "roll-litany-throwaway"})
    except Exception:
        print("NOKEY"); sys.exit(0)
    h["Authorization"] = "Bearer " + tok
r = urllib.request.Request(url, headers=h, method=method)
try:
    print(urllib.request.urlopen(r, timeout=25).status)
except urllib.error.HTTPError as e:
    print(e.code)
except Exception:
    print("ERR")
'

# THE ROLL LOCK (ruled 2026-10-24). A rollout restart is a roll: it must not start while another
# lane holds sandbox/roll-lock, and another lane's roll must not start under it -- so it takes
# the lock itself. Held already by this lane (an upgrade's gates running the litany), acquire is
# a no-op, so it then RENEWS for its own 30 minutes -- never shorter than what the upgrade
# declared. Release it once the gates pass:  scripts/roll-lock.sh release
_lock="$(dirname "${BASH_SOURCE[0]}")/roll-lock.sh"
bash "${_lock}" acquire --minutes 30 || exit 3
bash "${_lock}" renew --minutes 30 || exit 3

fail=0
for DEP in "$@"; do
  echo "=================== $DEP ==================="

  "${KUBECTL[@]}" -n "$NS" rollout restart "deploy/$DEP" >/dev/null 2>&1
  if ! "${KUBECTL[@]}" -n "$NS" rollout status "deploy/$DEP" --timeout=300s >/tmp/rs.$$ 2>&1; then
    echo "  LEG1 rollout   : FAIL — $(tail -1 /tmp/rs.$$)"; rm -f /tmp/rs.$$
    echo "  STOPPING at $DEP (fleet stays unrolled behind a defect at population size one)"
    exit 1
  fi
  rm -f /tmp/rs.$$
  echo "  LEG1 rollout   : ok"

  # THE POD THAT SERVES TRAFFIC, not the newest one that lists. A partially-rolled
  # deployment gives a TRUE answer from a pod nobody is routed to — every leg below then
  # reports on an image no user reaches. Endpoints are the authority; newest-Running is the
  # fallback, and it SAYS so rather than pretending.
  POD=$("${KUBECTL[@]}" -n "$NS" get endpoints "$DEP" -o jsonpath='{.subsets[0].addresses[0].targetRef.name}' 2>/dev/null)
  if [ -n "$POD" ]; then
    POD_SRC="serving"
  else
    POD=$("${KUBECTL[@]}" -n "$NS" get pods --field-selector=status.phase=Running -o jsonpath="{range .items[*]}{.metadata.name}{' '}{.metadata.creationTimestamp}{'\n'}{end}" | grep "^${DEP}-" | sort -k2 | tail -1 | cut -d' ' -f1)
    POD_SRC="newest-running (NO SERVICE ENDPOINT - may serve nobody)"
  fi
  [ -z "$POD" ] && { echo "  no running pod"; exit 1; }
  echo "  pod            : $POD  [$POD_SRC]"

  # ── LEG 2 — A CHOSEN COMMIT, not whatever :latest happened to resolve to ──────────────
  #
  # MEASURED 2026-09-06: another lane rolled engine-o onto an image built BEFORE `2ff0acf`,
  # and that fix silently regressed OUT of the deployment. Nobody did anything wrong —
  # `:latest` plus independent rolls means one lane can roll BACK another lane's change and
  # neither notices, because both pulled "the newest image" at different moments.
  #
  # A digest change is not a landed commit. A `:latest` pull is not even a CHOSEN commit.
  IMG=$("${KUBECTL[@]}" -n "$NS" get pod "$POD" -o jsonpath='{.status.containerStatuses[0].image}')
  DIG=$("${KUBECTL[@]}" -n "$NS" get pod "$POD" -o jsonpath='{.status.containerStatuses[0].imageID}' | sed 's/.*@sha256://' | cut -c1-16)
  echo "  LEG2 image     : ${IMG##*/}  digest ${DIG}"
  case "${IMG}" in
    *:latest)
      echo "  LEG2 tag       : UNPINNED (:latest) - cannot say WHICH commit ran."
      echo "                   Ruled 2026-09-06: rolls reference the commit-tagged image."
      echo "                   The chart still publishes :latest; until that migrates this"
      echo "                   leg REPORTS rather than enforces. REQUIRE_PINNED_IMAGE=1"
      echo "                   makes it a stop."
      if [ "${REQUIRE_PINNED_IMAGE:-}" = "1" ]; then
        echo "  STOPPING: REQUIRE_PINNED_IMAGE=1 and the image is :latest"
        exit 1
      fi
      ;;
    *)
      echo "  LEG2 tag       : ${IMG##*:}"
      if [ -n "${EXPECT_COMMIT:-}" ]; then
        case "${IMG}" in
          *"${EXPECT_COMMIT}"*)
            echo "  LEG2 commit    : ok (matches EXPECT_COMMIT)"
            ;;
          *)
            echo "  STOPPING: tag ${IMG##*:} does not carry EXPECT_COMMIT=${EXPECT_COMMIT}"
            echo "            The roll landed a different commit than intended."
            exit 1
            ;;
        esac
      fi
      ;;
  esac

  V=$("${KUBECTL[@]}" -n "$NS" exec "$POD" -- python -c "import importlib.metadata as m;print(m.version('iagent-mesh'))" 2>/dev/null | tr -d '\r')
  echo "  LEG3 sdk in img: ${V:-ABSENT}"
  [ -z "$V" ] && { echo "  STOPPING: image does not carry the SDK"; exit 1; }

  UPD=$(user_plane_door "$DEP")
  if [ -n "$UPD" ]; then
  # USER-PLANE SERVICE: legs 4 and 5 check the front door instead (see user_plane_door()).
  UV=${UPD%% *}; UP=${UPD#* }
  UPORT=$("${KUBECTL[@]}" -n "$NS" get deploy "$DEP" -o jsonpath='{.spec.template.spec.containers[0].ports[0].containerPort}' 2>/dev/null | tr -d '\r')
  UURL="http://127.0.0.1:${UPORT}${UP}"

  C4=$("${KUBECTL[@]}" -n "$NS" exec "$POD" -- python -c "$DOOR_PY" anon "$UV" "$UURL" 2>/dev/null | tr -d '\r')
  if [ "$C4" = "401" ]; then
    echo "  LEG4 door      : ok — ${UV} ${UP} without a bearer: 401"
  else
    echo "  LEG4 door      : FAIL — ${UV} ${UP} without a bearer: ${C4:-ERR}"
    echo "                   A front door that does not refuse an anonymous caller is open."
    exit 1
  fi

  C5=$("${KUBECTL[@]}" -n "$NS" exec "$POD" -- python -c "$DOOR_PY" forged "$UV" "$UURL" 2>/dev/null | tr -d '\r')
  # The forged login is signed with an RSA key generated per run inside the pod and discarded.
  if [ "$C5" = "401" ]; then
    echo "  LEG5 door      : ok — a forged bearer: 401"
  elif [ "$C5" = "NOKEY" ]; then
    echo "  LEG5 door      : FAIL — cannot build the throwaway-signed bearer in this image"
    fail=1
  else
    echo "  LEG5 door      : FAIL — a forged bearer: ${C5:-ERR}"
    echo "                   A 503 means the realm's keys could not be fetched; a 2xx means the"
    echo "                   door accepted a forgery."
    fail=1
  fi
  echo "                   (the litany holds no person's token, so it proves refusal only; acceptance is the e2e's)"
  else
  ANN=$("${KUBECTL[@]}" -n "$NS" logs "$POD" 2>/dev/null | grep -m1 "transport auth:")
  echo "  LEG4 announce  : ${ANN:-MISSING}"
  [ -z "$ANN" ] && { echo "  STOPPING: no posture announcement"; exit 1; }

  # LEG 5 — non-exempt probe, then a HAS-SUBJECTS assertion on the gauge.
  PM=$(probe_path "$DEP"); PV=${PM%% *}; PP=${PM#* }
  if [ -z "$PM" ]; then
    echo "  LEG5 gauge     : NO PROBE PATH MAPPED for $DEP — leg 5 cannot run, and an"
    echo "                   unmapped service is an UNCHECKED one. Add it to probe_path()."
    fail=1
  else
    BEFORE=$("${KUBECTL[@]}" -n "$NS" logs "$POD" 2>/dev/null | grep -c "caller:")
    PORT=$("${KUBECTL[@]}" -n "$NS" get deploy "$DEP" -o jsonpath='{.spec.template.spec.containers[0].ports[0].containerPort}' 2>/dev/null)
    "${KUBECTL[@]}" -n "$NS" exec "$POD" -- python -c "
import urllib.request
r=urllib.request.Request('http://127.0.0.1:${PORT}${PP}', data=(b'{}' if '${PV}'=='POST' else None), headers={'Content-Type':'application/json'}, method='${PV}')
try: urllib.request.urlopen(r, timeout=25)
except Exception: pass
" >/dev/null 2>&1
    sleep 3
    AFTER=$("${KUBECTL[@]}" -n "$NS" logs "$POD" 2>/dev/null | grep -c "caller:")
    DELTA=$((AFTER - BEFORE))
    if [ "$DELTA" -ge 1 ]; then
      echo "  LEG5 gauge     : ok — probe on ${PV} ${PP} produced ${DELTA} new line(s)"
      "${KUBECTL[@]}" -n "$NS" logs "$POD" 2>/dev/null | grep "caller:" | tail -1 | sed 's/^/                   /'
    else
      # THE HAS-SUBJECTS ASSERTION. Zero new lines means the probe path is exempt, the
      # dependency is not applied, or the gauge is dark — all three are failures, and all
      # three previously looked identical to "clean".
      echo "  LEG5 gauge     : FAIL — probe on ${PV} ${PP} produced NO gauge line."
      echo "                   Either that path became exempt, the dependency is unapplied,"
      echo "                   or the gauge is dark. A zero here is not 'clean'."
      fail=1
    fi
  fi

  fi

  # LEG 6 — DID THE ENGINE ACTUALLY JOIN THE MESH, or only start serving?
  #
  # ADDED 2026-09-01, AFTER A ROLL PASSED ALL FIVE LEGS WITH THE ENGINE UNREGISTERED.
  # engine-p rolled into a window where Keycloak was mid realm-import, every mint retry got
  # connection-refused, and registration ended UNREGISTERED. Legs 1-5 were all green: the
  # pod rolled, the digest changed, the SDK was present, the posture announced, and the
  # gauge produced a line. Every one of those tests that the pod SERVES. None tests that it
  # JOINED. The verb edges from the PREVIOUS registration were still in the graph, so the
  # measurement taken afterwards looked entirely plausible and was stale.
  #
  # THAT IS THE WHOLE CASE FOR THIS LEG: the failure mode is not a missing answer, it is a
  # believable one. A roll is exactly when stale-versus-fresh stops being distinguishable
  # by looking.
  #
  # FAILS ON THE PRESENCE OF THE ALARM, never on the absence of a success line.
  # mesh-registrar and the other non-registrants emit neither and must keep passing;
  # demanding a success line would make this fail for the wrong population, which is the
  # defect leg 5 already had to be rescued from once.
  #
  # The alarm names its own postcondition test
  # (tests/routing/test_resolve_instance_probes.py), and that test was never part of a
  # roll. This leg is the roll half of it.
  UNREG=$("${KUBECTL[@]}" -n "$NS" logs "$POD" 2>/dev/null | grep -c "mesh registration: UNREGISTERED")
  if [ "${UNREG:-0}" -ge 1 ]; then
    echo "  LEG6 registered: FAIL — ${UNREG} UNREGISTERED alarm(s) in this pod log."
    echo "                   The engine is SERVING but its verbs will not route. Any edge"
    echo "                   still in the graph is STALE, left by an earlier registration —"
    echo "                   which is why this fails loudly rather than reading as clean."
    "${KUBECTL[@]}" -n "$NS" logs "$POD" 2>/dev/null | grep -m1 "mesh registration: UNREGISTERED" | cut -c1-150 | sed "s/^/                   /"
    fail=1
  else
    OKN=$("${KUBECTL[@]}" -n "$NS" logs "$POD" 2>/dev/null | grep -c "mesh registration: OK")
    echo "  LEG6 registered: ok — 0 alarms, ${OKN} registration(s) confirmed"
  fi
done

echo "=================== litany complete (fail=$fail) ==================="
exit "$fail"
