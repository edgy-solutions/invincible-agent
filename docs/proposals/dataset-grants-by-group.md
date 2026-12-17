# Dataset grants by group

**Status: ACCEPTED, not built** (proposed by Lane 1, 2026-11-23). The architect accepted all four
recommendations in §6 on 2026-11-26, and ruled on Q5 on 2026-12-14. The dag-tools owner confirmed §3
on 2026-11-28. The deployed Topaz was measured following `group#member` on 2026-11-29 (§3.1). The
build is a separate PR (§7).

**Origin.** fin found that a dataset read can be granted only to a user, one row per person. A
team that reads a dataset needs one row per member, and a new member reads nothing until someone
adds their row.

## 1. Where things stand (first read at `c105ed21`, corrected at `3abc76b0`)

- **The manifest.** `dataset` admits only users: `owner: user`, `reader: user`,
  `can_read: reader | owner` (`helm/invincible-agent/templates/topaz-configmap.yaml:159-165`).
  `document` has the same shape.
- **The sync.** `policy/sync/grant_sync.py` reads `asset_grants.yaml`:
  - each row has `subject`, `asset`, `granted_by`, `reason` and `kind` (`dataset` or `document`);
  - each row becomes `<kind>:<asset>#reader@user:<subject>` (`derive_grant_desired`);
  - readback calls `check(kind, asset, "can_read", subject)`.
- **The validator.** `policy/sync/validate_policy.py:1919-1926` calls group grants "a DEFERRED
  design decision (needs a membership-drift audit ruling + manifest `user | group#member` + sync
  support); until then, USERS ONLY across the family". This proposal answers those three needs.
- **The precedent.** Two syncs already grant to groups:
  - `task_grant_sync.py:105-110` (`grant_to_groups`, task audiences);
  - `capability_grant_sync.py:234` (capabilities).

  Both write `subject_type="group", subject_relation="member"`. Neither creates the group object,
  because membership is `topaz_sync`'s, and an empty group would pass readback. The validator's
  `unusable_group_audiences` enforces the 2026-10-10 ruling that a granted group must exist and
  have members.
- **A second writer.** `src/iagent/human_tasks.py:1312,1321` writes dataset reader relations to
  users only. This proposal leaves it user-only.
- **The grant key.** A grant is identified by `(subject, asset, kind)` in three places:
  `policy/sync/grant_sync.py` `_grant_key`, `src/iagent/human_tasks.py` `_grant_key`, and
  `agent_fleet/repository_agent/grant_flow.py` `_row_key`. `union_grants` builds a dictionary on
  that key before `load_grants` sees the rows.

## 2. The proposal

1. **Manifest:** `dataset.reader: user | group#member`. `can_read` is unchanged, so a member of a
   granted group can read.
2. **The grant row:** a row names exactly one of `subject` (a user, as today) or `subject_group` (a
   group). Both, or neither, is MALFORMED and refuses the whole file, as a missing field does today.
   `granted_by` stays required.

   **The grant key gains the group**, in all three functions named in §1. A `subject_group` row has
   no `subject`, so with today's key two groups granted one dataset share `(None, asset,
   "dataset")`: the later row replaces the earlier one with no error, and the seed then prunes the
   first group's read. The key must also keep a user and a group of the same name apart.
3. **The sync:** a `subject_group` row writes `<kind>:<asset>#reader@group:<G>#member`. It does not
   create the group object (the precedent above). Readback checks the relation itself, then
   `can_read` for one current member as a control.
4. **The validator** refuses a group grant when:
   - the group does not exist or has no members (the 10-10 ruling, as `unusable_group_audiences`);
   - any member is a service identity (`svc:`). A service is not a disclosure recipient, so a
     group that contains one would grant the service by a side door. This is the group form of
     `service_identity_recipients`;
   - the group does not carry the marker §6 Q2 describes. The validator requires the marker
     itself. "Holds no cells" does not identify the new kind: `policy/groups.yaml` has 24 groups
     and 11 of them hold no cells (task audiences and capability groups, for example).
5. **Scope:** `dataset` only in the first PR. `document` would follow the same shape (§6 Q1).

## 3. Enforcement: dag-tools needs no change (confirmed)

The only check that enforces a dataset read is dag-tools' central gateway,
`dag_tools/central_gateway/main.py:238` `check_topaz_authz`. It posts `/api/v2/authz/is` with
`permission: "can_read"`. The Rego (`topaz-configmap.yaml:384-390`) calls `ds.check` on
`can_read`, not `check_relation`, so the directory resolves `group#member` once the manifest
admits it.

Nothing else checks a dataset read in Topaz: engine-fin, the BFF and the domain broker do not.
**The dag-tools owner confirmed both points** (2026-11-28): only the central gateway asks, and it
asks for `can_read`. The unused `check_payload` is removed in dag-tools #169, with a seal there. No per-user
decision is cached.

### 3.1 The deployed Topaz follows `group#member`

**The manifest.** The deployed manifest already admits `group#member` on five relations:
`ontology_class.viewer`, `task_audience.actor`, `capability.invoker`, `cell.assumable_by` and
`program.member`. `dataset.reader` is still `user` only, as §1 says.

**The measurement** (2026-11-29, 03:22Z). It used the deployed directory's own `check`: evaluation
only, with no identity used, no token minted and nothing written. For each type it took six objects
whose relation is granted to a group, and asked twice:

- as a member of that group who has no relation of their own to the object;
- as a person with no relation to it, through a group or directly (the control).

Each question was asked of the permission and of the relation.

| type | permission | member, through the group only | non-member (control) |
| --- | --- | --- | --- |
| `task_audience` | `can_act` | allowed, 6 of 6 | refused, 6 of 6 |
| `capability` | `can_invoke` | allowed, 6 of 6 | refused, 6 of 6 |
| `cell` | `can_assume` | allowed, 6 of 6 | refused, 6 of 6 |

`ontology_class` has one relation, and none could be tested.

**What this does not show.** The gateway asks through `/authz/is`, where the Rego calls `ds.check`.
The measurement called the directory's `check` directly. `/authz/is` was not called, because that
would mean asking as a named person. And `dataset` itself holds no group relation until the
manifest line ships. The readback in §2.3 covers the directory's answer for `dataset`. The new seal
in §5 covers the gateway: a member of a granted group reads, and a non-member does not.

## 4. Membership drift and audit

A group grant widens when someone joins the group and narrows when someone leaves, with no change
to `asset_grants.yaml`. That is the point of the change, and it is also the drift the validator's
comment asks to have ruled. Proposed:

- **Revocation follows membership.** Removing a person from the group removes their read at the
  next `topaz_sync`. Removing the row removes the read for every member at the next run of the
  seed, and only then: the seed is the one caller of `grant_sync.run()` that prunes. The others
  (the BFF at startup and engine-r after a merge) only add (ruled 2026-11-16).
- **Revoking one person does not remove what a group gives them.** `POST /access_grants/revoke`
  records the act and deletes the person's own `reader` relation. If a granted group still contains
  them, they can still read, and today the route would answer `revoked: true, removed: true`.
  **Ruled 2026-12-14 (§6 Q5): a revoke never reports success while access remains.** It answers
  "still has access through group X" and names the group. The
  first version does not override the group.
  *Lane 1's additions, not part of the ruling:* if several groups still give access, the answer names
  every one. To keep the rule, the route asks the directory, after the delete, whether the person can
  still read. If that read fails, the answer is not a success.
- **A minted credential outlives the membership by up to 15 minutes.** The broker's credential
  stays valid for its own lifetime (`BROKER_CREDENTIAL_TTL_SEC`, 900 s by default), so a person who
  leaves a group can read until it expires. The delay is the same for a per-user grant today. The
  dag-tools owner raised it.
- **Every grant sync logs who can read.** For each group grant it logs the asset, the group, and
  the member count with a hash of the sorted member list, never the names. A change in the hash
  between syncs is the drift signal.
- **The accountable human stays named.** `granted_by` names who granted the group. Membership
  changes only by a reviewed change to a person's groups in `policy/users.yaml` followed by a
  `topaz_sync`, so every widening has a reviewed commit behind it. The sync is run by hand, or on a
  schedule (hourly by default) where the chart's `topazSeed.enabled` is set. There, a merged
  change takes effect with no further step by a person.

## 5. Tests this changes

- `tests/test_grant_sync.py:83,175,190` and `tests/test_validate_policy.py:3-10,38-46` assert that
  a group name is refused as a phantom user. They change to assert that a group name in `subject`
  is still refused, and that `subject_group` is accepted under the §2.4 guards.
- `tests/test_a_service_identity_is_not_a_disclosure_recipient.py:101,115-124` gains the group arm:
  a group with an `svc:` member is refused.
- **`tests/sandbox_e2e/_seal_asset_read_denied_at_the_gate.py:159-174`.** Its denied subject shares
  a group with the allowed one, so a grant to that group would break the seal's control. If Q2
  admits the existing groups, the seal's case must never grant its own group, and a new arm should
  assert that.
- **New seals:** a member of a granted group can read; a non-member cannot (the control); a removed
  member cannot after `topaz_sync`.
- **The key:** two groups granted one dataset both keep their read, through `union_grants` and a
  pruning run. A user and a group of the same name stay two grants.
- **The marker:** an existing group with no cells and no marker is refused.
- **Revoking one person:** with a granted group that still contains them, the answer is not a
  success and names the group; with two such groups, it names both; with none, it is a success (the
  control); and when the read after the delete fails, it is not a success.

No test pins `dataset` as user-only today.

## 6. Questions for the architect (Q1 to Q4 accepted, 2026-11-26; Q5 ruled, 2026-12-14)

So, for Q1 to Q4: dataset first; (b), a new kind of group that holds no cells; `svc:` members refused; and the
logged count and hash.

1. **Dataset only, or document too?** Lane 1 recommends dataset first and document in a follow-on
   PR, so that each has its own control.
2. **Which groups may be granted?**
   - **(a)** the existing groups, such as `finance-analysts`. No new group is needed, but a dataset
     grant then rides on a group whose membership was chosen for its persona cells.
   - **(b)** a new kind of group that holds no cells and exists only for data access, declared in
     `groups.yaml` with a marker the validator reads.

   Lane 1 recommends (b), so that joining a persona group never widens a data grant by accident.
3. **`svc:` members:** refused (§2.4)? Lane 1 recommends yes.
4. **The drift audit:** is a logged member count and hash at each sync enough, or must a widening
   wait for approval? Lane 1 recommends the log. Membership changes are already reviewed where
   `policy/users.yaml` changes (§4).
5. **Revoking one person who also reads through a group** (raised by gov 2026-12-12). Should the
   revocation override the group, or only say that the group still gives the read? **Ruled by the
   architect, 2026-12-14:** version 1 need not override a granted group, but a revoke must never
   report success while access remains. It answers "still has access through group X" and names the
   group. Removing the person from the group is already a reviewed act, and it is how their read is
   taken away.

## 7. Delivery

- **Chart:** the manifest line, with a `## <next> — not yet cut` CHANGELOG bullet.
- **Code:** `grant_sync.py`, `validate_policy.py`, and the tests in §5.
- **Order:** the manifest must be live before any `subject_group` row is synced. Otherwise the
  directory refuses the relation, and the sync fails loudly. That is safe, but it is noise.
- Implemented as a separate PR once the finance chain clears (the architect, 2026-11-26). §6 Q5 is
  answered. This document is the spec that PR builds from.
