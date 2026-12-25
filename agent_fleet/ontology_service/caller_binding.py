"""Engine O binds the caller's identity and grants from the VERIFIED caller, never the request body.

The order (architect, 11-19): in engine O the caller's identity and grants come from the verified
caller, never the request body, including the input-declared pool scoped by the caller's grant.

Pure and dep-free (stdlib only) so it unit-tests without the engine-o import chain; ``main.py``
imports it flatten-aware, as ``recall_guard`` and ``input_declared``.

The rule, in one place:

* The caller is the SDK's ``CallerIdentity`` (``iagent_mesh.transport_auth.current_caller()``).
  Only ``verified=True`` is a caller. Posture is OBSERVE fleet-wide, so a forged, unsigned,
  expired or key-less token is ADMITTED with its CLAIMED subject in ``authz_id`` and
  ``verified=False``: that claimed subject is anonymous here, never a person.
* The grant is what the directory says the verified subject holds (``held_of``). The body may
  NARROW it (``asked``), never widen it: grants = held ∩ asked, or held when nothing was asked.
  Nothing asked means no name was sent. A list that holds only blank names was sent, and matches
  nothing: ``(NO_GRANT,)`` (saf, 2026-12-25: a blank domain never widens a read).
* A body subject is never used for anything but a ``body_identity`` label (absent/same/ignored).

A DECLARED DELEGATION (architect ruling 1b, 11-19): a service acts for a person only by declared
delegation.

* A policy row (``policy/gateway_delegates.yaml``, ``door: engine-o``) names the service and the
  routes it may call on a person's behalf, and nothing else.
* The service authenticates as itself and states whom it acts for (``on_behalf_of``).
* Engine O honours the statement only when the row exists for that service on that route. It then
  binds the PERSON's grants and NONE of the service's own (the service's grants are never looked
  up on that path), and records the call as delegated with both identities (``Binding.via``).
* Without a row the service acts as itself. A statement from a person, from an anonymous or
  unverified caller, or one naming the caller itself, is ignored. So is a statement that is not a
  person: one starting with a non-person prefix (``svc:``, ``pipeline:``, compared casefolded), or
  one containing whitespace or a control character (it could forge an audit line).
"""
from __future__ import annotations

import logging
import os
import time
import unicodedata
from dataclasses import dataclass, replace
from typing import Callable, Iterable, Mapping, Optional

try:
    from agent_fleet.utils.failure_text import failure
except ImportError:  # the engine image is flat
    from utils.failure_text import failure  # type: ignore[no-redef]

logger = logging.getLogger(__name__)

#: The ONE domain sent downstream when the caller holds none. It can never be a real domain
#: (domains are uppercase identifiers), so every "empty entitled_domains = unscoped" site
#: downstream sees a NON-EMPTY scope that matches nothing, while a domain-agnostic predicate
#: (one whose own ``domains`` is empty) still matches. No grant is never unscoped.
NO_GRANT = "-no-grant-"

ANONYMOUS = "anonymous"
PERSON = "person"
SERVICE = "service"


@dataclass(frozen=True)
class Binding:
    subject: str                    # "" when anonymous
    kind: str                       # "person" | "service" | "anonymous"
    grants: tuple[str, ...]         # uppercase, never empty: (NO_GRANT,) when none
    body_identity: str              # "absent" | "same" | "ignored"
    via: str = ""                   # the authenticated service when delegated, else ""
    #: "absent" (no statement) | "delegated" | "not_declared" (a verified service stated a person
    #: and no row covers it) | "ignored" (a statement from a person, an anonymous or unverified
    #: caller, or one naming a svc: or the caller itself)
    delegation: str = "absent"
    #: True when the directory could not be asked. The grant is ``(NO_GRANT,)`` either way; only a
    #: route that gives a reason for its refusal needs to tell this from "holds nothing".
    lookup_failed: bool = False
    #: True when a service stated a person and the delegation rows could not be read. It then acts
    #: as itself ("not_declared"), as with no row; a route that gives a reason tells the two apart.
    delegates_unread: bool = False


class GrantCache:
    """A small TTL cache of ``held_of`` keyed by subject. Failures are NOT cached."""

    def __init__(self, ttl_s: Optional[float] = None, clock: Callable[[], float] = time.monotonic):
        if ttl_s is None:
            try:
                ttl_s = float(os.getenv("ENGINE_O_GRANT_TTL_S", "30"))
            except ValueError:
                ttl_s = 30.0
        self.ttl_s = ttl_s
        self._clock = clock
        self._rows: dict[str, tuple[float, tuple[str, ...]]] = {}

    def get(self, subject: str, held_of: Callable[[str], Iterable[str]]) -> tuple[str, ...]:
        """The subject's held domains; raises whatever ``held_of`` raises (and caches nothing)."""
        now = self._clock()
        if self.ttl_s > 0:
            hit = self._rows.get(subject)
            if hit is not None and now - hit[0] < self.ttl_s:
                return hit[1]
        held = tuple(str(d).strip().upper() for d in held_of(subject) if str(d).strip())
        if self.ttl_s > 0:
            self._rows[subject] = (now, held)
        return held


_DEFAULT_CACHE = GrantCache()

#: The routes a delegate row may name (architect 11-19). validate_policy.ENGINE_O_DELEGATE_ROUTES is
#: a copy, sealed by tests/security/test_gateway_delegates_rail.py.
DELEGATE_ROUTES = ("resolve_instance", "declared_query", "classify_legacy_table")
_DOOR = "engine-o"


def read_delegates(path: Optional[str] = None) -> dict[str, frozenset[str]]:
    """Service -> the routes it may call on a person's behalf: the rows with ``door: engine-o`` in
    the delegates file. Read ON EVERY CALL from env ENGINE_O_DELEGATES_FILE, default
    ``/app/policy/gateway_delegates.yaml``. Rows of any other door are ignored. An absent file is a
    warning, and unreadable YAML, a wrong shape, a malformed row or a missing yaml module an error on
    the log. Each raises, so a route can tell it from "no row"."""
    path = path or os.environ.get("ENGINE_O_DELEGATES_FILE") or "/app/policy/gateway_delegates.yaml"
    try:
        import yaml  # noqa: PLC0415 -- lazy: the module stays stdlib-only
        with open(path, encoding="utf-8") as fh:
            parsed = yaml.safe_load(fh)
        rows = parsed.get("gateway_delegates") if isinstance(parsed, dict) else None
        if not isinstance(rows, list):
            raise ValueError("top level is not a mapping with a `gateway_delegates` list")
        out: dict[str, set[str]] = {}
        for i, row in enumerate(rows):
            if not isinstance(row, dict):
                raise ValueError(f"row {i} is not a mapping")
            if row.get("door") != _DOOR:
                continue
            svc, routes = row.get("service"), row.get("routes")
            if (not isinstance(svc, str) or not svc.strip() or not isinstance(routes, list)
                    or not all(isinstance(r, str) for r in routes)):
                raise ValueError(f"row {i}: `service` is not a non-empty string or `routes` is not a list of strings")
            out.setdefault(svc.strip(), set()).update(r for r in routes if r in DELEGATE_ROUTES)
        return {k: frozenset(v) for k, v in out.items()}
    except FileNotFoundError as exc:
        logger.warning("%s is absent (no delegate): %s", path, failure(exc, "ENGINE_O_DELEGATES_FILE"))
        raise
    except Exception as exc:
        logger.error("%s unreadable, failing closed (no delegate): %s", path,
                     failure(exc, "ENGINE_O_DELEGATES_FILE"))
        raise


def load_delegates(path: Optional[str] = None) -> dict[str, frozenset[str]]:
    """:func:`read_delegates`, with a file that cannot be read as ``{}``: FAILS CLOSED, never raises."""
    try:
        return read_delegates(path)
    except Exception:  # noqa: BLE001 -- fail closed; read_delegates has logged it
        return {}


_SERVICE_DOMAIN_KEYS = {"service", "domains", "granted_by", "ratified_by", "reason"}


def read_service_domains(service: str) -> frozenset[str]:
    """The domains ``service`` may classify legacy tables in when no person is behind the run.

    Only ``/classify_legacy_table`` calls this. The file (``policy/service_classify_domains.yaml``)
    is read ON EVERY CALL from env ENGINE_O_SERVICE_DOMAINS_FILE. It grants domains and nothing
    else: each class is still asked for the service itself. No row is an empty set. A file that is
    absent or cannot be read whole raises: nobody can say then what the service holds."""
    path = (os.environ.get("ENGINE_O_SERVICE_DOMAINS_FILE")
            or "/app/policy/service_classify_domains.yaml")
    import yaml  # noqa: PLC0415 -- lazy: the module stays stdlib-only
    with open(path, encoding="utf-8") as fh:
        parsed = yaml.safe_load(fh)
    rows = parsed.get("service_classify_domains") if isinstance(parsed, dict) else None
    if not isinstance(rows, list):
        raise ValueError("top level is not a mapping with a `service_classify_domains` list")
    held: set[str] = set()
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or set(row) != _SERVICE_DOMAIN_KEYS:
            raise ValueError(f"row {i} does not carry exactly the row's fields")
        named, domains = row["service"], row["domains"]
        if (not isinstance(named, str) or not named.startswith("svc:") or not isinstance(domains, list)
                or not all(isinstance(d, str) and d.strip() for d in domains)):
            raise ValueError(f"row {i}: `service` is not a service or `domains` is not a list of names")
        if named == service:
            held.update(d.strip().upper() for d in domains)
    return frozenset(held)


def _is_person(subject: str) -> bool:
    s = subject.strip()
    return bool(s) and not s.startswith("svc:")


#: Identity prefixes that name a non-person. A pipeline is not a delegate and acts as itself
#: (policy/gateway_delegates.yaml), and a service is never a person, in any case.
NON_PERSON_PREFIXES = ("svc:", "pipeline:")


def _is_stated_person(raw: str) -> bool:
    """Whether an UNVERIFIED statement may name a person: non-empty, no whitespace or control
    character anywhere in the raw value, and no non-person prefix, compared casefolded."""
    if not raw or any(c.isspace() or unicodedata.category(c).startswith("C") for c in raw):
        return False
    return not raw.casefold().startswith(NON_PERSON_PREFIXES)


def _anonymous(body_subject: str) -> Binding:
    return Binding("", ANONYMOUS, (NO_GRANT,), _body_identity(body_subject, ""))


def _body_identity(body_subject: str, subject: str) -> str:
    b = (body_subject or "").strip()
    if not b:
        return "absent"
    return "same" if subject and b.casefold() == subject.casefold() else "ignored"


def bind(caller, *, body_subject: str = "", asked=None,
         held_of: Callable[[str], Iterable[str]],
         cache: Optional[GrantCache] = None,
         on_behalf_of: str = "", route: str = "",
         delegates: Callable[[], Mapping[str, Iterable[str]]] = read_delegates) -> Binding:
    """The caller's binding. ``caller`` is a ``CallerIdentity`` or None; never the body.

    ``on_behalf_of`` is a statement, honoured only for a verified service with a delegate row for
    ``route`` (see the module docstring); ``delegates`` is called only then."""
    stated = (on_behalf_of or "").strip()
    subject = (getattr(caller, "authz_id", None) or "").strip() if caller is not None else ""
    if caller is None or not getattr(caller, "verified", False) or not subject:
        return _with_delegation(_anonymous(body_subject), "ignored" if stated else "absent")

    use_cache = cache or _DEFAULT_CACHE
    sent = [str(d).strip().upper() for d in (asked or ())]
    wanted = [d for d in sent if d]
    kind = PERSON if _is_person(subject) else SERVICE
    via, delegation, who, unread = "", "absent", subject, False
    if stated:
        delegation = "ignored"
        if (kind == SERVICE and _is_stated_person(on_behalf_of or "")
                and stated.casefold() != subject.casefold()):
            try:
                declared = route in set(delegates().get(subject, ()))
            except Exception as exc:  # noqa: BLE001 -- fail closed; log the type only, no values
                logger.warning("delegation rows not read (%s); no delegate", type(exc).__name__)
                declared, unread = False, True
            if declared:
                who, kind, via, delegation = stated, PERSON, subject, "delegated"
            else:
                delegation = "not_declared"

    lookup_failed = False
    try:
        held = set(use_cache.get(who, held_of))
    except Exception as exc:  # noqa: BLE001 -- fail closed; log the type only, no values
        logger.warning("grant lookup failed (%s); binding no grant", type(exc).__name__)
        held, lookup_failed = set(), True

    if sent:  # not `wanted`: a list of only blank names asks for nothing the caller can hold
        seen: set[str] = set()
        grants = []
        for d in wanted:
            if d in held and d not in seen:
                seen.add(d)
                grants.append(d)
    else:
        grants = sorted(held)
    return Binding(who, kind, tuple(grants) or (NO_GRANT,), _body_identity(body_subject, who),
                   via, delegation, lookup_failed, unread)


def _with_delegation(b: Binding, delegation: str) -> Binding:
    return replace(b, delegation=delegation)
