"""FOLLOW-ONS: dependent parts offered by the graph, run by code (ADR-0011, revision 2026-12-07).

An action V whose output row has one class-valued grain dimension has a row class K. Each action W
that covers K is a follow-on of V, one hop only. Code runs W once per distinct member of V's rows,
as the person, up to the cap. No model call is made here, and the names here are generic: a row, an
action, a class, a member.
"""
from __future__ import annotations

import asyncio
import dataclasses
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional, Union

import yaml

try:
    from agent_fleet.utils.output_rows import DATASET, PERIOD, OutputRow
    from agent_fleet.utils.reducers import NO_MEMBER_IDENTITY, Counted, Member, Offer, Refused, count, count_offer
except ImportError:  # pragma: no cover - container flat layout
    from utils.output_rows import DATASET, PERIOD, OutputRow  # type: ignore[no-redef]
    from utils.reducers import (NO_MEMBER_IDENTITY, Counted, Member, Offer, Refused,  # type: ignore[no-redef]
                                count, count_offer)

OFFERS_ENV = "FOLLOW_ON_OFFERS"
REDUCTIONS_ENV = "FOLLOW_ON_REDUCTIONS"
_POLICY_ENV = "FOLLOW_ONS_FILE"
DEFAULT_CAP = 20
COMPATIBILITY = "follow_on"


def offers_enabled() -> bool:
    """`FOLLOW_ON_OFFERS` read at CALL time; off unless `true`, `1` or `yes`."""
    return os.getenv(OFFERS_ENV, "").strip().lower() in ("true", "1", "yes")


def reductions_enabled() -> bool:
    """`FOLLOW_ON_REDUCTIONS` read at CALL time; off unless `true`, `1` or `yes`. It gates reducing a
    follow-on's results; it is separate from `FOLLOW_ON_OFFERS`, which gates offering the follow-on."""
    return os.getenv(REDUCTIONS_ENV, "").strip().lower() in ("true", "1", "yes")


@dataclass(frozen=True)
class FollowOnPolicy:
    cap: int
    source: str


def _default_file() -> Optional[Path]:
    """`<repo>/policy/follow_ons.yaml`, found by walking up rather than counting levels."""
    for ancestor in Path(__file__).resolve().parents:
        candidate = ancestor / "policy" / "follow_ons.yaml"
        if candidate.is_file():
            return candidate
    return None


def load_follow_on_policy(path: Union[Path, str, None] = None) -> FollowOnPolicy:
    """The cap. `path`, else `FOLLOW_ONS_FILE` (set and missing raises ValueError), else the shipped
    file, else the default of 20."""
    if path is None:
        raw_path = os.getenv(_POLICY_ENV)
        if raw_path:
            path = Path(raw_path)
            if not path.is_file():
                raise ValueError(f"{_POLICY_ENV}={path} is not a file")
        else:
            path = _default_file()
            if path is None:
                return FollowOnPolicy(DEFAULT_CAP, "default")
    path = Path(path)
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ValueError(f"{path.name}: not readable YAML: {exc}") from None
    if not isinstance(raw, dict) or set(raw) != {"cap"}:
        raise ValueError(f"{path.name}: key `cap`: a mapping holding only `cap` is required, got {raw!r}")
    cap = raw["cap"]
    if isinstance(cap, bool) or not isinstance(cap, int) or cap < 1:
        raise ValueError(f"{path.name}: key `cap`: an integer of at least 1 is required, got {cap!r}")
    return FollowOnPolicy(cap, path.name)


def row_class(row: OutputRow) -> Optional[tuple[str, str]]:
    """(grain dimension name, class IRI) when exactly one non-period grain dimension refers to a
    class; otherwise None. A `dataset` grain, a period and a non-grain dimension never yield one."""
    grain = row.grain
    if not grain or isinstance(grain, str) or grain == DATASET:
        return None
    found = [(name, row.dimensions[name].refers_to[1]) for name in grain
             if name != PERIOD and name in row.dimensions and row.dimensions[name].refers_to[0] == "class"]
    return found[0] if len(found) == 1 else None


def offer_follow_ons(subject_verbs: list[dict], rows: dict[str, OutputRow],
                     walk: Callable[[str], list[dict]]) -> list[dict]:
    """The follow-ons of S, one hop: for each V with a row class K, the verbs `walk(K)` returns that
    are not in S and are reachable from no other V. Order: V's order in S, then the walk's."""
    in_s = {v["verb_iri"] for v in subject_verbs}
    cache: dict[str, list[dict]] = {}
    pairs: list[tuple[dict, str, str, dict]] = []
    for v in subject_verbs:
        row = rows.get(v["output_uri"])
        found = row_class(row) if row is not None else None
        if found is None:
            continue
        key, klass = found
        if klass not in cache:
            cache[klass] = walk(klass)
        for w in cache[klass]:
            if w["verb_iri"] not in in_s:
                pairs.append((v, key, klass, w))
    owners: dict[str, set[str]] = {}
    for v, _key, _klass, w in pairs:
        owners.setdefault(w["verb_iri"], set()).add(v["verb_iri"])
    offered: list[dict] = []
    for v, key, klass, w in pairs:
        if len(owners[w["verb_iri"]]) > 1:
            continue
        offered.append({**w, "compatibility": COMPATIBILITY, "follows": v["verb_iri"],
                        "follow_on_class": klass, "follow_on_key": key})
    return offered


@dataclass(frozen=True)
class Acceptance:
    accepted: list[str]
    refused: list[tuple[str, str]]


def accept(chosen: list[str], follows: dict[str, str]) -> Acceptance:
    """A follow-on is accepted only with its V in `chosen`. Anything else passes; order is kept."""
    accepted: list[str] = []
    refused: list[tuple[str, str]] = []
    for iri in chosen:
        parent = follows.get(iri)
        if parent is None or parent in chosen:
            accepted.append(iri)
        else:
            refused.append((iri, f"follow-on chosen without {parent}"))
    return Acceptance(accepted, refused)


@dataclass
class ForEachResult:
    items: list[dict] = field(default_factory=list)
    total: int = 0
    run: int = 0
    not_run: int = 0
    cap: int = 0
    statement: str = ""
    members_before: int = 0
    members: int = 0


async def for_each(v_rows: list[dict], key: str, run: Callable[[str], Awaitable[dict]], cap: int,
                   per_row_timeout: Optional[float] = None) -> ForEachResult:
    """Run `run(member)` once per distinct non-empty `row[key]`, first `cap` only. `run` is the
    caller's call as the person; nothing here bypasses it."""
    values = [row.get(key) for row in v_rows]
    values = [v for v in values if v not in (None, "")]
    members = list(dict.fromkeys(values))
    chosen = members[:cap]
    items: list[dict[str, Any]] = []
    for member in chosen:
        try:
            answer = await (asyncio.wait_for(run(member), per_row_timeout)
                            if per_row_timeout is not None else run(member))
        except asyncio.TimeoutError:
            items.append({"member": member, "status": "timed_out",
                          "reason": f"no answer within {per_row_timeout}s"})
        except Exception as exc:  # noqa: BLE001 - one member's failure never stops the others
            items.append({"member": member, "status": "error", "reason": f"{type(exc).__name__}: {exc}"})
        else:
            if isinstance(answer, dict) and answer.get("status") == "ok":
                items.append({"member": member, "status": "ok", "answer": answer})
            else:
                items.append({"member": member, "status": "refused", "answer": answer})
    total, ran = len(members), len(chosen)
    not_run = max(total - ran, 0)
    statement = f"{ran} of {total} shown; {not_run} not run (cap {cap})" if not_run else ""
    return ForEachResult(items, total, ran, not_run, cap, statement, len(values), total)


def check_reduction(members: int, cap: int) -> Optional[str]:
    """A reduction over the set is refused when the set is over the cap; never over part of it."""
    if members <= cap:
        return None
    return (f"refused: the set has {members} members, over the cap of {cap}; "
            f"a reduction is never computed over part of the set")


# ---- reducing a follow-on's results -------------------------------------------------------------

_BUILT = ("count",)


def follow_on_reductions(w_row: OutputRow) -> list[Offer]:
    """The reductions offered over W's results, pooled across every member V ran W for. None while
    `FOLLOW_ON_REDUCTIONS` is off, or when W's row has no row class (no class-valued member to count).
    Only `count` is built; it counts W's row-class members, which are IRIs, never an attribute."""
    if not reductions_enabled():
        return []
    rc = row_class(w_row)
    if rc is None:
        return []
    return [count_offer(w_row, rc[0])]


def reduce_follow_on(result: ForEachResult, w_row: OutputRow, reducer: str = "count") -> Union[Counted, Refused]:
    """Reduce the pooled rows of every W answer in `result` (code, never a model). The rules run in the
    order written, and every refusal is whole: a reduction is never computed over part of the set.

    1. the setting is off; 2. the reducer is not built; 3. W's row has no row class; 4. V's set is over
    the cap (for_each leaves a member unrun only then); 5. any member's W did not answer ok refuses
    (each named), unless its refusal reason is one W's row declares in `empty_when`: that member
    contributes zero and is stated (in the row's `empty_text` when it declares one; a refusal whose
    reason is in `not_found_when` is worded by `not_found_text`, never relaying W's message);
    6. an answer is not W's output, or one of its rows has no member IRI; then the members are W's
    row-class values, and the reducer runs."""
    if not reductions_enabled():
        return Refused("off", f"{REDUCTIONS_ENV} is off")
    if reducer not in _BUILT:
        return Refused("not_built", f"reducer {reducer!r} is not built for follow-on results; built: {list(_BUILT)}")
    rc = row_class(w_row)
    if rc is None:
        return Refused("no_row_class", f"{w_row.output} has no class-valued member to reduce over")
    over = check_reduction(result.total, result.cap)
    if over is not None:
        return Refused("over_cap", over)
    def _is_empty(i: dict) -> bool:
        a = i.get("answer")
        return i.get("status") == "refused" and isinstance(a, dict) and a.get("reason") in w_row.empty_when

    empty = [i for i in result.items if _is_empty(i)]
    bad = [i for i in result.items if i.get("status") != "ok" and not _is_empty(i)]
    if bad:
        return Refused("member_failed", "; ".join(_bad_fragment(i, w_row) for i in bad))
    key, _cls = rc
    members: list[Member] = []
    for item in (i for i in result.items if i.get("status") == "ok"):
        answer = item["answer"]
        if answer.get("output_uri") != w_row.output:
            return Refused("wrong_output", f"{item['member']}: answered {answer.get('output_uri')!r}, "
                                           f"not {w_row.output!r}")
        for n, row in enumerate(answer.get("rows") or []):
            iri = row.get(key) if isinstance(row, dict) else None
            if not iri:
                return Refused(NO_MEMBER_IDENTITY, f"row {n} of {item['member']} has no member IRI "
                                                   f"(a remainder or summary row)")
            members.append(Member(iri, None))
    label = w_row.dimensions[key].label
    if not empty:
        return count(members, label=label)
    zero_members = tuple(str(i.get("member")) for i in empty)
    if w_row.empty_text:
        stated = "; ".join(w_row.empty_text.format(part=_part(i.get("member"))) for i in empty)
    else:
        stated = "; ".join(f"0 from {i.get('member')} ({_zero_message(i)})" for i in empty)
    if not members:
        return Counted(0, "count", 0, 0, (), f"0 distinct {label}; {stated}", (), zero_members)
    got = count(members, label=label)
    if isinstance(got, Counted):
        return dataclasses.replace(got, zero_members=zero_members, label=f"{got.label}; {stated}")
    return got


def _part(member) -> str:
    # from V's row, not W's answer, so it is the same for an unknown part and a hidden part
    return str(member).rstrip("/").rsplit("/", 1)[-1]


def _bad_fragment(item: dict, w_row: OutputRow) -> str:
    answer = item.get("answer")
    if (w_row.not_found_text and item.get("status") == "refused" and isinstance(answer, dict)
            and answer.get("reason") in w_row.not_found_when):
        return w_row.not_found_text.format(part=_part(item.get("member")))
    return f"{item.get('member')}: {item.get('status')} ({_why(item)})"


def _zero_message(item: dict) -> str:
    answer = item["answer"]
    msg = answer.get("message")
    return msg if isinstance(msg, str) and msg else str(answer.get("reason"))


def _why(item: dict) -> str:
    if "reason" in item:
        return str(item["reason"])
    answer = item.get("answer")
    if isinstance(answer, dict):
        return str(answer.get("reason") or answer.get("status") or "no reason given")
    return "no answer"
