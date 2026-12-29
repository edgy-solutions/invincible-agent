"""The form an address and a domain must have before engine O writes with them.

Both are lists of what is accepted. An address is held to the SDK writer's own pattern for one, so the
rule is written once. Nothing here logs or repeats a value: a refusal is told by the field's name and a
short hash.
"""
from __future__ import annotations

import hashlib
import re

from iagent_mesh.writers.jena import _IRI as _SDK_IRI

INTERNAL = "http://internal/"
# The SDK's pattern reads any Unicode space as a space. With `re.ASCII` it holds to what the grammar for
# an address forbids, and a part number that was ingested with a no-break space stays writable.
_ADDRESS = re.compile(_SDK_IRI, re.ASCII)
# The grammar also forbids the control characters below the space. DEL is refused with them, and a lone
# surrogate cannot be sent at all.
_NEVER = re.compile(r"[\x00-\x20\x7f\ud800-\udfff]")
_DOMAIN = re.compile(r"[A-Za-z0-9_]+")


def is_internal_address(value: str) -> bool:
    """True for one whole address under `http://internal/` that names something below it."""
    return (value.startswith(INTERNAL) and len(value) > len(INTERNAL)
            and _ADDRESS.fullmatch(f"<{value}>") is not None and _NEVER.search(value) is None)


def is_domain_name(value: str) -> bool:
    """True for letters, digits and underscores, the characters a graph's name is built from."""
    return _DOMAIN.fullmatch(value) is not None


def value_sha8(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", "surrogatepass")).hexdigest()[:8]
