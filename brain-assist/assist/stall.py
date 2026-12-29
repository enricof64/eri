# SPDX-License-Identifier: MPL-2.0
"""Stall detection for loops that keep failing the same way (crews' review loop).

An attempt that fails is described by a short text (the reviewer's objection, a failing check). Attempts whose
significant words are (nearly) the same are ONE approach: they share an `approach_key` (a short hash of the first
member's word set, the same idea as the agent ledger's label-only key). When one approach has failed `N` times in the
same subject the run is stalled. There is no model call here.

What a stall costs the run, in order: ONE escalation (change the strategy, or ask the person), after which one more identical failure
fails the run with a report instead of spinning to its round cap.

`CREW_STALL_DETECTION` (`off` default, `on`), `CREW_STALL_AFTER` (N, 2 to 10, default 2),
`CREW_STALL_ESCALATION` (`strategy` default, or `ask`). With the flag off nothing changes. Escalations never grant
anything and never skip a human gate."""
from __future__ import annotations

import hashlib
import os
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

_WORD = re.compile(r"[a-zÀ-ɏ#]{3,}")
_STOP = frozenset("the and for with that this are was were has have not but you your from into than then them they will would "
                  "should could can cannot need needs must fix changes change reviewer note notes still again also more".split())
SIMILAR = 0.8                 # Jaccard of the word sets above which two failures are the same approach


def enabled() -> bool:
    return (os.environ.get("CREW_STALL_DETECTION") or "").strip().lower() in ("1", "on", "true", "yes")


def threshold() -> int:
    try:
        return max(2, min(10, int(os.environ.get("CREW_STALL_AFTER") or 2)))
    except ValueError:
        return 2


def escalation() -> str:
    return "ask" if (os.environ.get("CREW_STALL_ESCALATION") or "").strip().lower() == "ask" else "strategy"


def words(text: str) -> frozenset:
    t = re.sub(r"\d+", "#", str(text or "").lower())
    return frozenset(w for w in _WORD.findall(t) if w not in _STOP)


def similar(a: frozenset, b: frozenset) -> bool:
    if not a or not b:
        return False
    if len(a) < 3 or len(b) < 3:
        return a == b
    return len(a & b) / len(a | b) >= SIMILAR


def key_of(ws: frozenset) -> str:
    return hashlib.sha256(" ".join(sorted(ws)[:24]).encode()).hexdigest()[:24]


class Tracker:
    """Failed attempts of one run, grouped by (subject, approach). `prior(subject, key)` may add failures already
    recorded elsewhere (the agent ledger); it defaults to none."""

    def __init__(self, n: Optional[int] = None, prior: Optional[Callable[[str, str], int]] = None):
        self.n = n or threshold()
        self.prior = prior
        self.groups: List[Dict[str, Any]] = []
        self.escalated = False

    def observe(self, subject: str, text: str) -> Tuple[str, int]:
        """One failed attempt. Returns `(approach_key, failures of that approach so far)`."""
        ws = words(text)
        for g in self.groups:
            if g["subject"] == subject and similar(g["words"], ws):
                g["count"] += 1
                g["last"] = str(text or "")[:300]
                return g["key"], g["count"] + self._prior(subject, g["key"])
        g = {"subject": subject, "key": key_of(ws) if ws else "none", "words": ws, "count": 1, "last": str(text or "")[:300]}
        self.groups.append(g)
        return g["key"], g["count"] + self._prior(subject, g["key"])

    def _prior(self, subject: str, key: str) -> int:
        try:
            return max(0, int(self.prior(subject, key))) if self.prior else 0
        except Exception:  # noqa: BLE001 - a lookup that fails is no history
            return 0

    def stalled(self, count: int) -> bool:
        return count >= self.n

    def reset(self, subject: str, key: str) -> None:
        """After the escalation the approach is one failure short of a stall: if it fails the same way once more, the run fails."""
        for g in self.groups:
            if g["subject"] == subject and g["key"] == key:
                g["count"] = max(0, self.n - 1)


def report(subject: str, key: str, count: int, action: str, last: str) -> str:
    return (f"Stalled: the same approach ({key}) failed {count} times on {subject}, and one escalation ({action}) did not "
            f"change it. Last objection: {' '.join(str(last or '').split())[:300]}")


def guidance(count: int) -> str:
    return (f"The same objection has come back {count} times: your current approach is not working. Do NOT repeat it. "
            "Choose a clearly different strategy and say in one line what you changed.")


