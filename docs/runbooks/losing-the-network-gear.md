---
iri: docs:runbook-losing-the-network-gear
# EXPLAINS IS EMPTY, as in rolling-a-service.md: the mesh declares no verb or class about nodes,
# eviction or recovery, so there is no honest target (ADR-0037 section 1, R-015: an edgeless
# runbook is admitted).
explains: none
doc_kind: how-to
audience_hint: ARCHITECT
---

# Runbook: the network gear is lost while the cluster stays powered

> Written 2026-12-07 by lane/saf, **from a record and from the repo, not from a drill.** Nothing
> on the cluster was touched to write it. The 6 December timeline below is Lane 1's read-only
> rebuild (its placed answer to the architect of 7 December), with the time of contact lost corrected by its later placed answer of 8 December, which supersedes the 12-07 inference on that time;
> the checks and the do-not-touch list come from the repo and the memory files named beside each
> line. A step marked **UNTESTED** has not been run for this event.

**Scope.** The machines have power but the workers cannot be reached over the network (switch,
router or uplink gone). It does not cover a power cut to the machines, a disk loss, or a bad
roll, though the first minutes look the same.
This is the case the page is written for. Whether 6 December was this case is not claimed here.

**Order of work.** §1 is free: read-only, from your own session, needs no window. §2 is the wait.
§3 is the recovery read. Nothing here rolls, restarts or deletes anything.

---

## What was seen on 6 December

Source: the two packets above (12-08 supersedes 12-07 on the time). Times are Z. **The cause is Chris's to confirm** (see the last block).

| time | seen |
|---|---|
| about 20:14 | contact lost. Inferred from the five-minute toleration on 7 December; confirmed on 8 December by the first error lines in the logs that survived (20:14:51Z onward). The control plane's own status never changed. |
| 20:19:49 | replacements created for the gateway and the supervisor; other namespaces in the same second |
| 20:21:00 to 20:21:02 | replacements created for nine engines and for the Dagster daemon and webserver: created at 20:21; all later ran on one worker (where they were bound, probably when the nodes returned) |
| 20:51:23 to 20:51:35 | every worker Ready again |
| 20:51:25 to 20:51:56 | the stateful pods re-created on the nodes their volumes are pinned to (Restate, Weaviate, MinIO, Keycloak, Postgres, ClickHouse). **Restate restarted.** Data volumes persisted. |
| 20:54 to 20:56 | 53 registrations from nine engines, three minutes after they started |

What it was **not**: no Helm change and no rollout. Each re-created pod belonged to its previous
ReplicaSet, and the release was still on revision 249. The cluster keeps events for about an
hour, so the sequence was rebuilt from pod and node timestamps, not from events. **DISCOVERED.**

### What was seen on 6 December: Chris to fill

Logs show at least three workers stayed powered and lost contact; whether a power cut took the network gear, and whether the other workers lost power, is Chris's to say. This page is then corrected:

- [ ] what was lost (and whether the machines were powered throughout);
- [ ] how it was noticed, and what the first symptom in Cortex was;
- [ ] what was done to restore it, and how long that took.

---

## §0 What costs most if you get it wrong

**Acting before the five minutes are up, or while the nodes are down.** A blip under about five
minutes leaves pods where they are, and Restate retries what was in flight. After five minutes the
pods are evicted and re-created, and they may sit unscheduled until the workers return, as on 6
December (30 minutes). Every question and filing fails in between. A manual restart, delete or
roll in that window adds a second event to the first.

## §1 Check (read-only)

Use the sandbox context named in the out-of-repo infra notes. Print names and states only. Node
names stay in your terminal: anything quoted into a report says "worker 1", "worker 2", as the
table above does.

1. **Which nodes are Ready.** `kubectl get nodes`. A worker `NotReady` with the control plane
   `Ready` is this event. All of them `NotReady` is something else; stop and report.
2. **How long.** Note the time the first worker went `NotReady`. Under five minutes: wait.
3. **Which pods are not Running, and where.**
   `kubectl get pods -A -o custom-columns=NS:.metadata.namespace,NAME:.metadata.name,PHASE:.status.phase,NODE:.spec.nodeName,DELETING:.metadata.deletionTimestamp`
   (no addresses; never `-o wide`), filtered to anything whose PHASE is not `Running` or whose
   DELETING is set (a `Terminating` pod keeps the phase `Running`). Stateful pods stay `Pending` or `Terminating` until their own node
   returns: their volumes are pinned to it. Losing a node removes a share of the substrate, and
   a node loss blocks every chart upgrade at the weight-2 hook.
4. **What the release says.** `helm history <release>`. Note the current revision. Expect no new one. A new one means
   someone rolled; that is a different runbook ([`rolling-a-service.md`](rolling-a-service.md)).
5. **Whether the model host is reachable from where the engines run.** **UNTESTED.** The record
   does not say; do not assume the gear loss took it too.

## §2 Wait

Until every worker is `Ready`. The pods return by themselves. Nothing in the repo supports a
faster manual path, and the 6 December record shows none was needed.

## §3 Recovery read

After the nodes return, ask by name, not by count.

1. **Engines re-registered.** The mesh registrar's log shows a registration per engine; on 6
   December it was 53 from nine engines inside three minutes of their start. Each engine
   registers its Service name, not a pod address, so a pod change does not leave a stale
   endpoint.
2. **Restate.** It restarted, so invocations in flight retry. **A timeout does not cancel an
   invocation** ([[a-timeout-does-not-cancel-a-restate-invocation]]): a question that failed for
   the person can still be running later. Check for orphans before calling it done.
3. **Dagster.** A run in flight when its worker pod dies stays `STARTED` and holds one of the two
   run slots ([[a-dead-worker-holds-a-slot-for-ever]], [[answers-queue-in-dagsters-two-slots]]).
   Look for `STARTED` runs older than the outage. Cancelling one is Chris's call, per run id.
4. **The re-embedding burst.** After a restart the registrar re-embeds roughly 50 to 110 rows on
   the model host, and that host takes one call at a time
   ([[model-host-a-takes-one-call-at-a-time]]), so these queue ahead of any model call for a few
   minutes. Wait for the burst before judging speed.
5. **Postgres.** The pod is re-created and its volume persists; the stored records survive.

## §4 Do not touch

| do not | why |
|---|---|
| run `helm upgrade` or a roll script while any worker is down | the stateful pods cannot schedule, and the weight-2 hook blocks |
| delete a pod, a PVC or a PV, or force-delete a `Terminating` pod | volumes are pinned to a node; the pod returns by itself when the node does |
| restart or scale an engine, the registrar or the gateway by hand | they re-register on their own; a second restart repeats the burst |
| cancel a Restate invocation or a Dagster run without Chris and a run id | an orphan is read, not guessed at ([[a-timeout-does-not-cancel-a-restate-invocation]]) |
| re-prime or re-register edges by hand | re-registering does not retire an edge, and the registrations already refreshed on their own |
| read, describe or dump a Secret or ConfigMap to check it came back | a node loss does not change them; they come back with the release, and §5 is the check |
| send model calls to judge recovery | the burst in §3.4 makes them slow for reasons unrelated to the fault |

## §5 Verification

State the cluster as three facts, each from its authority by name: (1) `kubectl get nodes` lists
every worker `Ready`; (2) `helm history` shows the revision noted in §1 step 4 as the last, unchanged; (3) the
registrar log shows a registration per engine after the engines' start time. Close with
**paste, do not retry**: if a check fails, paste its output; a blind second run destroys the
evidence of the first.

## §6 Errors hit

Not written: no step here was run as a drill, so there are no errors to record. The first person
to run this page adds a row for each.
