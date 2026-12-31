"""Whom a data-analyst run reads as: a named person counts only when the caller may name them.

Dep-free (stdlib only), like ``outcome.py``: the rule is the part worth pinning, and it is tested
without the FastAPI / Restate / smolagents imports. ``main.py`` verifies the bearer with the SDK and
passes the ``CallerIdentity`` in.

The rule. The body may name a person in ``user_email`` (the entitlement key) and ``user_id`` (the
login's ``sub``).

* It names nobody: the run has no person, whoever called.
* The caller is a verified person and names themselves: the run reads as them, with both values taken
  from the verified token and never from the body. This is a person's ask, which the supervisor
  sends with that person's own token.
* The caller is the verified supervisor and names a person: the run reads as that person.
* Anything else is refused before any model call and before any data is read. An unverified caller
  never names anyone. A service never names itself, the supervisor included, and no other service
  names a person.
"""
from __future__ import annotations

import unicodedata
from typing import Any, Mapping, Optional

#: The one service that may name a person it is not.
SUPERVISOR = "svc:supervisor"

#: Prefixes of an identity that is not a person, compared casefolded.
NON_PERSON_PREFIXES = ("svc:", "pipeline:")

#: What a run that was not accepted answers in ``error``, and the HTTP status the proxy gives it.
CALLER_NOT_ACCEPTED = "caller_not_accepted"
SESSION_EXPIRED = "session_expired"
CALLER_NOT_CHECKED = "caller_not_checked"
HTTP_STATUS = {CALLER_NOT_ACCEPTED: 403, SESSION_EXPIRED: 401, CALLER_NOT_CHECKED: 503}

MESSAGES = {
    CALLER_NOT_ACCEPTED: (
        "The request names a person, and its caller could not be accepted as that person or as "
        "the service that asks for them. No data was read. This is not a decision about anyone's "
        "access to the data."),
    SESSION_EXPIRED: "The login this request was made with has expired. No data was read.",
    CALLER_NOT_CHECKED: (
        "The caller could not be checked, because the login service did not answer. No data was "
        "read."),
}


def bearer_of(value: Any) -> Optional[str]:
    """The token in an ``Authorization`` value, or None when it holds no bearer."""
    if not isinstance(value, str):
        return None
    scheme, _, token = value.strip().partition(" ")
    return (token.strip() or None) if scheme.casefold() == "bearer" else None


def _is_person(name: str) -> bool:
    if any(c.isspace() or unicodedata.category(c).startswith("C") for c in name):
        return False
    return not name.casefold().startswith(NON_PERSON_PREFIXES)


def _accepted(email: Optional[str], sub: Optional[str]) -> dict:
    return {"accepted": True, "email": email, "sub": sub}


def _not_accepted(error: str, why: str) -> dict:
    return {"accepted": False, "error": error, "why": why}


def acting_person(caller: Any, request: Mapping[str, Any]) -> dict:
    """``{"accepted": True, "email", "sub"}`` or ``{"accepted": False, "error", "why"}``.

    Plain JSON, because the handler keeps it as a step of the run. ``why`` is one of a few fixed
    words for the log and holds no name.
    """
    email, sub = request.get("user_email"), request.get("user_id")
    if any(v is not None and not isinstance(v, str) for v in (email, sub)):
        return _not_accepted(CALLER_NOT_ACCEPTED, "malformed_name")
    email, sub = (v if v and v.strip() else None for v in (email, sub))
    if email is None and sub is None:
        return _accepted(None, None)

    who = getattr(caller, "authz_id", None)
    if getattr(caller, "verified", False) is not True or not isinstance(who, str) or not who.strip():
        reason = str(getattr(caller, "reason", ""))
        if reason.endswith("ExpiredSignatureError"):
            return _not_accepted(SESSION_EXPIRED, "expired")
        if reason.endswith("PyJWKClientConnectionError"):
            return _not_accepted(CALLER_NOT_CHECKED, "keys_unavailable")
        return _not_accepted(CALLER_NOT_ACCEPTED, "not_verified")

    # Not a logging field here: `verified` was checked above, so `raw` holds the claims whose
    # signature, issuer, audience and expiry the SDK has verified. The login id is read from
    # them and from nowhere else.
    claims = getattr(caller, "raw", None)
    own_sub = claims.get("sub") if isinstance(claims, Mapping) else None
    if ((email is None or email.casefold() == who.casefold())
            and (sub is None or sub in (own_sub, who))):
        if not _is_person(who):
            return _not_accepted(CALLER_NOT_ACCEPTED, "not_a_person")
        return _accepted(who, own_sub)
    if who != SUPERVISOR:
        return _not_accepted(CALLER_NOT_ACCEPTED, "another_person")
    if any(v == own_sub or not _is_person(v) for v in (email, sub) if v is not None):
        return _not_accepted(CALLER_NOT_ACCEPTED, "not_a_person")
    return _accepted(email, sub)


def answer(verdict: Mapping[str, Any]) -> dict:
    """The engine's answer for a run that was not accepted. It repeats no name."""
    error = verdict["error"]
    body = {"status": "error", "error": error, "message": MESSAGES[error], "sources": []}
    # Only a refusal says so: a lapsed login and a login service that is down are not verdicts.
    return {"refused": True, **body} if error == CALLER_NOT_ACCEPTED else body


def http_status(body: Any, default: int) -> int:
    """The proxy's status for the handler's answer: ``default`` unless the run was not accepted."""
    error = body.get("error") if isinstance(body, Mapping) else None
    return HTTP_STATUS.get(error, default) if isinstance(error, str) else default
