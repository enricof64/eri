# SPDX-License-Identifier: MPL-2.0
"""The circuit breaker in front of every "this document vanished from the source, delete it".

A source that suddenly lists far fewer documents than the index holds is more likely a broken
listing (a mount that did not come up, an answer nobody could parse, a permission change) than
a person deleting most of their archive. Deleting on that guess is the one mistake that cannot be
taken back cheaply: the chunks go, the next pass re-embeds everything.

`stale_verdict` is pure; the sources call it with the counts and skip the deletion on a refusal.
Both thresholds must be exceeded to trip it, so a person who deletes a few files, or a small
archive that is emptied on purpose, still goes through.
"""
from __future__ import annotations

import os


def _num(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return default


def stale_verdict(known: int, stale: int, complete: bool = True) -> tuple[bool, str]:
    """(allowed, reason). `known`: documents the index holds for the source; `stale`: those the
    traversal did not see; `complete`: every listing of the traversal succeeded."""
    if stale <= 0:
        return True, ""
    if not complete:
        return False, "the traversal was not complete"
    max_count = int(_num("INGEST_STALE_MAX_COUNT", 50))
    max_ratio = _num("INGEST_STALE_MAX_RATIO", 0.2)
    if stale > max_count and known > 0 and stale > max_ratio * known:
        return False, (f"{stale} of {known} documents disappeared at once "
                       f"(limit: more than {max_count} and more than {max_ratio:.0%})")
    return True, ""
