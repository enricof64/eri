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
import unicodedata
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
    # Freshness, for the model: True when the rows come from a cache (ours or the gateway's) and how old they are.
    cached: bool = False
    fetched_at: float = 0.0   # epoch seconds when a provider produced the rows; 0 = unknown

    def age_s(self, now: Optional[float] = None) -> Optional[int]:
        return None if self.fetched_at <= 0 else max(0, int((now if now is not None else time.time()) - self.fetched_at))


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


# ── query normalisation and freshness classes (mirrors rust/bins/eri-search/src/cache.rs) ──
_STOP = frozenset((
    "a an the of in on at for and or is are was were be what whats how do does did can i me my with by about "
    "il lo la le gli un uno una l d dell dello della dei degli delle di del e o per che come cosa con su sul sulla "  # i18n:allow multilingual stopwords
    "nel nella nei sono").split())
# "from A to B" is not "from B to A": a query with one of these keeps its word order in the key
_ORDER = frozenset("from to vs versus da verso contro before after prima dopo tra fra between".split())  # i18n:allow multilingual order words
_NEWS = frozenset((
    "weather forecast snow snowfall news headlines breaking latest meteo neve piste ultime ultima actualites neige "
    "today oggi").split())
_NEWS_PREFIX = ("previsio", "notizi", "forecast")
_VOLATILE = frozenset((
    "tomorrow tonight now current currently live score scores price prices stock stocks crypto bitcoin ethereum quote "
    "quotes traffic availability available domani stasera adesso ora prezzo prezzi quotazione quotazioni borsa traffico "
    "disponibilita disponibile punteggio diretta demain aujourd prix").split())
_EVERGREEN = frozenset((
    "tutorial guide guida definition definizione meaning history storia documentation docs reference explained "
    "explanation syntax paper study arxiv wikipedia theory teoria recipe ricetta").split())


def _fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


def _url_token(w: str) -> str:
    w = w.strip("?!.,;:\"'()").lower()
    base, sep, qs = w.partition("?")
    if not sep:
        return w
    keep = [p for p in qs.split("&") if not (p.split("=", 1)[0].startswith("utm_") or p.split("=", 1)[0] in
                                              ("fbclid", "gclid", "ref"))]
    return base + ("?" + "&".join(keep) if keep else "")


def tokens(text: str) -> List[str]:
    """The words of a query as the cache sees them: lower-cased, accents folded, punctuation turned into spaces
    (`+ # @ $ % :` stay, so `c++` and `site:` survive), URLs whole minus their tracking parameters."""
    out: List[str] = []
    for w in (text or "").split():
        if "://" in w:
            u = _url_token(w)
            if u:
                out.append(u)
            continue
        s = "".join(c if (c.isalnum() or c in "+#@$%:") else " " for c in _fold(w.lower()))
        out.extend(x.strip(":") for x in s.split() if x.strip(":"))
    return out


def normalise_query(text: str) -> str:
    """The cache form of a query: case, accents, punctuation, spacing, common IT/EN stopwords, word order (unless the
    query has an order word) and tracking parameters do not matter. For the key only: the query sent is untouched."""
    allw = tokens(text)
    directional = "->" in (text or "") or "\u2192" in (text or "") or any(t in _ORDER for t in allw)
    words = [t for t in allw if t not in _STOP] or allw
    if not directional:
        words = sorted(words)
    return " ".join(words)


def time_class(query: str) -> str:
    """`news` (weather, news, today), `volatile` (prices, scores, traffic, availability), `evergreen` (how-to,
    reference, academic) or `default`. Cheap word lists, IT + EN (+ a few FR), no model."""
    t = tokens(query)
    if any(x in _NEWS or x.startswith(_NEWS_PREFIX) for x in t):
        return "news"
    if any(x in _VOLATILE for x in t):
        return "volatile"
    if any(x in _EVERGREEN for x in t):
        return "evergreen"
    return "default"


@dataclass
class TtlPolicy:
    """Seconds an answer may be reused, by freshness class. `default` = 0 turns the cache off."""
    default: float = 86400.0
    news: float = 1200.0
    volatile: float = 1800.0
    evergreen: float = 172800.0

    def for_query(self, query: str) -> Tuple[str, float]:
        if self.default <= 0:
            return "default", 0.0
        c = time_class(query)
        return c, float(getattr(self, c))


def cache_key(lang: str, query: str, n: int) -> str:
    """Equivalent searches share one key: language + normalised query (see `normalise_query`) + count. A hash, so a
    stored file never holds the query text. No user id: the answers are public web data."""
    return hashlib.sha256(f"{(lang or '').strip().lower()}\x00{normalise_query(query)}\x00{int(n)}".encode("utf-8")).hexdigest()[:32]


# ── result cache ────────────────────────────────────────────────────────────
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
            "infoboxes": [dict(x) for x in r.infoboxes], "provider": r.provider, "fetched_at": r.fetched_at}


def _load(d: object) -> Optional[SearchResponse]:
    if not isinstance(d, dict) or not isinstance(d.get("results"), list) or not d["results"]:
        return None
    try:
        return SearchResponse(results=[{str(k): str(v) for k, v in x.items()} for x in d["results"]],
                              answers=[str(x) for x in d.get("answers") or []],
                              infoboxes=[{str(k): str(v) for k, v in x.items()} for x in d.get("infoboxes") or []],
                              provider=str(d.get("provider") or ""),
                              fetched_at=float(d.get("fetched_at") or 0.0))
    except (AttributeError, TypeError):
        return None


def clone(r: SearchResponse) -> SearchResponse:
    """An independent copy (callers may edit rows)."""
    c = _load(_dump(r)) or SearchResponse(provider=r.provider)
    c.cached = r.cached
    return c


class ResultCache:
    """Result cache: memory plus one atomic JSON file. Only responses WITH results are kept (an empty one is what
    triggers a fallback; an error is never a response). Each entry carries its own TTL (see `TtlPolicy`). Bounded:
    the oldest entries go first. A hit hands out a copy marked `cached`, with the time the rows were fetched."""

    def __init__(self, ttl_s: float, file: Optional[JsonCacheFile] = None, max_entries: int = 100,
                 now_fn: Optional[Callable[[], float]] = None):
        self.ttl_s, self.file, self.max_entries = float(ttl_s), file, max_entries
        self.now = now_fn or (lambda: time.time())
        self.hits = self.misses = self.bypassed = self.shared = 0
        self._mem: Dict[str, dict] = {}
        self._loaded = False

    def _ensure(self) -> None:
        if not self._loaded:
            self._loaded = True
            if self.file is not None:
                self._mem = {k: v for k, v in self.file.load().items()
                             if isinstance(v, dict) and isinstance(v.get("t"), (int, float))}

    def _ttl(self, e: dict) -> float:
        v = e.get("ttl")
        return float(v) if isinstance(v, (int, float)) and v > 0 else self.ttl_s

    def get(self, key: str) -> Optional[SearchResponse]:
        if self.ttl_s <= 0:
            return None
        self._ensure()
        e = self._mem.get(key)
        resp = _load(e.get("r")) if e else None
        if e is None or resp is None or self.now() - e["t"] > self._ttl(e) or e["t"] > self.now() + 60:
            if e is not None:
                self._mem.pop(key, None)
            self.misses += 1
            return None
        self.hits += 1
        resp.cached = True
        if resp.fetched_at <= 0:
            resp.fetched_at = float(e["t"])
        return resp

    def put(self, key: str, resp: SearchResponse, ttl: Optional[float] = None) -> None:
        if self.ttl_s <= 0 or not resp.results:
            return
        self._ensure()
        t = self.now()
        d = _dump(resp)
        d["fetched_at"] = resp.fetched_at if resp.fetched_at > 0 else t
        self._mem.pop(key, None)
        self._mem[key] = {"t": t, "r": d, "ttl": float(ttl) if ttl and ttl > 0 else self.ttl_s}
        for k in [k for k, v in self._mem.items() if t - v["t"] > self._ttl(v)]:
            del self._mem[k]
        while len(self._mem) > self.max_entries:
            del self._mem[next(iter(self._mem))]
        if self.file is not None:
            self.file.save(self._mem)

    def stats(self) -> Dict[str, object]:
        total = self.hits + self.misses
        return {"hits": self.hits, "misses": self.misses, "bypassed": self.bypassed, "shared": self.shared,
                "hit_rate": round(self.hits / total, 3) if total else 0.0,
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
