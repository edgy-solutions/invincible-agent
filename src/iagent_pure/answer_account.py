"""The answer's account of what it did and did not answer: one record, one renderer.

Producers fill fields and never write words; `render_account` is the only place a sentence is made
from the record (item 2, ruled 12-12; Lane 1's amendments 1-3). The record is
`{"asks": [...], "conditions": [...], "shown": {"count", "of"} | None}`, built only with
`make_ask` and `make_condition`, which refuse a status or reason outside the vocabulary below, so
a misspelt status is impossible and two records that mean the same thing serialise identically.
Pure: stdlib and typing only, no I/O.
"""
from __future__ import annotations

import copy
from typing import Any, Literal, Optional, get_args

AskStatus = Literal["answered", "not_answered"]
AskReason = Literal["not_planned", "no_match", "engine_empty", "refused", "unreachable"]
ConditionStatus = Literal["applied", "not_applied"]
ConditionReason = Literal["not_extracted", "refused", "not_on_list", "after_cut_off"]

ANSWERED, NOT_ANSWERED = "answered", "not_answered"
NOT_PLANNED, NO_MATCH, ENGINE_EMPTY, REFUSED, UNREACHABLE = (
    "not_planned", "no_match", "engine_empty", "refused", "unreachable")
APPLIED, NOT_APPLIED = "applied", "not_applied"
NOT_EXTRACTED, NOT_ON_LIST, AFTER_CUT_OFF = "not_extracted", "not_on_list", "after_cut_off"

ASK_REASONS: frozenset = frozenset(get_args(AskReason))
CONDITION_REASONS: frozenset = frozenset(get_args(ConditionReason))

#: Codes of two APPLIED conditions: the engine chose the periods because none was asked, and the period a
#: figure to date starts counting from.
WINDOW_DEFAULT, TO_DATE_FROM = "window_default", "to_date_from"

_PERIOD_SLOTS = {"window", "period", "periods", "as_of_period", "fiscal_period"}


def make_ask(ask, status, reason=None, detail=None, task=None, slot=None, spoken=None) -> dict:
    if status not in get_args(AskStatus):
        raise ValueError(f"ask status {status!r} is not in the vocabulary")
    if status == ANSWERED:
        if reason is not None:
            raise ValueError("an answered ask carries no reason")
    elif reason not in ASK_REASONS:
        raise ValueError(f"ask reason {reason!r} is not in the vocabulary")
    return {"ask": ask, "status": status, "reason": reason, "detail": detail,
            "task": task, "slot": slot, "spoken": spoken}


def make_condition(slot, spoken, status, reason=None, periods=None, detail=None, code=None) -> dict:
    if status not in get_args(ConditionStatus):
        raise ValueError(f"condition status {status!r} is not in the vocabulary")
    if status == APPLIED:
        if reason is not None:
            raise ValueError("an applied condition carries no reason")
    elif reason not in CONDITION_REASONS:
        raise ValueError(f"condition reason {reason!r} is not in the vocabulary")
    return {"slot": slot, "spoken": spoken, "status": status, "reason": reason,
            "periods": list(periods) if periods is not None else None,
            "detail": detail, "code": code}


def _spoken_text(spoken) -> Optional[str]:
    if isinstance(spoken, (list, tuple)):
        s = ", ".join(str(x) for x in spoken)
    elif isinstance(spoken, (str, int, float)) and not isinstance(spoken, bool):
        s = str(spoken)
    else:
        return None
    return s if s.strip() else None


def conditions_from_refused_slots(records: list) -> list:
    out = []
    for r in records or []:
        if not isinstance(r, dict):
            continue
        spoken = _spoken_text(r.get("spoken"))
        if spoken is None:
            continue
        reason = r.get("reason")
        if r.get("stage") == "not_extracted":
            mapped = NOT_EXTRACTED
        elif reason in ("not_on_list", "bare_string_for_list"):
            mapped = NOT_ON_LIST
        else:
            mapped = REFUSED
        out.append(make_condition(r.get("name"), spoken, NOT_APPLIED, mapped,
                                  code=None if reason is None else str(reason)))
    return out


def _norm_periods(w) -> Optional[list]:
    if isinstance(w, list):
        return [str(x) for x in w]
    if isinstance(w, dict):
        p = w.get("periods")
        if isinstance(p, list):
            return [str(x) for x in p]
        for a, b in (("from", "to"), ("start", "end"), ("first", "last")):
            if a in w or b in w:
                return [str(w[k]) for k in (a, b) if w.get(k) is not None]
        return None
    if isinstance(w, str):
        return [w]
    return None


def window_from_envelope(data) -> Optional[dict]:
    if not isinstance(data, dict) or not data.get("window_source"):
        return None
    return {"source": data.get("window_source"),
            "periods": _norm_periods(data.get("window")),
            "asked": data.get("window_asked"),
            "note": data.get("window_note"),
            "to_date_from": data.get("to_date_from"),
            "to_date_through": data.get("to_date_through")}


def window_refusal(data) -> Optional[dict]:
    if not isinstance(data, dict):
        return None
    code = data.get("window_refused")
    if not isinstance(code, str) or not code:
        return None
    asked = data.get("asked") or []
    if isinstance(asked, str):
        asked = [asked]
    return {"code": code, "asked": [str(a) for a in asked],
            "message": data.get("message") or data.get("reason")}


def shown_from(data) -> Optional[dict]:
    rows = data.get("rows") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return None
    rows = [r for r in rows if isinstance(r, dict)]
    others = [r for r in rows if r.get("node_kind") == "other"]
    if not others:
        return None
    ranked = [r for r in rows if r.get("node_kind") != "other"]
    of = len(ranked) + sum(len(o.get("members") or []) for o in others)
    return {"count": len(ranked), "of": of}


def _is_period_slot(slot) -> bool:
    s = str(slot or "")
    return s in _PERIOD_SLOTS or "period" in s


def reply_is_empty(expert_response) -> bool:
    """True exactly when presentation's deterministic document path would write
    "No content available." for this reply (`_render_document_deterministic`).

    Mirrors that reading without importing it. There, a reply's summary/summary_text, its
    structured_data (zero rows is NOT empty) and, failing both, any other top-level key (flat
    content) are each rendered; a non-empty dict always has one of them, so the placeholder is
    written only for a non-dict or `{}`, and that is all this checks. One deliberate departure:
    a docs reply that carries its own structure beside the markdown (non-empty `pages`, or
    `abstained` literally True: `_docs_explanation_passthrough`) is an answer, and its keys are
    flat content here, so it is not empty even though its markdown is the placeholder.

    Reads only whether the reply has content at all, so it cannot tell the person more than the
    reply's own rendered content does.
    """
    if not isinstance(expert_response, dict):
        return True
    return not expert_response


def abstain_entry(sub_query, slot, spoken, refused_slots: Optional[list] = None,
                  task: Optional[int] = None) -> dict:
    """A slot abstain's entry. Depends ONLY on (sub_query, slot, spoken) and the refused-slot
    conditions: never on found, options, counts, scope or reason, which could tell a name that
    matched nothing from one that was withheld."""
    return {"asks": [make_ask(sub_query, NOT_ANSWERED, NO_MATCH, task=task,
                              slot=slot or None, spoken=spoken or None)],
            "conditions": conditions_from_refused_slots(refused_slots or []),
            "shown": None}


def account_entry(result: dict, refused_slots: Optional[list] = None,
                  task: Optional[int] = None) -> dict:
    result = result if isinstance(result, dict) else {}
    conditions = conditions_from_refused_slots(refused_slots or [])
    er = result.get("expert_response") or {}
    if not isinstance(er, dict):
        er = {}
    sub_query = result.get("sub_query")
    ask = None
    wr = window_refusal(er)
    if wr is not None:
        asked_text = ", ".join(wr["asked"]) or None
        existing = next((c for c in conditions if c["slot"] == "window"), None)
        if existing is not None:
            existing["detail"], existing["code"] = wr["message"], wr["code"]
        else:
            conditions.append(make_condition("window", asked_text, NOT_APPLIED, REFUSED,
                                             detail=wr["message"], code=wr["code"]))
        ask = make_ask(sub_query, NOT_ANSWERED, REFUSED, task=task)
    else:
        w = window_from_envelope(er)
        if w is not None:
            # The engine's own sentence on the periods it used, kept for the person to read.
            note = w["note"] if isinstance(w["note"], str) and w["note"].strip() else None
            if w["source"] == "default":
                if w["periods"]:
                    for c in conditions:
                        if c["status"] == NOT_APPLIED and _is_period_slot(c["slot"]):
                            c["periods"] = list(w["periods"])
                unread = er.get("window_phrases_unread")
                if isinstance(unread, str) and unread and not any(
                        c["status"] == NOT_APPLIED and _is_period_slot(c["slot"]) for c in conditions):
                    # The engine could read no period phrase, so one may have been said and lost unseen.
                    # Recorded even when the question named no period (the engine cannot tell), so by this
                    # `code` it is NOT a count of dropped phrases; render_account words it by the same code.
                    conditions.append(make_condition("window", None, NOT_APPLIED, REFUSED,
                                                     periods=w["periods"], detail=unread,
                                                     code="window_phrases_unread"))
                if note and not any(
                        c["status"] == NOT_APPLIED and _is_period_slot(c["slot"]) for c in conditions):
                    conditions.append(make_condition("window", None, APPLIED, periods=w["periods"],
                                                     detail=note, code=WINDOW_DEFAULT))
            elif w["source"] == "asked":
                asked = w["asked"]
                if isinstance(asked, (list, tuple)):
                    asked = ", ".join(str(a) for a in asked)
                conditions.append(make_condition("window", asked, APPLIED, periods=w["periods"], detail=note))
            start = w["to_date_from"]
            if isinstance(start, str) and start:
                # The window says which periods are shown, not where a figure to date starts counting.
                through = w.get("to_date_through")
                span = [start, through] if isinstance(through, str) and through else [start]
                conditions.append(make_condition("window", None, APPLIED, periods=span, code=TO_DATE_FROM))
    if ask is None:
        if er.get("status") == "engine_unreachable":
            ask = make_ask(sub_query, NOT_ANSWERED, UNREACHABLE, task=task)
        elif er.get("refused") is True:
            ask = make_ask(sub_query, NOT_ANSWERED, REFUSED, task=task)
        elif reply_is_empty(er):
            ask = make_ask(sub_query, NOT_ANSWERED, ENGINE_EMPTY, task=task)
        else:
            ask = make_ask(sub_query, ANSWERED, task=task)
    return {"asks": [ask], "conditions": conditions, "shown": shown_from(er)}


def account_from_results(results: list) -> dict:
    asks: list = []
    conditions: list = []
    shows: list = []
    for i, r in enumerate(results or []):
        acc = r.get("account") if isinstance(r, dict) else None
        if isinstance(acc, dict) and all(k in acc for k in ("asks", "conditions", "shown")):
            entry = copy.deepcopy(acc)
        else:
            entry = account_entry(r, [], task=i)
        for a in entry["asks"]:
            a["task"] = i
        for c in entry["conditions"]:
            if c["status"] == APPLIED:
                c["task"] = i   # which ask the periods belong to, for the renderer
        asks.extend(entry["asks"])
        conditions.extend(entry["conditions"])
        if entry["shown"]:
            shows.append(entry["shown"])
    if not shows:
        shown = None
    elif len(shows) == 1:
        shown = shows[0]
    else:
        shown = {"count": sum(s["count"] for s in shows), "of": sum(s["of"] for s in shows)}
    return {"asks": asks, "conditions": conditions, "shown": shown}


def _stop(s: str) -> str:
    s = str(s).rstrip()
    return s if s.endswith((".", "!", "?")) else s + "."


def _applied_text(c: dict) -> Optional[str]:
    """The words of an applied condition: only where the engine said which periods it used."""
    if c.get("code") == TO_DATE_FROM and c.get("periods"):
        p = c["periods"]
        if len(p) > 1:
            return f"Figures to date count from {p[0]} through {p[1]}."
        return f"Figures to date count from {p[0]}."
    said = str(c.get("detail") or "").strip()
    return _stop(said[0].upper() + said[1:]) if said else None


def _applied_lines(account: dict) -> list:
    """Each applied condition's words once. In an answer to several asks, a line that is not true of every
    answered ask names the ones it belongs to."""
    tasks_of: dict = {}
    for c in account.get("conditions") or []:
        text = _applied_text(c) if c.get("status") == APPLIED else None
        if text:
            tasks_of.setdefault(text, set()).add(c.get("task"))
    answered = {a.get("task"): str(a.get("ask") or "").rstrip("?.! \t\r\n")
                for a in account.get("asks") or [] if a.get("status") == ANSWERED}
    lines = []
    for text, tasks in tasks_of.items():
        names = [answered[t] for t in answered if t in tasks and answered[t]]
        if len(answered) > 1 and names and not tasks >= set(answered):
            text = text.rstrip(".") + " (for " + " and ".join(f'"{n}"' for n in names) + ")."
        lines.append(text)
    return lines


def render_account(account: dict) -> str:
    lines: list = []
    for c in account.get("conditions") or []:
        if c.get("status") != NOT_APPLIED:
            continue
        spoken = c.get("spoken")
        periods = c.get("periods")
        subject = f'"{spoken}"' if spoken else f"The {c.get('slot')}"
        if periods and c.get("code") == "window_phrases_unread":
            span = periods[0] if len(periods) == 1 else f"{periods[0]} to {periods[-1]}"
            lines.append(f'This covers {span}. {_stop(c["detail"])}')
        elif periods:
            span = periods[0] if len(periods) == 1 else f"{periods[0]} to {periods[-1]}"
            lines.append(f"This covers {span}; {subject[0].lower() + subject[1:] if not spoken else subject} was not applied.")
        elif c.get("detail"):
            lines.append(f'{subject} was not applied: {_stop(c["detail"])}')
        else:
            lines.append(f"{subject} was not applied.")
    lines.extend(_applied_lines(account))
    sh = account.get("shown")
    if sh:
        lines.append(f"Showing {sh['count']} of {sh['of']}.")
    for a in account.get("asks") or []:
        if a.get("status") != NOT_ANSWERED:
            continue
        reason = a.get("reason")
        ask = str(a.get("ask") or "").rstrip("?.! \t\r\n")
        slot = str(a.get("slot") or "").removesuffix("_id").replace("_", " ")
        na = f"Not answered: {ask}." if ask else "Not answered."
        if reason == NO_MATCH and slot and a.get("spoken"):
            lines.append(
                f"{na} No {slot} matched '{a['spoken']}'; nothing was "
                "searched, so this says nothing about what the documents contain.")
        elif reason == NO_MATCH and slot:
            lines.append(
                f"{na} No {slot} was named that could be matched; nothing was "
                "searched, so this says nothing about what the documents contain.")
        elif reason == ENGINE_EMPTY:
            lines.append(
                f"{na} The search ran but returned nothing to show; this does "
                "not mean there is nothing to find.")
        elif reason == UNREACHABLE:
            continue
        elif reason == REFUSED and not a.get("detail"):
            continue
        else:
            line = na
            if a.get("detail"):
                line += " " + _stop(a["detail"])
            lines.append(line)
    seen: set = set()
    out = []
    for ln in lines:
        if ln not in seen:
            seen.add(ln)
            out.append(ln)
    return "\n".join(out)


def attach_account(payload: Any, account: dict, text: str) -> None:
    """Put the account on the payload: the record always, the words only when there are some.

    Never adds a component or a key to one (the re-run path refuses more than one archetype):
    the text joins the first component that already carries `markdown_content`, and is also
    carried top-level as `account_text` for payloads whose components have none.
    """
    if not isinstance(payload, dict):
        return
    payload["account"] = account
    if not text:
        return
    payload["account_text"] = text
    for comp in payload.get("components") or []:
        if isinstance(comp, dict) and isinstance(comp.get("markdown_content"), str):
            comp["markdown_content"] = comp["markdown_content"] + "\n\n" + text
            break
