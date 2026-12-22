#!/usr/bin/env python
"""Check that each OWN cross-repo image pin equals what its recorded tag resolves to.

`global.imageDigests` pins images by digest; `global.imageDigestTags` records the tag each OWN
row (`ghcr.io/edgy-solutions/`) was read at. This resolves each tag and compares. A mismatch, a
tag that does not resolve, a missing or stray tag row, or any network or parse error exits
nonzero: an error is never an `ok`. Third-party rows are out of scope by ruling.

READ ONLY AND ANONYMOUS BY CONSTRUCTION: urllib only; GET for the anonymous pull token, HEAD for
the manifest. No credential is read from the environment or a docker config, and the token is
never printed.

    python scripts/check_own_pins_against_tags.py helm/invincible-agent/values.yaml
"""
from __future__ import annotations

import json
import re
import sys
import urllib.error
import urllib.request

import yaml

OWN_PREFIX = "ghcr.io/edgy-solutions/"
REGISTRY = "ghcr.io"
ACCEPT = ", ".join([
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
])
_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")


def _open(request):
    """The one place a network call is made; tests replace it."""
    return urllib.request.urlopen(request, timeout=30)


def resolve(repo: str, tag: str) -> str:
    """Return the digest `repo:tag` resolves to, anonymously. Raises on anything else."""
    token_req = urllib.request.Request(
        f"https://{REGISTRY}/token?scope=repository:{repo}:pull", method="GET")
    with _open(token_req) as resp:
        token = json.loads(resp.read())["token"]
    req = urllib.request.Request(
        f"https://{REGISTRY}/v2/{repo}/manifests/{tag}", method="HEAD",
        headers={"Authorization": f"Bearer {token}", "Accept": ACCEPT})
    with _open(req) as resp:
        status = getattr(resp, "status", 200)
        if not 200 <= status < 300:
            raise ValueError(f"HTTP {status}")
        digest = resp.headers.get("Docker-Content-Digest")
    if not digest or not _DIGEST.match(digest):
        raise ValueError("no usable Docker-Content-Digest")
    return digest


def check(values: dict) -> "tuple[list[str], list[str]]":
    """Return (report lines, failure lines)."""
    g = (values or {}).get("global") or {}
    digests = g.get("imageDigests") or {}
    tags = g.get("imageDigestTags") or {}
    lines: "list[str]" = []
    bad: "list[str]" = []
    for key in sorted(tags):
        if not key.startswith(OWN_PREFIX):
            bad.append(f"{key}: tag row is not an own image")
        elif key not in digests:
            bad.append(f"{key}: tag row has no digest row")
    own = sorted(k for k in digests if k.startswith(OWN_PREFIX))
    if not own:
        # A seal that found nothing to check is not a pass: a renamed key would otherwise go green.
        bad.append(f"no {OWN_PREFIX} row in imageDigests: nothing was checked")
    for key in own:
        tag = tags.get(key)
        if not tag:
            bad.append(f"{key}: own row has no tag in imageDigestTags")
            continue
        recorded = str(digests[key])
        try:
            resolved = resolve(key[len(REGISTRY) + 1:], str(tag))
        except urllib.error.HTTPError as exc:
            bad.append(f"{key}: tag {tag} does not resolve (HTTP {exc.code})")
            continue
        except Exception as exc:  # fail closed: any error is a failure
            bad.append(f"{key}: tag {tag} could not be read ({type(exc).__name__})")
            continue
        rec12, res12 = recorded[7:19], resolved[7:19]
        verdict = "ok" if recorded == resolved else "MISMATCH"
        line = f"{key} {tag} recorded={rec12} resolved={res12} {verdict}"
        lines.append(line)
        if verdict != "ok":
            bad.append(line)
    return lines, bad


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: check_own_pins_against_tags.py <values.yaml>", file=sys.stderr)
        return 2
    try:
        with open(argv[0], encoding="utf-8") as fh:
            values = yaml.safe_load(fh)
        lines, bad = check(values)
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}", file=sys.stderr)
        return 1
    for line in lines:
        print(line)
    for line in bad:
        print(f"FAIL {line}", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
