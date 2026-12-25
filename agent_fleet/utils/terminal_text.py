"""What a `TerminalError` may say about a failure it was built from: a fixed reason, never the text.

Restate sends a terminal error's message to its server, which stores it and returns it to whoever
started the invocation. A failed dispatch also copies it into a triage row. The exception underneath
can hold an address, a login service's reply, an asset's name or a caller's words. So a message built
from one carries the reason, the type and the hash (saf's ruling of 2026-12-24 for engine A):

    raise TerminalError(f"step {step.id!r}: status={e.status_code} {said(e)}", status_code=e.status_code)

The status code, the step's id and the NAME of a setting stay. A sentence of our own that repeats no
exception, no reply and no caller's value stays as it is. Which message is which is listed, and held,
in `tests/security/test_engine_a_terminal_errors_say_a_reason.py`.
"""
from __future__ import annotations

import json
import re
from typing import Any

from .artifact_provenance import (
    REASON_ARTIFACT_ABSENT,
    REASON_MALFORMED_POINTER,
    REASON_SCHEMA_ALIEN,
    REASON_STORE_UNREACHABLE,
    REASON_UNPARSEABLE,
)
from .failure_text import REASONS as FAILURE_REASONS
from .failure_text import account, failure_as, failure_reason, sha8

__all__ = ["REASONS", "STEP_REASONS", "account", "cause_of", "got", "refused", "said", "sha8", "unlisted"]

#: Why a step was refused. `StepFailAndRelease` carries one; `cause_of` reads one from a status code.
STEP_REASONS = (
    ACCESS_DENIED, NOT_AUTHORIZED, NOT_ELIGIBLE, REQUEST_REFUSED, UNUSABLE_ENDPOINT, NO_ENDPOINT,
    NO_CREDENTIAL, NO_SUBJECT, NO_IDENTITY, NO_AUDIENCE, NO_OUTCOME, AUTHORIZER_UNAVAILABLE,
    STEP_TIMED_OUT, INVALID_AFTER_WAKE,
) = ("access_denied", "not_authorized", "not_eligible", "request_refused", "unusable_endpoint",
     "no_endpoint", "no_credential", "no_subject", "no_identity", "no_audience", "no_outcome",
     "authorizer_unavailable", "timed_out_not_started_again",
     "grouped_decision_invalid_after_wake")

#: What cortex-bff's register calls its two refusals that an operator can act on.
_REGISTER_REASONS = ("no_entitled_recipients", "no_requester")

REASONS = tuple(dict.fromkeys((
    *FAILURE_REASONS, *STEP_REASONS, *_REGISTER_REASONS, REASON_MALFORMED_POINTER,
    REASON_ARTIFACT_ABSENT, REASON_STORE_UNREACHABLE, REASON_UNPARSEABLE, REASON_SCHEMA_ALIEN)))

_REASON = re.compile(r"\breason=([a-z_]+)")


def said(exc: BaseException, *settings: str) -> str:
    """`reason=… type=… sha8=…[ setting=…]` for `exc`.

    The reason is the one `exc` carries, if it is one of `REASONS`. The type is that of the failure
    `exc` was raised from, because our own wrapper's name says less than the reason does."""
    carried = getattr(exc, "reason", None)
    return failure_as(carried if carried in REASONS else failure_reason(exc), exc, *settings)


def refused(resp: Any) -> str:
    """The same for a reply that refused the request: the register's own code when it is one of ours,
    the status and the hash of the reply."""
    text = str(getattr(resp, "text", "") or "")
    try:
        code = json.loads(text)["detail"]["error"]
    except (ValueError, KeyError, TypeError):
        code = None
    reason = code if code in _REGISTER_REASONS else REQUEST_REFUSED
    return f"reason={reason} status={resp.status_code} sha8={sha8(text)}"


def got(value: Any) -> str:
    """What was given where a non-blank string was needed: its type, never the value."""
    return "a blank string" if isinstance(value, str) and not value.strip() else type(value).__name__


def unlisted(value: Any) -> str:
    """A value that is not on the list it should be from: its type, its length and its hash."""
    text = str(value)
    return f"a value ({type(value).__name__}, length {len(text)}, sha8={sha8(text)})"


def cause_of(step: str, exc: Any) -> str:
    """What a triage row says about the terminal error that ended `step`.

    After a `ctx.run` the handler gets a new error with the message and the status code only, and the
    message may have been stored before this rule. So only a reason from the list is read out of it."""
    status = exc.status_code
    told = _REASON.search(str(exc))
    if told and told[1] in REASONS:
        reason = told[1]
    elif status in (401, 403):
        reason = ACCESS_DENIED
    else:
        reason = REQUEST_REFUSED if 400 <= status < 500 else "error"
    return f"step={step} status={status} reason={reason} sha8={sha8(str(exc))}"
