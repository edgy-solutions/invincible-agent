"""The reader binding — one named operation over one HTTP call. NOT a driver.

**THIS IS WHAT KEEPS engine-docs THE FIRST ENGINE BORN WITHOUT A DRIVER.** It holds an `httpx`
call to a named operation on engine-o, which is the substrate's one legitimate reader. There is no
query in it, no query language, and no connection to a store — the subject goes out, rows come
back, and what runs against Jena runs inside the service that owns that read.

**THE OPERATION IS ENGINE-O'S; THE PROTOCOL IS THIS ENGINE'S.** `reads.DocPageReader` was written
as the first consumer's contract before any implementation existed, and this class is the thin
thing that satisfies it. If the two ever disagree, the seam is here — one file, one method — which
is the whole reason the Protocol was written down separately.

── WHAT ARRIVES AND WHAT THIS CONVERTS ────────────────────────────────────────────────────────
The wire carries `explains` as a JSON array; `PageRow.explains` is a tuple, because a row that a
caller can mutate is a row two callers can disagree about. That conversion is this file's only
transformation, and it is a shape change rather than a content one — nothing here reinterprets a
value, which is the same discipline `body_store` follows for bytes.

── EMPTY IS AN ANSWER, AND THAT IS LOAD-BEARING ───────────────────────────────────────────────
`count: 0` with `200` is the corpus saying nothing explains this subject yet. It returns `[]`, the
verb abstains naming the subject, and nothing raises. An engine that treated it as an error would
turn the honest and common state of a young corpus into a failure.
"""
from __future__ import annotations

import logging
import os
from contextvars import ContextVar
from typing import Any, Optional

from fastapi import Request

try:  # flat in the image (/app), packaged in the repo — runbook §5, FLAT FIRST.
    from reads import PageRow
except ImportError:  # pragma: no cover — exercised by the flat-layout check
    from agent_fleet.docs_agent.reads import PageRow


class ReaderUnavailable(Exception):
    """The operation could not be reached, or answered in a shape this engine cannot read.

    DISTINCT FROM AN EMPTY ANSWER, which is not an error at all. Collapsing the two would make
    "nothing explains this" and "the corpus could not be consulted" render identically — and the
    second is the one where a reader should be told to come back, not told there is no page.
    """


# ── THE PERSON'S BEARER (ruled 2026-11-19, the relay conditions) ─────────────────────────────────
# engine-o gates every page on the VERIFIED caller, so the page read must carry the person.
#   (a) relayed ONLY to ONTOLOGY_SERVICE_URL, ONLY on POST /page_for_subject, only for the request
#       it arrived on;
#   (b) never logged, never in exception text or a returned detail, never stored on the reader or
#       a module global: it lives in a request-scoped ContextVar and nowhere else;
#   (c) a 401 from engine-o on a relayed call is an EXPIRED SESSION, never an abstain, an empty
#       list or an anonymous retry;
#   (d) with no inbound bearer there is NO call: the answer is the 401 below, never an invented
#       or service token.
# The header is passed through BYTE-FOR-BYTE as it arrived.
_INBOUND_AUTHORIZATION: ContextVar[str] = ContextVar("engine_docs_inbound_authorization", default="")

_NO_SESSION = "there is no session to read as; sign in and ask again"
_SESSION_EXPIRED = "the person's session has expired; sign in again"

_log = logging.getLogger("engine-docs.reader")


async def capture_docs_inbound_authorization(request: Request) -> None:
    """App-level dependency: remember THIS request's Authorization header, as received."""
    _INBOUND_AUTHORIZATION.set(request.headers.get("Authorization") or "")


def _inbound_token_present(header: str) -> bool:
    """True when the header carries a non-empty credential (`Bearer ` alone does not)."""
    parts = header.split(" ", 1)
    token = parts[1] if len(parts) == 2 and parts[0].lower() == "bearer" else header
    return bool(token.strip())


class ReaderSessionRefused(Exception):
    """The person's session cannot be read as: none arrived, or engine-o said it has expired.

    NOT `ReaderUnavailable`: the corpus was not consulted as anybody, and the answer is a 401, never
    an abstain, an empty list or an anonymous read. `message` is a constant, never an upstream text."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class OntologyDocPageReader:
    """`reads.DocPageReader` over `POST /page_for_subject`."""

    def __init__(self, *, base_url: Optional[str] = None, client: Any = None,
                 timeout_s: float = 10.0):
        self.base_url = (base_url or os.environ.get("ONTOLOGY_SERVICE_URL", "")).rstrip("/")
        self._client = client
        self.timeout_s = timeout_s

    def _post(self, path: str, body: dict) -> dict:
        if self._client is not None:
            return self._client.post(path, body)
        if not self.base_url:
            raise ReaderUnavailable(
                "ONTOLOGY_SERVICE_URL is unset, so there is no operation to call. The engine will "
                "refuse rather than answer from nothing.")
        import httpx

        # (a) the person's bearer goes ONLY to ONTOLOGY_SERVICE_URL and ONLY to /page_for_subject.
        relay = (path == "/page_for_subject"
                 and self.base_url == os.environ.get("ONTOLOGY_SERVICE_URL", "").rstrip("/"))
        headers: dict[str, str] = {}
        if relay:
            inbound = _INBOUND_AUTHORIZATION.get()
            if not _inbound_token_present(inbound):
                raise ReaderSessionRefused(_NO_SESSION)  # (d) no bearer, no call
            headers["Authorization"] = inbound  # byte-equal to what arrived; never minted
        try:
            r = httpx.post(f"{self.base_url}{path}", json=body, timeout=self.timeout_s,
                           **({"headers": headers} if headers else {}))
            if relay and r.status_code == 401:
                raise ReaderSessionRefused(_SESSION_EXPIRED)  # (c)
            r.raise_for_status()
            return r.json()
        except ReaderSessionRefused:
            raise
        except Exception as exc:  # noqa: BLE001 — httpx raises a family; the class is the point
            # (b) the class name only: an exception's text can carry a request line or a header.
            name = type(exc).__name__
            _log.warning("page_for_subject read failed: %s", name)
            raise ReaderUnavailable(
                f"the page read failed ({name}). The corpus could not be consulted, "
                f"which is a different answer from 'nothing explains this'.") from None

    def page_for_subject(self, subject_iri: str) -> list[PageRow]:
        """Pages whose `mesh:explains` includes the subject, in the order the operation returned.

        **THE ORDER IS NOT RE-SORTED HERE, ON PURPOSE.** Ordering is the operation's job and its
        precedence is ruled; a client that re-sorted would silently override a rule it cannot see
        the inputs to. Today the operation reports every page tied, which is exactly why the
        engine renders them all.

        **`audience` IS SENT AS `null` AND THAT IS NOT A PLACEHOLDER.** No persona reaches this
        engine on the direct-dispatch route, so there is nothing honest to put there; sending a
        guess would make the operation order by an audience nobody asserted. The field is in the
        body because the operation accepts it and because the day a persona arrives, the change is
        this one line rather than a new call shape.
        """
        payload = self._post("/page_for_subject", {"subject": subject_iri, "audience": None})
        if not isinstance(payload, dict) or "pages" not in payload:
            raise ReaderUnavailable(
                f"the operation answered without a `pages` key: {str(payload)[:200]}. That is an "
                f"instrument failure and must not be read as an empty corpus.")

        rows: list[PageRow] = []
        for p in payload["pages"]:
            missing = [f for f in ("iri", "title", "doc_kind", "audience_hint", "source",
                                   "body_sha") if f not in p]
            if missing:
                raise ReaderUnavailable(
                    f"a page row is missing {missing}. The engine asserts a sha before it renders, "
                    f"so a row without one cannot be served and must not be silently dropped.")
            rows.append(PageRow(
                iri=p["iri"], title=p["title"], doc_kind=p["doc_kind"],
                audience_hint=p["audience_hint"], source=p["source"], body_sha=p["body_sha"],
                explains=tuple(p.get("explains") or ()),
            ))
        return rows
