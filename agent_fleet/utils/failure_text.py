"""What a failed read or call may say: a fixed reason to the caller; kind, type and hash to the log.

An exception's message is written by a driver, a store or a model library, and nothing here limits
what is in it. saf's rulings of 2026-12-24 for engine O: a caller is told one of `REASONS`. A log
line adds the exception's type, the first 8 hex of the sha256 of its message, and the NAME of the
setting that holds the address, never its value. The hash matches a failure with its own repeats and
with nothing else: for a store that could not be reached the driver writes that text on our side, so
the store's log does not hold it.

The reason is read from the exception's type and the exceptions it was raised from, never from the
message. Standard library only: every engine image copies this folder. Sealed for engine O in
`tests/security/test_engine_o_says_a_reason_not_an_exceptions_text.py`.
"""
from __future__ import annotations

import hashlib
import re
import socket
from typing import Any

__all__ = ["REASONS", "STORE_ERROR", "account", "failure", "failure_as", "failure_reason", "read_failure", "read_reason", "sha8"]

#: A connection that was refused, that got no answer in time, whose host name did not resolve, or
#: that failed and does not say how; a store that answered with an error; a model call stopped at its
#: limit; anything else.
REASONS = (
    UNREACHABLE_REFUSED, UNREACHABLE_TIMEOUT, UNREACHABLE_NAME, UNREACHABLE,
    STORE_ERROR, TIMED_OUT, ERROR,
) = ("unreachable_refused", "unreachable_timeout", "unreachable_name", "unreachable",
     "store_error", "timed_out", "error")

#: Matched by class NAME over the exception's bases, so this module imports no driver.
_MODEL_LIMIT = frozenset({"BamlAbortError", "BamlTimeoutError"})
_STORE_ANSWERED = frozenset({"Neo4jError", "HTTPStatusError", "UnexpectedStatusCodeError"})
_NO_ANSWER_IN_TIME = frozenset({"TimeoutError", "TimeoutException", "ReadTimeout", "WeaviateTimeoutError",
                                "ConnectionAcquisitionTimeoutError"})
_NOT_CONNECTED = frozenset({"ConnectionError", "NetworkError", "ConnectError", "ServiceUnavailable",
                            "SessionExpired", "WeaviateConnectionError", "WeaviateStartUpError",
                            "WeaviateGRPCUnavailableError"})
#: Raised while handling the real failure and not `from` it, so the context is the failure too.
_WRAPPERS = frozenset({"WeaviateQueryError"})
#: gRPC says how a call ended in a status code. A code not here is the store's own answer.
_GRPC = {"UNAVAILABLE": UNREACHABLE, "DEADLINE_EXCEEDED": UNREACHABLE_TIMEOUT}

#: `<read>: <ExceptionType>: <message>`, the shape the adapters give a caught exception. Their own
#: fixed sentences have no second part of that form, so those carry a hash and no type.
_CAUGHT = re.compile(r"[^:]+: ([A-Za-z_]\w*): (.*)", re.DOTALL)
_SETTING = re.compile(r"[A-Z][A-Z0-9_]*")
#: The principals that are not a person. A test holds this equal to engine O's `NON_PERSON_PREFIXES`.
_NOT_A_PERSON = ("svc:", "pipeline:")
#: The whole name, so a caller who types `svc:` and then a sentence has it hashed.
_SERVICE = re.compile(f"(?:{'|'.join(_NOT_A_PERSON)})[A-Za-z0-9_.-]+")


def sha8(text: str) -> str:
    """The first 8 hex of the text's sha256: enough to match two lines, never the text."""
    return hashlib.sha256(text.encode("utf-8", "backslashreplace")).hexdigest()[:8]


def account(who: Any) -> str:
    """A person's account as its hash. A service's or a pipeline's identity is not a person's, so it stays.

    A value that is not a string is hashed too: a log line never raises inside a refusal."""
    who = str(who)
    return repr(who) if _SERVICE.fullmatch(who) else f"sha8={sha8(who)}"


def _kind(exc: BaseException, names: set[str]) -> str | None:
    """What `exc` alone says, by its type. None when the type says nothing."""
    carried = getattr(exc, "failure_reason", None)  # set by a raiser that holds no exception to chain
    if carried in REASONS:
        return carried
    if names & _MODEL_LIMIT:
        return TIMED_OUT
    if names & _STORE_ANSWERED:
        return STORE_ERROR
    if isinstance(exc, ConnectionRefusedError):
        return UNREACHABLE_REFUSED
    if isinstance(exc, socket.gaierror):
        return UNREACHABLE_NAME
    if names & _NO_ANSWER_IN_TIME:
        return UNREACHABLE_TIMEOUT
    if names & _NOT_CONNECTED:
        return UNREACHABLE
    if "RpcError" in names and callable(getattr(exc, "code", None)):
        return _GRPC.get(getattr(exc.code(), "name", ""), STORE_ERROR)
    return None


def failure_reason(exc: BaseException) -> str:
    """One of `REASONS`: what a reply may say about `exc`.

    The outermost exception that says something decides, except that a bare `unreachable` looks
    further down for the refusal, the timeout or the name behind it."""
    todo, seen, found = [exc], set(), None
    while todo:
        at = todo.pop(0)
        if id(at) in seen:
            continue
        seen.add(id(at))
        names = {c.__name__ for c in type(at).__mro__}
        says = _kind(at, names)
        if found is None:
            if says not in (None, UNREACHABLE):
                return says
            found = says
        elif says in (UNREACHABLE_REFUSED, UNREACHABLE_TIMEOUT, UNREACHABLE_NAME):
            return says
        behind = [at.__cause__, *getattr(at, "exceptions", ())]
        # httpx hides the socket's own error behind `raise ... from None`. An unrelated exception
        # raised while handling a connection failure is not one, so its context is not read.
        if says == UNREACHABLE or names & _WRAPPERS:
            behind.append(at.__context__)
        todo += [e for e in behind if isinstance(e, BaseException)]
    return found or ERROR


def _line(reason: str, kind: str, message: str, settings: tuple[str, ...]) -> str:
    said = f"reason={reason} type={kind} sha8={sha8(message)}"
    if not settings:
        return said
    # A value handed in by mistake is not printed either.
    return f"{said} setting=" + "|".join(
        s if _SETTING.fullmatch(s) else "not-a-setting-name" for s in settings)


def failure(exc: BaseException, *settings: str) -> str:
    """What a log line may say about `exc`. `settings` NAME where the address is set: one name, or
    each store the read could have failed on."""
    return _line(failure_reason(exc), type(exc).__name__, str(exc), settings)


def failure_as(reason: str, exc: BaseException, *settings: str) -> str:
    """`failure` under a reason the caller took from a fixed list of its own. The type is that of the
    exception `exc` was raised from, if there is one."""
    return _line(reason, type(exc.__cause__ or exc).__name__, str(exc), settings)


def read_reason(result: Any) -> str:
    """One of `REASONS`, for a `MeshResult` that is `failed` or `unreachable`.

    KNOWN LIMIT: the result holds the adapter's sentence and not the exception, so it cannot say how
    a connection failed. `failed` covers a store that answered with an error and, from `Neo4jGraph`,
    one that did not answer, so it is `error` and not `store_error`."""
    return UNREACHABLE if result.outcome == "unreachable" else ERROR


def read_failure(result: Any, *settings: str) -> str:
    """`failure` for a `MeshResult`: the type and the message are read out of the adapter's detail."""
    detail = result.detail or ""
    caught = _CAUGHT.fullmatch(detail)
    kind, message = caught.groups() if caught else ("-", detail)
    return _line(read_reason(result), kind, message, settings)
