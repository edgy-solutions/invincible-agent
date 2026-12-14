#!/usr/bin/env python3
"""Report-only check: does every member of a task audience hold the cell of the case's label?

The live rule (`src/iagent/case_projection.py`: `case_labels`, `task_label_failures`): a task is
withheld from a viewer unless the viewer's cell DOMAINS cover EVERY label of the case,
case-insensitively. The persona half of a cell never gates. A case with no label withholds
nothing. A task audience whose members do not hold the label gets a task nobody can see: the
workflow suspends awaiting an approver who is never shown it.

This module reads DECLARED policy only (the files under `policy/` and each `policy/overlays/*/`)
and mirrors that rule against it. It does not read the live directory, so it says what the files
declare, not what a running deployment holds.

REPORT-ONLY. It never refuses and never sets an exit code: `validate()` and its `errors` are
untouched, and the engine R merge check records the findings in its audit note and merges anyway.
It runs in the tests, in the validator's command line (`validate_policy.py`), and in the Topaz
seed job that runs that command line (off by default). Engine R's merge check calls it too, but
that path has no caller yet: `grant_policy` has no caller outside tests and the agent image does
not copy `policy/sync`, so there it runs in tests only.

WHO IS CHECKED. Only this repository's own policy directory is compared with the baseline. A
deployment with its own policy files gets no check of its own memberships from this change: its
job prints that the check did not run (the overlay's `/work/policy` holds the data files and the
two enum files, with no workflows, triggers or content kinds), and any other directory is
reported without a baseline comparison. The command does not run it on a policy that fails
validation (it prints that, and nothing from the files), and a fallback line names the exception
type only, never its message, because a parser error can carry a value from a data file. It never prints "0 failures" for a tree it could not walk.

Today's failures are a BASELINE (`audience_label_baseline.yaml`, beside this file) that may only
shrink: a failure not in the baseline reads NEW, a baseline row that now passes reads STALE.

Pure and offline: stdlib, yaml and this directory's own modules (`topaz_sync`, `task_grant_sync`),
the same ones `validate_policy.py` imports. Never `src/iagent`: this file ships in the policy tree
and is loaded by file path.

How a label is derived (the walk):
  1. a content kind with `seeds_workflow` names a trigger; the kind's `domain` is that trigger's
     label. A trigger no kind seeds has no kind label.
  2. the trigger's `selection` decision rows' `then`, and then every chaining decision whose
     `after` is a reached workflow, name the workflows reached, transitively (cycles allowed).
  3. a step's labels are the kind's label plus the non-null `classification` of every workflow on
     a route from the trigger to the step's workflow, itself included.
  4. a step's `audience` template matches the `task_grants.yaml` keys it can produce; a `{...}`
     placeholder is one `[^:]+` piece. When several templates match one key, the key belongs to
     the one with the most literal text, so `risk_acceptance_{level_slug}:SUSTAINMENT` does not
     claim the `risk_acceptance_concurrence_*` keys.
  5. members are `grant_to` plus the users of `grant_to_groups`; a member's cells are the domains
     of all of the member's groups' grants, after the same platform-domain expansion `validate`
     applies.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from topaz_sync import PolicyBundle, expand_platform_domains
from task_grant_sync import load_audiences

BASELINE_PATH = Path(__file__).resolve().parent / "audience_label_baseline.yaml"

_PLACEHOLDER = re.compile(r"\{[^{}]*\}")

Triple = tuple[str, str, str]  # (audience key, member id, label)


class BaselineError(Exception):
    """The baseline file is missing, malformed, or has a duplicate row. Named, never skipped."""


# --------------------------------------------------------------------------------- reading


def _yaml(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _roots(policy_dir: Path) -> list[Path]:
    """`policy/` then each `policy/overlays/<name>/`, sorted: one union of declarations."""
    out = [policy_dir]
    ov = policy_dir / "overlays"
    if ov.is_dir():
        out.extend(sorted(p for p in ov.iterdir() if p.is_dir()))
    return out


def _docs(roots: list[Path], sub: str) -> list[dict]:
    docs: list[dict] = []
    for r in roots:
        d = r / sub
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.yaml")):
            doc = _yaml(f)
            if isinstance(doc, dict):
                docs.append(doc)
    return docs


def _audience_templates(node) -> list[str]:
    """Every `audience:` string anywhere under a workflow document (steps may nest)."""
    found: list[str] = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "audience" and isinstance(v, str) and v.strip():
                found.append(v.strip())
            else:
                found.extend(_audience_templates(v))
    elif isinstance(node, list):
        for v in node:
            found.extend(_audience_templates(v))
    return found


def _template_regex(template: str) -> tuple[re.Pattern, int]:
    """(anchored regex, literal length). A `{...}` placeholder is one `[^:]+` piece."""
    parts = _PLACEHOLDER.split(template)
    literal = sum(len(p) for p in parts)
    rx = "[^:]+".join(re.escape(p) for p in parts)
    return re.compile(rf"\A{rx}\Z"), literal


def _rows_then(doc: dict) -> list[str]:
    return [str(r["then"]) for r in (doc.get("rows") or [])
            if isinstance(r, dict) and r.get("then") is not None]


# --------------------------------------------------------------------------------- baseline


def load_baseline(path: Path | None = None) -> set[Triple]:
    """The baseline triples. Missing, malformed or duplicate rows raise `BaselineError`."""
    path = path or BASELINE_PATH
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise BaselineError(f"baseline missing: {path.name}") from None
    except (OSError, yaml.YAMLError) as exc:
        raise BaselineError(f"baseline unreadable: {path.name}: {type(exc).__name__}") from None
    if not isinstance(raw, dict) or set(raw) != {"failures"} or not isinstance(raw["failures"], list):
        raise BaselineError(f"baseline malformed: {path.name} must be a mapping with only `failures:`")
    out: set[Triple] = set()
    for i, row in enumerate(raw["failures"]):
        if (not isinstance(row, dict) or set(row) != {"audience", "member", "label"}
                or not all(isinstance(v, str) and v for v in row.values())):
            raise BaselineError(f"baseline row {i} malformed: needs exactly audience, member, label")
        t = (row["audience"], row["member"], row["label"])
        if t in out:
            raise BaselineError(f"baseline row {i} is a duplicate of an earlier row")
        out.add(t)
    return out


# --------------------------------------------------------------------------------- report


@dataclass
class Report:
    did_not_run: str = ""          # non-empty: why nothing was checked (never "0 failures")
    where: str = ""                # the directory it did not run on; printed by the command, never put in a note
    compared: bool = False         # was the baseline compared (the repo's own policy only)
    failures: list[Triple] = field(default_factory=list)
    no_holder: list[str] = field(default_factory=list)
    new: list[Triple] = field(default_factory=list)
    stale: list[Triple] = field(default_factory=list)
    baseline: list[Triple] = field(default_factory=list)
    # populations (each named and counted, never dropped silently)
    checked: dict[str, list[str]] = field(default_factory=dict)       # template -> audiences checked
    zero_match_templates: list[str] = field(default_factory=list)
    labelless_templates: dict[str, list[str]] = field(default_factory=dict)  # template -> audiences
    unreached_workflows: list[str] = field(default_factory=list)
    unclaimed_keys: list[str] = field(default_factory=list)
    # the inputs of each verdict, for a reader that wants to re-derive one
    labels: dict[str, list[str]] = field(default_factory=dict)        # audience -> labels
    members: dict[str, list[str]] = field(default_factory=dict)       # audience -> member ids
    cells: dict[str, list[str]] = field(default_factory=dict)         # member -> domains held

    def failed_labels(self, audience: str, member: str) -> list[str]:
        return sorted(l for (a, m, l) in self.failures if a == audience and m == member)

    def lines(self, members: bool = False) -> list[str]:
        """The report as text. Every line starts `REPORT`; none is a refusal. New ones first.
        Member ids are printed only when `members` is true: the default names audiences and
        counts, because this runs in a cluster job whose log is wider than the review."""
        if self.did_not_run:
            return [f"REPORT the task-audience check did not run: {self.did_not_run} in {self.where}"]
        out: list[str] = []
        if members:
            for a, m, l in self.new:
                out.append(f"REPORT NEW {a}: member {m} does not hold the cell {l} "
                           f"(not in the baseline: fix the membership)")
            for a, m, l in self.stale:
                out.append(f"REPORT STALE {a}: member {m} now holds {l}: delete the baseline row")
            for a, m, l in self.failures:
                out.append(f"REPORT FAILING {a}: member {m} does not hold the cell {l}")
        else:
            for kind, rows, tail in (("NEW", self.new, "not in the baseline: fix the membership"),
                                     ("STALE", self.stale, "now pass: delete the baseline rows")):
                for (a, l), n in sorted(_count_pairs(rows).items()):
                    out.append(f"REPORT {kind} {a}: {n} member(s) / cell {l} ({tail})")
        n_aud = len({a for a, _, _ in self.failures})
        head = (f"REPORT task-audience cells (report-only): {len(self.failures)} failing "
                f"(audience, member, label) triple(s) in {n_aud} audience(s); "
                f"{len(self.no_holder)} audience(s) with no member holding the cell")
        if self.compared:
            head += f"; baseline {len(self.baseline)}, new {len(self.new)}, stale {len(self.stale)}"
        out.append(head)
        if not self.compared:
            out.append("REPORT no baseline comparison: this policy directory is not this "
                       "repository's own")
        if self.no_holder:
            out.append("REPORT no member holds the cell: " + ", ".join(self.no_holder))
        n_checked = sum(len(v) for v in self.checked.values())
        out.append(f"REPORT audiences checked: {n_checked} across {len(self.checked)} template(s): "
                   + "; ".join(f"{t} = {len(v)}" for t, v in sorted(self.checked.items())))
        out.append(f"REPORT templates matching no task_grants key: {len(self.zero_match_templates)}"
                   + (": " + ", ".join(self.zero_match_templates) if self.zero_match_templates else ""))
        n_free = sum(len(v) for v in self.labelless_templates.values())
        out.append(f"REPORT templates reached whose case carries no label: "
                   f"{len(self.labelless_templates)} ({n_free} audience(s) not checked): "
                   + ", ".join(sorted(self.labelless_templates)))
        out.append(f"REPORT workflows with an audience that no trigger reaches: "
                   f"{len(self.unreached_workflows)}"
                   + (": " + ", ".join(self.unreached_workflows) if self.unreached_workflows else ""))
        out.append(f"REPORT task_grants keys no reached template claims: {len(self.unclaimed_keys)}"
                   + (": " + ", ".join(self.unclaimed_keys) if self.unclaimed_keys else ""))
        return out


def _count_pairs(rows: list[Triple]) -> dict[tuple[str, str], int]:
    out: dict[tuple[str, str], int] = {}
    for a, _m, l in rows:
        out[(a, l)] = out.get((a, l), 0) + 1
    return out


def is_repo_own(policy_dir: Path) -> bool:
    """True only for the policy directory this module ships in (`<repo>/policy`)."""
    return Path(policy_dir).resolve() == Path(__file__).resolve().parent.parent


def audience_label_report(policy_dir: Path, enums_dir: Path,
                          overlay_enums: list[str] | None = None, *,
                          compare_baseline: bool,
                          baseline: Path | None = None) -> Report:
    """Walk the declared policy and return the report. `compare_baseline` has no default: the
    caller says whether this is the repository's own policy (`is_repo_own`); when it is False the
    baseline is not read and `new` / `stale` stay empty. `baseline` is a test seam: production
    callers never pass it, and the default is the file beside this module, never `policy_dir`,
    so a change under review cannot grow its own baseline."""
    policy_dir, enums_dir = Path(policy_dir), Path(enums_dir)
    overlay_enums = overlay_enums or []
    roots = _roots(policy_dir)
    if not (_docs(roots, "workflows") or _docs(roots, "triggers") or _docs(roots, "content_kinds")):
        return Report(did_not_run="no workflow definitions", where=str(policy_dir))
    base = load_baseline(baseline) if compare_baseline else set()

    # ---- the walk: kind -> trigger -> workflows -> step audience templates ----------------
    kind_label: dict[str, set[str]] = {}     # trigger -> the labels of every kind that seeds it
    for doc in _docs(roots, "content_kinds"):
        wf, dom = doc.get("seeds_workflow"), doc.get("domain")
        if isinstance(wf, str) and wf and isinstance(dom, str) and dom:
            kind_label.setdefault(wf, set()).add(dom)
    triggers: dict[str, str] = {}            # trigger -> selection decision id
    for doc in _docs(roots, "triggers"):
        if isinstance(doc.get("trigger"), str):
            triggers[doc["trigger"]] = str(doc.get("selection") or "")
    decisions = _docs(roots, "decisions")
    by_decision = {str(d["decision"]): d for d in decisions if d.get("decision")}
    chain: dict[str, list[str]] = {}         # workflow -> workflows its chaining rows name
    for d in decisions:
        if isinstance(d.get("after"), str):
            chain.setdefault(d["after"], []).extend(_rows_then(d))
    wf_docs = {str(d["id"]): d for d in _docs(roots, "workflows") if d.get("id")}

    def edges(w: str) -> list[str]:
        return [x for x in chain.get(w, []) if x in wf_docs]

    def reach(starts: list[str]) -> set[str]:
        seen: set[str] = set()
        todo = [s for s in starts if s in wf_docs]
        while todo:
            w = todo.pop()
            if w in seen:
                continue
            seen.add(w)
            todo.extend(edges(w))
        return seen

    # ---- templates and the keys they own ------------------------------------------------
    tasks_raw = _yaml(policy_dir / "task_grants.yaml") if (policy_dir / "task_grants.yaml").is_file() else {}
    audiences, _errs = load_audiences(tasks_raw or {})
    by_key = {a.key: a for a in audiences}
    templates: dict[str, tuple[re.Pattern, int]] = {}
    for doc in wf_docs.values():
        for t in _audience_templates(doc):
            templates.setdefault(t, _template_regex(t))
    owner: dict[str, str] = {}               # key -> the one template that claims it
    for key in by_key:
        hits = [(lit, t) for t, (rx, lit) in templates.items() if rx.match(key)]
        if hits:
            owner[key] = max(hits, key=lambda h: (h[0], h[1]))[1]
    owned: dict[str, list[str]] = {t: sorted(k for k, o in owner.items() if o == t) for t in templates}

    # ---- labels per (trigger, workflow); a template's audiences take the union ----------
    key_labels: dict[str, set[str]] = {}
    reached_templates: set[str] = set()
    reached_wfs: set[str] = set()
    for trig, sel in sorted(triggers.items()):
        first = _rows_then(by_decision[sel]) if sel in by_decision else []
        in_trigger = reach(first)
        reached_wfs |= in_trigger
        kl = set(kind_label.get(trig, set()))
        for w in sorted(in_trigger):
            # classifications of every workflow on a route to w: those reached from the trigger
            # that can themselves reach w, w included.
            on_route = {x for x in in_trigger if w in reach([x])}
            labels = set(kl) | {str(wf_docs[x]["classification"]) for x in on_route
                                if wf_docs[x].get("classification")}
            for t in _audience_templates(wf_docs[w]):
                reached_templates.add(t)
                for key in owned.get(t, []):
                    key_labels.setdefault(key, set()).update(labels)

    # ---- members and cells -----------------------------------------------------------------
    def _enum(name: str) -> dict:
        src = policy_dir if name in overlay_enums else enums_dir
        return _yaml(src / name) or {}

    domains_doc = _enum("domains.yaml")
    users_raw = _yaml(policy_dir / "users.yaml") or {}
    groups_raw = _yaml(policy_dir / "groups.yaml") or {}
    groups = groups_raw.get("groups", {})
    domains = expand_platform_domains(list(domains_doc.get("domains", [])),
                                      list(domains_doc.get("platform_domains", [])), groups)
    bundle = PolicyBundle(personas=_enum("personas.yaml").get("personas", []), domains=domains,
                          groups=groups, users=users_raw.get("users", []),
                          retired_users=users_raw.get("retired_users", []) or [])
    group_cells = {g: {gr.domain for gr in spec.grants} for g, spec in bundle.groups.items()}
    user_cells = {u.id: sorted({d for g in u.groups for d in group_cells.get(g, set())})
                  for u in bundle.users}
    in_group: dict[str, list[str]] = {}
    for u in bundle.users:
        for g in u.groups:
            in_group.setdefault(g, []).append(u.id)

    rep = Report(baseline=sorted(base), compared=compare_baseline)
    failures: set[Triple] = set()
    for key in sorted(key_labels):
        a = by_key[key]
        labels = sorted(key_labels[key])
        members = sorted(set(a.grant_to) | {u for g in a.grant_to_groups for u in in_group.get(g, [])})
        rep.members[key] = members
        for m in members:
            rep.cells[m] = user_cells.get(m, [])
        if not labels:
            continue
        rep.labels[key] = labels
        holders = 0
        for m in members:
            held = {d.casefold() for d in user_cells.get(m, [])}
            lacking = [l for l in labels if l.casefold() not in held]
            failures.update((key, m, l) for l in lacking)
            holders += not lacking
        if not holders:
            rep.no_holder.append(key)

    rep.failures = sorted(failures)
    if compare_baseline:
        rep.new = sorted(failures - base)
        rep.stale = sorted(base - failures)
    for t in sorted(reached_templates):
        keys = owned.get(t, [])
        lab = [k for k in keys if rep.labels.get(k)]
        if lab:
            rep.checked[t] = lab
        if keys and len(lab) < len(keys):
            rep.labelless_templates[t] = [k for k in keys if k not in lab]
    rep.zero_match_templates = sorted(t for t, ks in owned.items() if not ks)
    rep.unreached_workflows = sorted(
        w for w, d in wf_docs.items() if _audience_templates(d) and w not in reached_wfs)
    claimed = {k for t in reached_templates for k in owned.get(t, [])}
    rep.unclaimed_keys = sorted(set(by_key) - claimed)
    return rep
