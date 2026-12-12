"""What engine O keeps for a few seconds within one question, and the settings that turn it on.

Three things use this, each behind its own setting, and each is OFF when its setting is unset:

* `IAGENT_ROUTING_LOOKUP_REUSE_S`: how many seconds a `mesh:resolveInstance` provider's reply is
  kept. One question looks the same name up twice, once for the subject and once for the slot.
  Each step still makes its own decision from the reply.
* `IAGENT_ROUTING_SKIP_KNOWN_SLOT`: the slots model call is skipped when the verb has one spoken
  slot and the subject step already found the one thing the question names.
* `IAGENT_ROUTING_SUBJECT_WITH_INTENT`: the subject's model call starts beside the intent call.

THE KEY IS THE ASKER AND THE QUESTION. `asker_key` is the verified person, a sha256 of their own
bearer, their domains and the question's exact words. With no verified person and bearer there is
no key, and nothing is kept or read. The bearer itself is never kept.

In process and in memory: a restart or a second replica is a miss, and a miss does what the
engine does today. Pure: no import of engine O or the model client.
"""
from __future__ import annotations

import hashlib
import logging
import os
import time
from collections import OrderedDict

_log = logging.getLogger(__name__)

#: The most a provider's reply may be kept, whatever the setting says. The caller's grants are
#: themselves cached for 30 s (`caller_binding.GrantCache`).
LOOKUP_REUSE_MAX_S = 60.0
#: How long /resolve's one named thing waits for /fill_slots. The verb's model call is in between.
NAMED_THING_TTL_S = 120.0
#: How long an early subject call waits for /resolve. Planning is in between.
EARLY_SUBJECT_TTL_S = 120.0


def flag_on(name: str) -> bool:
    """1, true, yes or on. Unset or empty is off; anything else but a plain "off" warns and is off."""
    raw = (os.getenv(name) or "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw not in ("", "0", "false", "no", "off"):
        _log.warning("%s=%r is not 1/true/yes/on; it is OFF", name, raw)
    return False


def seconds(name: str, most: float) -> float:
    """A positive number of seconds, at most ``most``. Unset or empty is 0 (off); a value that is
    not a number from 0 up warns and is off."""
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return 0.0
    try:
        value = float(raw)
    except ValueError:
        value = -1.0
    if not 0 <= value < float("inf"):
        _log.warning("%s=%r is not a number of seconds; it is OFF", name, raw)
        return 0.0
    if value > most:
        _log.warning("%s=%r is over the limit; using %g", name, raw, most)
        return most
    return value


def asker_key(person, authorization: str, domains, query: str):
    """``(person, sha256 of the authorization, domains, query)``, or None when any of the person,
    the authorization or the query is missing. None means: keep nothing and read nothing."""
    if not (person and authorization and query):
        return None
    return (person, hashlib.sha256(authorization.encode()).hexdigest(),
            tuple(sorted(str(d) for d in (domains or ()))), query)


class ShortStore:
    """A bounded dict whose entries expire. The oldest entry leaves first."""

    def __init__(self, maxsize: int = 512, clock=time.monotonic):
        self._max, self._clock = maxsize, clock
        self._items: OrderedDict = OrderedDict()

    def __len__(self) -> int:
        return len(self._items)

    def put(self, key, value, ttl_s: float) -> None:
        now = self._clock()
        for k in [k for k, (until, _) in self._items.items() if until <= now]:
            del self._items[k]
        self._items.pop(key, None)
        self._items[key] = (now + ttl_s, value)
        while len(self._items) > self._max:
            self._items.popitem(last=False)

    def get(self, key):
        """The live value, or None."""
        found = self._items.get(key)
        if found is None:
            return None
        if found[0] <= self._clock():
            del self._items[key]
            return None
        return found[1]

    def take(self, key):
        """The live value, removed, or None."""
        value = self.get(key)
        self._items.pop(key, None)
        return value

    def clear(self) -> None:
        self._items.clear()
