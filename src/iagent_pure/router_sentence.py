"""The first sentence of a reply the router could not route, written by the router, not a model.

FAULT I, PART B, RULED 2026-12-28. Rows X-2, X-5, X-6, K-2 and K-5 of the thirty-run binning
each ended at the generalist fallback, and each reply explained the miss as a missing
DATA_ENGINEERING entitlement -- a docs question and a fault-code question among them. The
router had known the real reason all along, in a closed vocabulary; it was dropped at the hand-off
and the generalist's own catalog refusal filled the gap.

THE RULE: when the system does not know, the reply says what it understood, what it looked for,
and that nothing was run. It gives no reason that belongs to a different read.

- `subject_unknown`, `instance_not_found`, `domain_scope_excluded`: the router ABSTAINS. The
  reply is the sentence below and the router's candidates. No generalist runs.
- `no_compatible_verbs`: the generalist is kept -- the subject is known, so a best effort can
  help -- but the reply LEADS with the router's sentence.
- An entitlement reason appears only when the refused read is the one the question routed to.
  A refusal from a search the generalist chose for itself is never the headline; at most it is
  `REFUSED_SEARCH_NOTE`.

The four sentences are read by saf before this merges. They are the router's words, so a
change to any of them is a change to what the system tells a person it did.

Pure: no I/O, no model, no clock.
"""
from __future__ import annotations

from typing import Any, Iterable

#: The three reasons the router answers by itself. The generalist has nothing to stand on for
#: any of them: the subject did not ground, a named thing has no resolver, or every verb that
#: could answer is outside the caller's access.
ROUTER_ABSTAINS = frozenset({"subject_unknown", "instance_not_found", "domain_scope_excluded"})

#: The one reason that still goes to the generalist, behind the router's sentence.
ROUTER_LEADS = frozenset({"no_compatible_verbs"})

#: Every reason this module writes a sentence for.
REASONS = ROUTER_ABSTAINS | ROUTER_LEADS

#: Shown when every read the generalist made was a refused catalog search: the refusal is true,
#: but it belongs to a search the person never asked for, so it is a note and names no domain.
REFUSED_SEARCH_NOTE = (
    "A catalog search tried along the way was outside your access; "
    "it is not what this question asked for."
)

#: How many candidates the abstain names. The rest travel as data on the card.
MAX_NAMED = 5


def _local_name(uri: str) -> str:
    tail = str(uri or "").rstrip("/#")
    for sep in ("#", "/", ":"):
        if sep in tail:
            tail = tail.rsplit(sep, 1)[1]
    return tail


def subject_label(subject_uri: str, candidates: Any = None) -> str:
    """The resolved subject's label: the resolver's own `label` for it when it sent one,
    else the class's local name. Never invented."""
    for c in candidates or []:
        if isinstance(c, dict) and c.get("uri") == subject_uri and str(c.get("label") or "").strip():
            return str(c["label"]).strip()
    return _local_name(subject_uri)


def candidate_labels(candidates: Any) -> list:
    """The resolver's candidates as names a person can say: `label`, else the local name of
    `uri`. Order kept (the resolver's score order); duplicates and blanks dropped."""
    out: list = []
    for c in candidates or []:
        if isinstance(c, dict):
            name = str(c.get("label") or "").strip() or _local_name(c.get("uri") or "")
        else:
            name = str(c or "").strip()
        if name and name not in out:
            out.append(name)
    return out


def first_sentence(reason: str, *, identifier: str = "", subject: str = "") -> str:
    """The router's sentence for `reason`. Raises on a reason outside `REASONS`: a sentence
    guessed for an unknown reason is the generalist's mistake again, one layer up."""
    if reason == "subject_unknown":
        return "I could not tell what this question is about, so nothing was looked up."
    if reason == "instance_not_found":
        # Honest about what happened: nothing here resolves a thing by that name, so no record
        # was "not found" -- no lookup that could have found one was made.
        named = f"'{identifier.strip()}'" if str(identifier or "").strip() else "part of this question"
        return (
            f"I read {named} as the name of one thing, and nothing here can find a thing "
            "by that name. Nothing was run."
        )
    if reason == "no_compatible_verbs":
        about = str(subject or "").strip() or "this subject"
        return (
            f"I took this as a question about {about}, and nothing here answers questions "
            "of that kind yet."
        )
    if reason == "domain_scope_excluded":
        # Names no domain and does not say that anything exists outside the person's access
        # (the 12-19 rule: withheld pages are withheld without notice).
        return "Nothing within your access answers this."
    raise ValueError(f"no router sentence for reason {reason!r}")


def abstain_message(sentence: str, candidates: Iterable[str]) -> str:
    """The whole abstain reply: the sentence, then the candidates if there are any."""
    names = [n for n in candidates if n]
    if not names:
        return sentence
    shown = ", ".join(names[:MAX_NAMED])
    return f"{sentence} The closest things I know of: {shown}. Naming one may route."


def lead_generalist(sentence: str, summary: str, *, refused_reads: Any, sources: Any) -> str:
    """The generalist's reply behind the router's sentence.

    When every read the generalist made was a refused catalog search -- refusals recorded and
    no source collected -- its text can only be that refusal, so it is replaced by the note.
    Otherwise its text follows the sentence unchanged."""
    if refused_reads and not sources:
        return f"{sentence} {REFUSED_SEARCH_NOTE}"
    body = str(summary or "").strip()
    return f"{sentence}\n\n{body}" if body else sentence
