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

import hashlib
import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Dict, Iterable, List, Optional, Tuple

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
        # (provider, reason) of every chain member that did not answer; reasons are the SKIP_* names
        self.skipped: List[Tuple[str, str]] = []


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


# ── result cache ────────────────────────────────────────────────────────────
def cache_key(lang: str, query: str, n: int) -> str:
    """Identical normalised searches share one key: language + query (whitespace collapsed,
    lower-cased) + count. A hash, so a stored file never holds the query text."""
    norm = " ".join((query or "").split()).lower()
    return hashlib.sha256(f"{(lang or '').strip().lower()}\x00{norm}\x00{int(n)}".encode("utf-8")).hexdigest()[:32]


class JsonCacheFile:
    """The persisted half of the cache: `{key: {"t": epoch, "r": response}}`, one atomic file."""

    def __init__(self, path: str):
        self.path = path

    def load(self) -> Dict[str, dict]:
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError, TypeError):
            return {}

    def save(self, data: Dict[str, dict]) -> bool:
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, self.path)
            return True
        except OSError:
            return False


def _dump(r: SearchResponse) -> dict:
    return {"results": [dict(x) for x in r.results], "answers": list(r.answers),
            "infoboxes": [dict(x) for x in r.infoboxes], "provider": r.provider}


def _load(d: object) -> Optional[SearchResponse]:
    if not isinstance(d, dict) or not isinstance(d.get("results"), list) or not d["results"]:
        return None
    try:
        return SearchResponse(results=[{str(k): str(v) for k, v in x.items()} for x in d["results"]],
                              answers=[str(x) for x in d.get("answers") or []],
                              infoboxes=[{str(k): str(v) for k, v in x.items()} for x in d.get("infoboxes") or []],
                              provider=str(d.get("provider") or ""))
    except (AttributeError, TypeError):
        return None


class ResultCache:
    """In-memory result cache with a small persisted copy. Only responses WITH results are
    kept (an empty one is what triggers a fallback; an error is never a response). Bounded:
    the oldest entries go first. A hit hands out a copy, so callers may edit the rows."""

    def __init__(self, ttl_s: float, file: Optional[JsonCacheFile] = None, max_entries: int = 100,
                 now_fn: Optional[Callable[[], float]] = None):
        self.ttl_s, self.file, self.max_entries = float(ttl_s), file, max_entries
        self.now = now_fn or (lambda: time.time())
        self.hits = self.misses = 0
        self._mem: Dict[str, dict] = {}
        self._loaded = False

    def _ensure(self) -> None:
        if not self._loaded:
            self._loaded = True
            if self.file is not None:
                self._mem = {k: v for k, v in self.file.load().items()
                             if isinstance(v, dict) and isinstance(v.get("t"), (int, float))}

    def get(self, key: str) -> Optional[SearchResponse]:
        if self.ttl_s <= 0:
            return None
        self._ensure()
        e = self._mem.get(key)
        resp = _load(e.get("r")) if e else None
        if e is None or resp is None or self.now() - e["t"] > self.ttl_s or e["t"] > self.now() + 60:
            if e is not None:
                self._mem.pop(key, None)
            self.misses += 1
            return None
        self.hits += 1
        return resp

    def put(self, key: str, resp: SearchResponse) -> None:
        if self.ttl_s <= 0 or not resp.results:
            return
        self._ensure()
        t = self.now()
        self._mem.pop(key, None)
        self._mem[key] = {"t": t, "r": _dump(resp)}
        for k in [k for k, v in self._mem.items() if t - v["t"] > self.ttl_s]:
            del self._mem[k]
        while len(self._mem) > self.max_entries:
            del self._mem[next(iter(self._mem))]
        if self.file is not None:
            self.file.save(self._mem)

    def stats(self) -> Dict[str, object]:
        total = self.hits + self.misses
        return {"hits": self.hits, "misses": self.misses, "hit_rate": round(self.hits / total, 3) if total else 0.0,
                "entries": len(self._mem), "ttl_s": int(self.ttl_s)}


# ── ordered chain ───────────────────────────────────────────────────────────
SKIP_CAP, SKIP_NO_KEY, SKIP_DOWN, SKIP_AUTH, SKIP_FAILED, SKIP_TURN = (
    "cap", "no_key", "down", "auth", "failed", "turn_limit")

Provider = Callable[[str, str, int], Awaitable[SearchResponse]]


def parse_chain(raw: str, known: Iterable[str]) -> Tuple[List[str], List[str]]:
    """`brave,tavily,exa,searxng` -> (names in order, each once; ignored entries)."""
    names, bad, ok = [], [], set(known)
    for part in (raw or "").split(","):
        n = part.strip().lower()
        if not n or n in names:
            continue
        (names if n in ok else bad).append(n if n in ok else n[:30])
    return names, bad


@dataclass
class ChainState:
    """In-memory state of the chain: who failed recently and how many calls a turn spent."""
    down_until: Dict[str, float] = field(default_factory=dict)
    turn_calls: Dict[str, int] = field(default_factory=dict)
    warned: set = field(default_factory=set)

    def clear(self) -> None:
        self.down_until.clear()
        self.turn_calls.clear()
        self.warned.clear()


@dataclass
class ChainConfig:
    names: List[str]
    caps: Dict[str, int]                       # effective cap per provider, 0/absent = none
    has_key: Callable[[str], bool]
    count: Callable[[str], bool]               # True when a call of this provider is counted (hosted ones)
    down_s: float = 60.0
    per_turn: int = 3                          # calls beyond the first that one turn may spend


async def run_chain(q: str, lang: str, n: int, providers: Dict[str, Provider], cfg: ChainConfig,
                    tracker: CapTracker, state: ChainState, turn: str = "",
                    clock: Callable[[], float] = time.monotonic) -> SearchResponse:
    """Ask the providers in order until one returns results. A provider with no key, at its
    monthly cap, or that failed in the last `down_s` seconds is skipped (and said so). Every
    failure moves on, an auth one included. Raises `SearchError` only when nobody answered
    and at least one provider failed or was skipped; an honest empty answer is returned
    as such. `SearchError.skipped` names each provider that did not answer and why."""
    skipped: List[Tuple[str, str]] = []
    errors: List[SearchError] = []
    empty: Optional[SearchResponse] = None
    made = 0
    for name in cfg.names:
        if not cfg.has_key(name):
            skipped.append((name, SKIP_NO_KEY))
            continue
        if clock() < state.down_until.get(name, 0.0):
            skipped.append((name, SKIP_DOWN))
            continue
        cap = cfg.caps.get(name, 0)
        if tracker.reached(name, cap):
            if (name, tracker.month_fn()) not in state.warned:
                state.warned.add((name, tracker.month_fn()))
                log.warning("web_search %s: monthly cap reached (%d), skipped", name, cap)
            skipped.append((name, SKIP_CAP))
            continue
        if made and turn and state.turn_calls.get(turn, 0) >= cfg.per_turn:
            skipped.append((name, SKIP_TURN))
            continue
        if made and turn:
            if len(state.turn_calls) > 256:
                state.turn_calls.clear()
            state.turn_calls[turn] = state.turn_calls.get(turn, 0) + 1
        made += 1
        if cfg.count(name):
            tracker.count(name)
        try:
            resp = await providers[name](q, lang, n)
        except SearchError as e:
            state.down_until[name] = clock() + cfg.down_s
            errors.append(e)
            skipped.append((name, SKIP_AUTH if e.kind == AUTH else SKIP_FAILED))
            log.warning("web_search chain %s failed: %s", name, e.kind)
            continue
        if resp.results:
            resp.provider = name
            return resp
        if empty is None:
            empty = SearchResponse(provider=name)
    if empty is not None:
        return empty
    reasons = {r for _, r in skipped}
    if errors:
        kind, who = errors[-1].kind, errors[-1].provider
    elif reasons == {SKIP_CAP}:
        kind, who = CAP, skipped[0][0]
    elif reasons <= {SKIP_NO_KEY}:
        kind, who = NO_KEY, skipped[0][0] if skipped else ""
    else:
        kind, who = UNAVAILABLE, skipped[0][0]
    err = SearchError(kind, who)
    err.skipped = skipped
    raise err
