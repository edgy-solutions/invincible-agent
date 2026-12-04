#!/bin/sh
# Wait until a Deployment has COMPLETED its rollout, with the semantics of `kubectl rollout status`:
#   status.observedGeneration >= metadata.generation
#   status.updatedReplicas    == spec.replicas
#   status.replicas           == spec.replicas   (no old pods left)
#   status.availableReplicas  == spec.replicas   (an absent field is 0)
#
# Usage: wait-rollout.sh [--once] <deployment-name>
#   --once  check one time and exit 0 (done) or 1 (not done), without sleeping
#
# Runs in the curl image (busybox sh, no jq, no kubectl): it reads the Deployment from the in-cluster
# API with the pod's service-account token and parses integers with grep and sed. The token is passed
# to curl and never printed.
#
# Overridable for a test: SA_DIR (token, ca.crt, namespace), API_URL, NAMESPACE, POLL_SECONDS.

SA_DIR="${SA_DIR:-/var/run/secrets/kubernetes.io/serviceaccount}"
API_URL="${API_URL:-https://kubernetes.default.svc}"
POLL_SECONDS="${POLL_SECONDS:-2}"

once=0
if [ "$1" = "--once" ]; then once=1; shift; fi
name="$1"
if [ -z "$name" ]; then echo "usage: wait-rollout.sh [--once] <deployment>" >&2; exit 2; fi
ns="${NAMESPACE:-$(cat "$SA_DIR/namespace" 2>/dev/null)}"

# the integer after `"<key>":` in the text on stdin (first match), or empty
num() { grep -o "\"$1\":[0-9][0-9]*" | head -1 | sed 's/.*://'; }

check() {
  body=$(curl -sf --cacert "$SA_DIR/ca.crt" -H "Authorization: Bearer $(cat "$SA_DIR/token")" \
    "$API_URL/apis/apps/v1/namespaces/$ns/deployments/$name" | tr -d ' \n\t\r')
  if [ -z "$body" ]; then
    echo "rollout $name: Deployment not readable yet"
    return 1
  fi
  gen=$(printf '%s' "$body" | num generation)
  want=$(printf '%s' "$body" | num replicas)       # spec precedes status: the first match is spec.replicas
  st="${body#*\"status\":\{}"                       # condition entries carry "status":"True", a string
  [ "$st" = "$body" ] && st=""
  obs=$(printf '%s' "$st" | num observedGeneration)
  upd=$(printf '%s' "$st" | num updatedReplicas)
  rep=$(printf '%s' "$st" | num replicas)
  avail=$(printf '%s' "$st" | num availableReplicas)
  gen="${gen:-0}"; obs="${obs:-0}"; upd="${upd:-0}"; rep="${rep:-0}"; avail="${avail:-0}"
  echo "rollout $name: generation=$gen observed=$obs desired=${want:-?} updated=$upd total=$rep available=$avail"
  [ -n "$want" ] || return 1
  [ "$obs" -ge "$gen" ] && [ "$upd" -eq "$want" ] && [ "$rep" -eq "$want" ] && [ "$avail" -eq "$want" ]
}

if [ "$once" = 1 ]; then check; exit $?; fi
until check; do sleep "$POLL_SECONDS"; done
echo "rollout $name: complete"
