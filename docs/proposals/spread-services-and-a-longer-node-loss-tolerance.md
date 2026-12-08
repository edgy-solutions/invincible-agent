---
status: proposed; nothing applied. Chris approves any values change; saf reviews for safety.
owner: invincible-agent/lane/01
date: 2026-12-08
directive: >-
  architect, 2026-12-07, via Chris, Lane 1 item 4: "a values proposal to spread services across
  workers and lengthen the node-unreachable tolerance. This is a proposal only; Chris approves
  any values change."
builds-on: the 6 December node-loss record (placed packets), docs/runbooks/losing-the-network-gear.md
  (saf), templates/_helpers.tpl placement helpers
ratifies: nothing. No template, no values file and no cluster object changes with this page.
---

# Spread the services across workers, and stop evicting them after five minutes

**Prepared 2026-12-08. NOTHING APPLIED.** This page proposes two chart settings and the template
plumbing they need. It changes no template and no values file. The values are Chris's to approve.
The safety review is saf's.

## What happened on 6 December, and what eviction did

Times are Z. The source is Lane 1's read-only rebuild from pod and node timestamps and from the
retained logs (placed packets, not committed).

| time | seen |
|---|---|
| about 20:14 | the workers lost contact with the control plane. The first error lines in the logs are from 20:14:51. At least three workers stayed powered. |
| 20:19:49 | five minutes later the node controller evicted the pods: replacements created for the gateway and the supervisor |
| 20:21:00 to 20:21:02 | replacements created for nine engines and the Dagster daemon and webserver |
| 20:21 to 20:51 | every replacement `Pending`: no worker was reachable, so there was nowhere to put it |
| 20:51:23 to 20:51:35 | every worker `Ready` again |
| 20:51:25 to 20:51:56 | the stateful pods re-created on the nodes their volumes are pinned to. Restate restarted. |
| 20:54 to 20:56 | 53 registrations from nine engines |

All the stateless replacements then ran on **one** worker.

Three things follow.

1. **Eviction bought nothing.** A replacement can only start on a reachable node, and none was
   reachable until the originals' nodes came back. The outage would have been the same length
   without eviction.
2. **Eviction caused every restart.** The logs show at least three workers stayed powered.
   Whether every worker did is Chris's to confirm. On a worker that stayed powered, the
   containers were probably still running when it returned. Because they had been evicted, they
   were stopped, and the replacements started cold. That produced the Restate restart, the
   re-registration burst and its re-embedding queue on the model host, and any Dagster run left
   `STARTED` by a dead worker pod.
3. **Eviction piled the replacements onto one worker.** The pending pods were all scheduled
   within seconds of the nodes returning. The chart says nothing about spreading stateless
   pods, so nothing prevented the pile-up. Nothing moves a running pod afterwards, so the
   pile-up lasts until the next roll.

Eviction is per node. Every pod on a node carries the same five-minute toleration, so pods on
the same node share a fate. The eviction came from the cluster's default, not from this chart.

## What the chart says today

- **No tolerations anywhere.** No template or values file sets `tolerations`,
  `tolerationSeconds` or `topologySpreadConstraints`. Every pod gets the cluster's default:
  the `DefaultTolerationSeconds` admission plugin adds a 300-second toleration for
  `node.kubernetes.io/unreachable` and `node.kubernetes.io/not-ready`.
- **The stateful core** (Keycloak, Restate, Weaviate, PostgreSQL, Neo4j, Fuseki; six pod
  templates) sits on `local-path` volumes pinned to a node. It carries
  `invincible-agent.statefulSpreadLabel` and a *preferred* anti-affinity
  (`invincible-agent.statefulSpreadAffinity`, `global.statefulSpread`). MinIO is outside this
  chart.
- **Topaz is pinned too, though it is not in the stateful core.** It is a Deployment with the
  `Recreate` strategy, and it holds a `ReadWriteOnce` claim on the cluster's default storage
  class (`topaz-deployment.yaml`, `topaz-pvc.yaml`). So its volume, and therefore the pod, is
  bound to one node, as the stateful core's are. It includes `avoidStatefulNodes`, so that node
  is a worker, not a stateful node.
- **Every other long-running pod** (14 pod templates: the engines, gateway, supervisor,
  registrar, Dagster daemon and webserver, user code, LiteLLM, Electric, projector, broker,
  frontend) includes `invincible-agent.avoidStatefulNodes`. This *required* node affinity keeps
  it off nodes labelled `global.statefulNodes.labelKey`. Nothing spreads these pods among the
  remaining workers.
- **No PodDisruptionBudget** exists in the chart.

## Proposal 1: a longer node-loss tolerance

Give every long-running pod an explicit toleration for the two node-loss taints. An explicit
toleration replaces the 300-second default for that key.

```yaml
tolerations:
  - key: node.kubernetes.io/unreachable
    operator: Exists
    effect: NoExecute
    tolerationSeconds: <N>      # omitted for the stateful core and Topaz: no limit
  - key: node.kubernetes.io/not-ready
    operator: Exists
    effect: NoExecute
    tolerationSeconds: <N>
```

**Stateless pods: `N` = 3600 proposed.** 6 December lasted about 37 minutes (20:14 to 20:51),
so 3600 seconds would have covered it with room. With 3600, no pod would have been evicted.
When a worker that had stayed powered returned, the pods on it would very probably still have
been running, with no cold start and no re-registration burst. 1800 seconds would *not* have covered 6 December. The number is
Chris's choice.

**Stateful core and Topaz: no limit.** Their volumes are pinned to a node, so a replacement can
only ever run on the same node. Eviction never moves them anywhere. It only turns "the node came
back" into "the pod restarted". Restate's restart on 6 December is the case, if its node stayed powered. Topaz takes the
stateful core's toleration for the same reason, though it keeps its own placement rules. That
makes 7 templates with no limit and 14 with `N`.

**Jobs and CronJobs are left alone.** They are short-lived and re-run by their own controllers
or hooks. A hook Job on a dead node is a separate problem: a roll is already blocked while a
worker is down (see §4 "Do not touch" in `docs/runbooks/losing-the-network-gear.md`).

## Proposal 2: a soft spread for stateless pods

Add a new pod-template label shared by every long-running stateless pod, and a spread
constraint over it:

```yaml
metadata:
  labels:
    iagent.io/spread-group: stateless        # pod template only, NEVER a selector
spec:
  topologySpreadConstraints:
    - maxSkew: 1
      topologyKey: kubernetes.io/hostname
      whenUnsatisfiable: ScheduleAnyway
      labelSelector:
        matchLabels:
          iagent.io/spread-group: stateless
```

- **`ScheduleAnyway`, not `DoNotSchedule`.** With `DoNotSchedule`, a node that is down but
  still listed counts as a domain with zero pods. The skew limit can then never be met, and
  every new pod waits `Pending`: the same wedge `statefulSpreadAffinity` already explains for a
  required rule. `ScheduleAnyway` only scores nodes. It never blocks.
- **Domains.** The scheduler's default node-inclusion policy honours node affinity, so the
  stateful nodes that `avoidStatefulNodes` excludes do not count as domains. Whether
  `nodeTaintsPolicy: Honor` should be set too, so that tainted nodes are not counted either,
  depends on the cluster's Kubernetes version. Check that before applying; it is not assumed
  here.
- **The label goes on the pod template only.** A Deployment's `spec.selector` is immutable, and
  adding the label there breaks `helm upgrade` on the existing release. The stateful helpers
  already carry this rule.

**What spread does not do.** If only one worker is `Ready` when the pods are scheduled, they
all go to it, spread or not. Spread distributes at roll time. It does not prevent the
recovery pile-up. Proposal 1 does, because without eviction there are no replacements to place.
The two complement each other, and Proposal 1 is the one that addresses 6 December.

## Template plumbing (a separate PR, after a ruling)

- Two new helpers in `_helpers.tpl`, following the convention of the existing ones (each
  renders its whole key, and renders nothing when disabled):
  - `invincible-agent.nodeLossTolerations`, taking a flag for the stateful core;
  - `invincible-agent.statelessSpread`, for the constraint. The label goes in through its own
    helper, the same as `statefulSpreadLabel`.
- Include the toleration helper with `N` in the 14 stateless long-running templates, and with no
  limit in the 6 stateful-core templates and Topaz. The spread goes in the 14 only: Topaz cannot
  move, so spreading it means nothing. Neither key is `affinity:`, so nothing has to merge with
  the existing affinity blocks.
- **Off by default in `values.yaml`.** The plumbing PR then renders byte-identical manifests.
  Switching the settings on is a values change, made in the sandbox values file only after
  Chris approves.
- **Two seals.**
  1. With both flags off, the render diff against the current chart is empty.
  2. With both flags on, every one of the 21 templates carries the toleration it should: `N` in
     the 14, no limit in the 7. Each of the 14 also carries the spread, and the new label
     appears in no `selector`.
  Seal 2 is shown to fail against three mutants:
  - `DoNotSchedule` in place of `ScheduleAnyway`;
  - the label added to the selector labels;
  - one template's include dropped.

Proposed values keys:

```yaml
global:
  nodeLoss:
    enabled: false                 # true renders the explicit tolerations
    toleranceSeconds: 3600         # stateless pods; the stateful core and Topaz get no limit
  statelessSpread:
    enabled: false
    maxSkew: 1
```

## What it costs

- **A dead node holds its stateless pods for up to N seconds.** If a worker really dies (power,
  disk) rather than losing the network, its pods are not re-created elsewhere for up to an
  hour, not five minutes. A person can shorten that by deleting the pods on a node known to be
  dead. That is a human step, never an automated one. This is the trade.
- **Every pod restarts on the roll that turns either setting on**, because the pod template
  changes. Any chart release already restarts every pod, because the chart label is in every
  pod. If the change rides a release roll, it adds no restart of its own.
- **One worker partitioned while the others stay reachable: its services are out for up to N,
  not five minutes.** Every `replicas` in `values.yaml` is 1, so each service on that worker has
  no second copy. Today its pods are evicted after 300 s and can start on a reachable worker.
  Under Proposal 1 they stay bound to the partitioned worker for up to N. This is the case where
  eviction helps, and Proposal 1 gives it up. 6 December was the opposite case: no worker was
  reachable, so eviction had nowhere to move anything. Choosing N weighs these two cases against
  each other.
- **A dead node under the Dagster daemon stalls the run queue and the run monitor for up to N.**
  The daemon is a single pod. Until it is evicted, nothing dequeues runs and nothing notices a
  dead run worker.
- **For a pod with no limit, the node going `NotReady` is the only signal.** Such a pod never
  goes `Pending` and is never re-created elsewhere. Anyone watching pods alone sees nothing
  change, so the node is what has to be watched.
- **Dagster runs are covered.** The instance uses `DefaultRunLauncher`
  (`dagster-instance.yaml`), so a run is a subprocess of the user-code pod, and it carries that
  pod's toleration.

## For saf's review

- **Fewer duplicate singletons.** If one worker stays reachable while another is partitioned,
  eviction starts a replacement on the reachable worker while the original may still be running
  on the partitioned one. That makes two Dagster daemons, two supervisors or two registrars.
  This did not happen on 6 December, because no worker was reachable. A longer toleration
  narrows that window. *This is reasoning, not a measurement.*
- **Nothing in the authorization path depends on eviction.** The token issuer (Keycloak) is in
  the stateful core, on its pinned node. The authorizer (Topaz) is pinned by its own volume.
  Under Proposal 1, neither is ever evicted.
- **Availability while the network is down** is unchanged only when every worker is unreachable,
  as on 6 December. When one worker is partitioned, it is worse under Proposal 1 for up to N:
  see "What it costs".

## Asked

1. **Chris:** whether to take Proposal 1, Proposal 2 or both, and the value of `N`.
2. **saf:** a safety read of the trade in "What it costs" and of the points above.
3. **After a ruling:** Lane 1 opens the plumbing PR (off by default, empty render diff). The
   values change follows on Chris's approval, rolled only with his word.
