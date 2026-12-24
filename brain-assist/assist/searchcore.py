# SPDX-License-Identifier: MPL-2.0
"""Pure core of web search budgeting (SPEC §931): result shape, per-provider monthly caps and usage counters.

Standalone on purpose: this module imports nothing from brain-assist (no settings object, no
HTTP client, no logging config) so it can move unchanged into a small search service that
every consumer shares. The adapter (`websearch.py`) wires the assistant's settings to it.

- Settings are passed in as plain values (a caps string, a default cap).
- Storage sits behind the tiny `Store` interface; `JsonFileStore` is the file implementation.
- Names and numbers only: nothing here sees a query, a key or a result.
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Tuple

log = logging.getLogger(__name__)

# Error kinds. `unavailable` is the generic one (timeout, 5xx, bad body).
NO_KEY, AUTH, RATE_LIMITED, QUOTA, UNAVAILABLE, CAP = (
    "no_key", "auth", "rate_limited", "quota", "unavailable", "cap")


class SearchError(Exception):
    """A search that did not happen. `kind` is one of the constants above;
    `str()` never carries the provider's body or any key."""

    def __init__(self, kind: str, provider: str = ""):
        super().__init__(f"{provider}:{kind}")
        self.kind, self.provider = kind, provider


@dataclass
class SearchResponse:
    results: List[Dict[str, str]] = field(default_factory=list)   # title, url, content
    answers: List[str] = field(default_factory=list)
    infoboxes: List[Dict[str, str]] = field(default_factory=list)  # infobox, content
    provider: str = ""   # who actually answered; a name, never a key


def utc_month() -> str:
    return time.strftime("%Y-%m", time.gmtime())


def parse_caps(raw: str, known: Iterable[str], unlimited: str = "searxng") -> Tuple[Dict[str, int], List[str]]:
    """`brave:1000,tavily:900` -> ({"brave": 1000, "tavily": 900}, [ignored entries]).
    Unknown names, the unlimited provider and bad numbers are ignored (returned, so the
    caller can warn once); 0 means no cap for that provider."""
    ok, bad = dict(), []
    names = set(known)
    for part in (raw or "").split(","):
        part = part.strip().lower()
        if not part:
            continue
        name, _, num = part.partition(":")
        name = name.strip()
        try:
            v = int(num.strip())
        except ValueError:
            v = -1
        if name not in names or name == unlimited or v < 0:
            bad.append(name[:30] or "?")
            continue
        ok[name] = v
    return ok, bad


class Store:
    """What the counters need from storage. Implement it to keep them elsewhere."""

    def counts(self, month: str) -> Dict[str, int]:
        raise NotImplementedError

    def incr(self, month: str, name: str) -> bool:
        """Add one call to `name` in `month`; False when it could not be saved."""
        raise NotImplementedError


class JsonFileStore(Store):
    """`{"month": "YYYY-MM", "counts": {"brave": n}}` in one file, written atomically."""

    def __init__(self, path: str):
        self.path = path

    def counts(self, month: str) -> Dict[str, int]:
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict) and d.get("month") == month and isinstance(d.get("counts"), dict):
                return {str(k): int(v) for k, v in d["counts"].items()}
        except (OSError, ValueError, TypeError):
            pass
        return {}

    def incr(self, month: str, name: str) -> bool:
        try:
            counts = self.counts(month)
            counts[name] = counts.get(name, 0) + 1
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"month": month, "counts": counts}, f)
            os.replace(tmp, self.path)
            return True
        except OSError:
            return False


def effective_cap(name: str, explicit: Dict[str, int], default_cap: int, default_applies: bool,
                  unlimited: str = "searxng") -> int:
    """Calls per month allowed for `name`; 0 = no cap. An explicit cap always wins; the
    default applies only where `default_applies` (the legacy rule: fallbacks only)."""
    if name == unlimited:
        return 0
    if name in explicit:
        return explicit[name]
    return max(0, default_cap) if default_applies else 0


class CapTracker:
    """Monthly call counters per provider over a `Store`. The month is read on every
    call (`month_fn`), so a rollover needs no state change."""

    def __init__(self, store: Store, month_fn: Callable[[], str] = utc_month):
        self.store, self.month_fn = store, month_fn
        self.write_failed = False

    def used(self, name: str) -> int:
        return self.store.counts(self.month_fn()).get(name, 0)

    def reached(self, name: str, cap: int) -> bool:
        return cap > 0 and self.used(name) >= cap

    def count(self, name: str) -> None:
        if not self.store.incr(self.month_fn(), name):
            self.write_failed = True

    def snapshot(self, caps: Dict[str, int]) -> Dict[str, object]:
        """Names and numbers for a status page: calls this month and the cap (0 = none)."""
        month = self.month_fn()
        counts = self.store.counts(month)
        names = sorted(set(counts) | set(caps))
        return {"month": month,
                "providers": {n: {"used": counts.get(n, 0), "cap": caps.get(n, 0)} for n in names}}
