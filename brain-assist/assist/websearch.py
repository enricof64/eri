# SPDX-License-Identifier: MPL-2.0
"""Web search providers behind one result shape (SPEC §830.5).

`WEB_SEARCH_PROVIDER` picks the backend of `web_search`, research and the
caller lookup: `searxng` (the bundled `search` profile, no account), or a
hosted API with a key: `brave`, `tavily`, `exa`. Unset keeps the old rule:
SearXNG when `SEARXNG_URL` is set, otherwise web search is off.

Rules, in code:

- Only the query leaves the machine (clipped to `MAX_QUERY`), plus the
  language hint where the provider has one. No history, no memory, no URL.
- The key comes from the environment (`BRAVE_API_KEY`, `TAVILY_API_KEY`,
  `EXA_API_KEY`), goes out in a header only, and is never logged or put into
  an error text: failures are logged by provider and kind, not by message.
- The answer is DATA: callers wrap it with `untrusted.wrap_untrusted`.
- Not offered, on purpose: engines that scrape Google or Bing, and any
  provider whose terms do not allow this use. A provider is one entry of
  `_PROVIDERS` and one `_<name>` function: nothing else changes.

`WEB_SEARCH_FALLBACK` (SPEC §931, cap per provider) names providers tried in order when the
primary gives nothing or fails in a retryable way; it never turns web search on.

Rows keep the SearXNG key names (`title`, `url`, `content`) so the older
callers (deep research, the caller lookup) read them unchanged.
"""
from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional

import httpx

from . import http, searchcore

log = logging.getLogger(__name__)

MAX_QUERY = 400
TIMEOUT_S = 10.0
SEARXNG = "searxng"

# provider -> (env var of the key, or "" when none is needed)
_PROVIDERS = {"searxng": "", "brave": "BRAVE_API_KEY", "tavily": "TAVILY_API_KEY", "exa": "EXA_API_KEY",
              "eri-search": ""}
PROVIDERS = tuple(_PROVIDERS)
GATEWAY = "eri-search"   # the ERI Search gateway: a SearXNG-compatible endpoint that applies caps, cache and the chain itself

NO_KEY, AUTH, RATE_LIMITED, QUOTA, UNAVAILABLE, CAP = (
    searchcore.NO_KEY, searchcore.AUTH, searchcore.RATE_LIMITED, searchcore.QUOTA, searchcore.UNAVAILABLE,
    searchcore.CAP)
SearchError, SearchResponse = searchcore.SearchError, searchcore.SearchResponse

MESSAGES = {
    NO_KEY: ("Web search is not set up: the provider has no API key on this installation. "
             "Do not retry: answer from what you know and say that you could not search the web."),
    AUTH: ("Web search is refused by its provider (the API key is invalid or expired). "
           "Do not retry: answer from what you know and say that you could not search the web."),
    RATE_LIMITED: ("Web search is rate limited right now. Do not retry in this turn: answer from what "
                   "you know and say that you could not search the web."),
    CAP: ("Web search has reached its monthly call budget on this installation. Do not retry: answer "
          "from what you know and say that you could not search the web."),
    QUOTA: ("Web search has used up its quota or credit at the provider. Do not retry: answer from "
            "what you know and say that you could not search the web."),
}


def provider_name(s: Any = None) -> str:
    """The active provider, or "" when web search is off. An unknown name is
    off too (a typo must not silently fall back to another engine)."""
    from .config import settings
    s = s or settings()
    chain = chain_names(s)
    if chain:     # SPEC §931: the first entry that can answer; none = off
        return next((n for n in chain if _usable(n, s)), "")
    name = (getattr(s, "web_search_provider", "") or "").strip().lower()
    if not name:
        return SEARXNG if getattr(s, "searxng_url", "") else ""
    return name if name in _PROVIDERS else ""


def _usable(name: str, s: Any) -> bool:
    return _ready(name, s)


def chain_names(s: Any) -> List[str]:
    """`WEB_SEARCH_CHAIN` (SPEC §931): the known providers in order, each once; [] = not used.
    When set it replaces WEB_SEARCH_PROVIDER and WEB_SEARCH_FALLBACK (one warning)."""
    names, bad = searchcore.parse_chain(getattr(s, "web_search_chain", "") or "", _PROVIDERS)
    for b in bad:
        if ("chain", b) not in _warned:
            _warned.add(("chain", b))
            log.warning("WEB_SEARCH_CHAIN entry ignored (unknown): %s", b)
    if names and (getattr(s, "web_search_provider", "") or getattr(s, "web_search_fallback", "")) \
            and "chain-over" not in _warned:
        _warned.add("chain-over")
        log.warning("WEB_SEARCH_CHAIN is set: WEB_SEARCH_PROVIDER and WEB_SEARCH_FALLBACK are ignored")
    return names


def _key(name: str, s: Any) -> str:
    var = _PROVIDERS.get(name) or ""
    return (getattr(s, var.lower(), "") or "").strip() if var else ""


def _ready(name: str, s: Any) -> bool:
    """The provider has what it needs: a URL (searxng, the gateway) or a key."""
    if name == SEARXNG:
        return bool(s.searxng_url)
    if name == GATEWAY:
        return bool(getattr(s, "eri_search_url", ""))
    return bool(_key(name, s))


def configured(s: Any = None) -> bool:
    """True when `web_search` can be offered: a known provider with what it needs."""
    from .config import settings
    s = s or settings()
    name = provider_name(s)
    if not name:
        return False
    if chain_names(s):
        return True
    return _ready(name, s)


def problem(s: Any = None) -> str:
    """Why web search is off although a provider was named ("" when fine or
    deliberately off). For the Settings → Features row; never the key."""
    from .config import settings
    s = s or settings()
    if chain_names(s):
        return "" if provider_name(s) else "no entry of WEB_SEARCH_CHAIN has its key or SEARXNG_URL"
    raw = (getattr(s, "web_search_provider", "") or "").strip().lower()
    if raw and raw not in _PROVIDERS:
        return f"unknown provider '{raw[:30]}' (use one of: {', '.join(PROVIDERS)})"
    name = provider_name(s)
    if name and not configured(s):
        if name in (SEARXNG, GATEWAY):
            return "SEARXNG_URL is empty" if name == SEARXNG else "ERI_SEARCH_URL is empty"
        return f"{_PROVIDERS[name]} is empty"
    return ""


_SKIP_TEXT = {searchcore.SKIP_CAP: "monthly budget reached", searchcore.SKIP_NO_KEY: "no API key",
              searchcore.SKIP_DOWN: "failed a moment ago", searchcore.SKIP_AUTH: "key refused",
              searchcore.SKIP_FAILED: "did not answer", searchcore.SKIP_TURN: "per-turn limit"}


def skipped_text(e: Exception) -> str:
    """"Skipped: brave (monthly budget reached), exa (no API key)." for what the model reads, or "".
    Provider names and fixed phrases only: never a key, a query or a provider's message."""
    sk = getattr(e, "skipped", None) or []
    if not sk:
        return ""
    return "Skipped: " + ", ".join(f"{n} ({_SKIP_TEXT.get(r, r)})" for n, r in sk) + "."


def _clip(text: Any, n: int = 400) -> str:
    return " ".join(str(text or "").split())[:n]


def _fail_for(status: int, provider: str) -> SearchError:
    if status in (401, 403):
        return SearchError(AUTH, provider)
    if status in (402, 432, 433):
        return SearchError(QUOTA, provider)
    if status == 429:
        return SearchError(RATE_LIMITED, provider)
    return SearchError(UNAVAILABLE, provider)


def _json(r: httpx.Response, provider: str) -> Dict[str, Any]:
    try:
        d = r.json()
    except ValueError:
        raise SearchError(UNAVAILABLE, provider) from None
    if not isinstance(d, dict):
        raise SearchError(UNAVAILABLE, provider)
    return d


async def _send(provider: str, method: str, url: str, **kw: Any) -> httpx.Response:
    try:
        r = await http.client().request(method, url, timeout=TIMEOUT_S, **kw)
    except (httpx.HTTPError, OSError) as e:
        log.warning("web_search %s error=%s", provider, type(e).__name__)
        raise SearchError(UNAVAILABLE, provider) from None
    return r


# ── providers ───────────────────────────────────────────────────────────────
# Recent events live in SearXNG's "news" category: the general one is often answered
# by one engine only (the others are captcha/blocked) and returns generic pages.
_NEWS_CUE = re.compile(
    r"\b(news|notizie|notizia|ultime|ultima ora|oggi|ieri|stanotte|attualit|actualit|dernier|aujourd|hier"  # i18n:allow multilingual search cue words, not shown to anyone
    r"|today|yesterday|latest|breaking|agress|attacc|aggression|assault|attack|arrest|incident|morto|morta|"
    r"mort|died|killed|sciopero|grève|strike|elezion|election|202[5-9])", re.I)


def _rows(d: Dict[str, Any]) -> List[Dict[str, str]]:
    return [{"title": str(x.get("title") or ""), "url": str(x.get("url") or ""),
             "content": str(x.get("content") or "")}
            for x in (d.get("results") or []) if isinstance(x, dict)]


async def _searxng(q: str, lang: str, n: int, s: Any) -> SearchResponse:
    base = {"q": q, "format": "json", "language": lang, "safesearch": 0}
    r = await _send(SEARXNG, "GET", f"{s.searxng_url}/search", params=base)
    if r.status_code >= 400:
        raise _fail_for(r.status_code, SEARXNG)
    d = _json(r, SEARXNG)
    out = SearchResponse()
    for a in (d.get("answers") or [])[:2]:
        out.answers.append(a if isinstance(a, str) else str(a.get("answer", "")))
    for ib in (d.get("infoboxes") or [])[:1]:
        out.infoboxes.append({"infobox": str(ib.get("infobox", "")), "content": _clip(ib.get("content"))})
    general = _rows(d)
    news: List[Dict[str, str]] = []
    cue = bool(_NEWS_CUE.search(q))
    if cue or not general:
        try:
            rn = await _send(SEARXNG, "GET", f"{s.searxng_url}/search", params={**base, "categories": "news"})
            if rn.status_code < 400:
                news = _rows(_json(rn, SEARXNG))
        except SearchError:
            news = []   # the news pass is a bonus: the general answer still stands
    seen, merged = set(), []
    for x in (news + general) if cue else (general + news):
        if x["url"] and x["url"] not in seen:
            seen.add(x["url"])
            merged.append(x)
    out.results = merged[:n]
    return out


async def _brave(q: str, lang: str, n: int, s: Any) -> SearchResponse:
    # https://api-dashboard.search.brave.com/app/documentation/web-search/get-started
    headers = {"X-Subscription-Token": s.brave_api_key, "Accept": "application/json"}
    params: Dict[str, Any] = {"q": q, "count": min(max(n, 1), 20)}
    if re.fullmatch(r"[a-z]{2}", lang or ""):
        params["search_lang"] = lang
    url = "https://api.search.brave.com/res/v1/web/search"
    r = await _send("brave", "GET", url, params=params, headers=headers)
    if r.status_code == 422 and "search_lang" in params:   # a language the API does not list
        params.pop("search_lang")
        r = await _send("brave", "GET", url, params=params, headers=headers)
    if r.status_code >= 400:
        raise _fail_for(r.status_code, "brave")
    d = _json(r, "brave")
    rows = ((d.get("web") or {}).get("results") or [])
    return SearchResponse(results=[{"title": str(x.get("title") or ""), "url": str(x.get("url") or ""),
                                    "content": _clip(x.get("description"))}
                                   for x in rows if isinstance(x, dict)][:n])


async def _tavily(q: str, lang: str, n: int, s: Any) -> SearchResponse:
    # https://docs.tavily.com/documentation/api-reference/endpoint/search
    r = await _send("tavily", "POST", "https://api.tavily.com/search",
                    headers={"Authorization": f"Bearer {s.tavily_api_key}"},
                    json={"query": q, "max_results": min(max(n, 1), 20), "search_depth": "basic",
                          "include_answer": "basic"})
    if r.status_code >= 400:
        raise _fail_for(r.status_code, "tavily")
    d = _json(r, "tavily")
    out = SearchResponse(results=[{"title": str(x.get("title") or ""), "url": str(x.get("url") or ""),
                                   "content": _clip(x.get("content"))}
                                  for x in (d.get("results") or []) if isinstance(x, dict)][:n])
    if isinstance(d.get("answer"), str) and d["answer"].strip():
        out.answers.append(_clip(d["answer"], 600))
    return out


async def _exa(q: str, lang: str, n: int, s: Any) -> SearchResponse:
    # https://docs.exa.ai/reference/search
    r = await _send("exa", "POST", "https://api.exa.ai/search",
                    headers={"x-api-key": s.exa_api_key},
                    json={"query": q, "numResults": min(max(n, 1), 20), "type": "auto",
                          "contents": {"highlights": {"maxCharacters": 400}}})
    if r.status_code >= 400:
        raise _fail_for(r.status_code, "exa")
    d = _json(r, "exa")
    rows = []
    for x in (d.get("results") or []):
        if not isinstance(x, dict):
            continue
        hl = x.get("highlights")
        snippet = " … ".join(h for h in hl if isinstance(h, str)) if isinstance(hl, list) else ""
        rows.append({"title": str(x.get("title") or ""), "url": str(x.get("url") or ""),
                     "content": _clip(snippet or x.get("text") or x.get("summary"))})
    return SearchResponse(results=rows[:n])


async def _gateway(q: str, lang: str, n: int, s: Any) -> SearchResponse:
    """ERI Search: one call; the gateway picks the provider, keeps the caps and answers repeated queries from its cache.
    The answer has the SearXNG shape. The token (when there is one) goes in a header only."""
    params: Dict[str, Any] = {"q": q, "format": "json"}
    if re.fullmatch(r"[a-z]{2}", lang or ""):
        params["language"] = lang
    if _FRESH.get():
        params["fresh"] = "1"      # the gateway skips its own cache read too
    headers = {"Authorization": f"Bearer {s.eri_search_token}"} if getattr(s, "eri_search_token", "") else {}
    r = await _send(GATEWAY, "GET", f"{s.eri_search_url}/search", params=params, headers=headers)
    if r.status_code in (401, 403):
        raise SearchError(AUTH, GATEWAY)
    if r.status_code == 429:
        raise SearchError(RATE_LIMITED, GATEWAY)
    if r.status_code == 503:   # no_provider_available: every provider of the gateway is capped or down
        raise SearchError(QUOTA, GATEWAY)
    if r.status_code >= 400:
        raise SearchError(UNAVAILABLE, GATEWAY)
    d = _json(r, GATEWAY)
    out = SearchResponse()
    for a in (d.get("answers") or [])[:2]:
        out.answers.append(a if isinstance(a, str) else str(a.get("answer", "")))
    for ib in (d.get("infoboxes") or [])[:1]:
        out.infoboxes.append({"infobox": str(ib.get("infobox", "")), "content": _clip(ib.get("content"))})
    out.results = _rows(d)[:n]
    # freshness travels in headers: the SearXNG-shaped body stays as it is
    age = r.headers.get("x-eri-age-s") if getattr(r, "headers", None) is not None else None
    if age and age.isdigit():
        out.fetched_at = time.time() - int(age)
    out.cached = (r.headers.get("x-eri-cached") == "1") if getattr(r, "headers", None) is not None else False
    return out


_IMPL = {"searxng": _searxng, "brave": _brave, "tavily": _tavily, "exa": _exa, GATEWAY: _gateway}


# ── fallback (SPEC §931) ────────────────────────────────────────────────────
FALLBACK_DOWN_S = 60.0        # a fallback that failed is not asked again for this long
FALLBACK_PER_TURN = 3         # fallback calls one user turn may spend
_RETRYABLE = (UNAVAILABLE, RATE_LIMITED, QUOTA)
_down_until: Dict[str, float] = {}
_turn_calls: Dict[str, int] = {}
_chain_state = searchcore.ChainState()
_warned: set = set()          # one warning per distinct value / month, never per call


def reset_fallback() -> None:
    """Forget the negative cache, the per-turn counts, the logged-once flags and the result cache (tests)."""
    global _cache
    _cache = None
    _flights.clear()
    _chain_state.clear()
    _down_until.clear()
    _turn_calls.clear()
    _warned.clear()


_cache: Optional["searchcore.ResultCache"] = None
_FRESH: "contextvars.ContextVar[bool]" = contextvars.ContextVar("web_search_fresh", default=False)
# concurrent identical searches share one provider call (the gateway does the same on its side)
_flights: Dict[str, "asyncio.Future"] = {}


def _cache_path() -> str:
    return os.getenv("WEB_SEARCH_CACHE_STORE") or os.path.join(os.path.dirname(_store_path()) or ".",
                                                               "web_search_cache.json")


def _result_cache(s: Any) -> "searchcore.ResultCache":
    """The process-wide result cache (SPEC §931). Holds a query HASH and public results, nothing per person."""
    global _cache
    ttl = max(0, int(getattr(s, "web_search_cache_ttl_s", 86400) or 0))
    if _cache is None or _cache.file.path != _cache_path():
        _cache = searchcore.ResultCache(ttl, searchcore.JsonCacheFile(_cache_path()))
    _cache.ttl_s = float(ttl)
    _cache.max_entries = int(getattr(s, "web_search_cache_max", 500) or 500)
    return _cache


def ttl_policy(s: Any) -> "searchcore.TtlPolicy":
    """Reuse time by freshness class, from the settings (`WEB_SEARCH_CACHE_TTL_*`)."""
    g = lambda n, d: float(getattr(s, n, d) or d)  # noqa: E731
    return searchcore.TtlPolicy(default=float(getattr(s, "web_search_cache_ttl_s", 86400) or 0),
                                news=g("web_search_cache_ttl_news_s", 1200),
                                volatile=g("web_search_cache_ttl_volatile_s", 1800),
                                evergreen=g("web_search_cache_ttl_evergreen_s", 172800))


def _store_path() -> str:
    return os.getenv("WEB_SEARCH_FALLBACK_STORE", "/data/web_search_fallback.json")


def _month() -> str:
    return searchcore.utc_month()


def _tracker() -> "searchcore.CapTracker":
    # `_month` is looked up on every call, so a test (or a clock) can move it
    return searchcore.CapTracker(searchcore.JsonFileStore(_store_path()), lambda: _month())


def _counts() -> Dict[str, int]:
    """Calls this month, per provider."""
    return _tracker().store.counts(_month())


def _count_call(name: str) -> None:
    tr = _tracker()
    tr.count(name)
    if tr.write_failed and "store" not in _warned:
        _warned.add("store")
        log.warning("web_search fallback counter not writable: the monthly cap cannot be enforced")


def caps(s: Any) -> Dict[str, int]:
    """`WEB_SEARCH_CAPS` parsed: explicit calls per month per provider (0 = none)."""
    raw = getattr(s, "web_search_caps", "") or ""
    ok, bad = searchcore.parse_caps(raw, _PROVIDERS, SEARXNG)
    for b in bad:
        if ("caps", b) not in _warned:
            _warned.add(("caps", b))
            log.warning("WEB_SEARCH_CAPS entry ignored: %s", b)
    return ok


def cap_for(name: str, s: Any, role: str) -> int:
    """Monthly cap of `name` in `role` ("primary" or "fallback"). The legacy
    `WEB_SEARCH_FALLBACK_MONTHLY_CAP` is the default for fallbacks only; an entry of
    `WEB_SEARCH_CAPS` applies to any role and counts the primary too."""
    # in a chain every provider is "a fallback" as far as the default cap goes
    return searchcore.effective_cap(name, caps(s), int(getattr(s, "web_search_fallback_monthly_cap", 0) or 0),
                                    role == "fallback" or bool(chain_names(s)), SEARXNG)


def _cap_reached(name: str, cap: int) -> bool:
    if not _tracker().reached(name, cap):
        return False
    if (name, _month()) not in _warned:
        _warned.add((name, _month()))
        log.warning("web_search %s: monthly cap reached (%d), skipped", name, cap)
    return True


def status(s: Any = None) -> Dict[str, Any]:
    """Names and numbers for the health page: calls this month per provider and its cap.
    Never raises, never carries a query, a key or a result."""
    try:
        from .config import settings
        s = s or settings()
        if not configured(s):
            return {}
        names = {n: cap_for(n, s, "primary" if n == provider_name(s) else "fallback") for n in PROVIDERS}
        snap = _tracker().snapshot({n: c for n, c in names.items() if c})
        out: Dict[str, Any] = {"month": snap["month"], "providers": snap["providers"]}
        if chain_names(s):
            out["chain"] = chain_names(s)
        c = _result_cache(s)
        if c.ttl_s > 0:
            out["cache"] = c.stats()
        return out
    except Exception:  # noqa: BLE001 - a status page must not fail on a counter
        return {}


def fallback_chain(s: Any, primary: str) -> List[str]:
    """The fallback providers to try, in order: configured, known, not the primary,
    each once. Anything else is dropped with one warning per value."""
    out: List[str] = []
    for raw in (getattr(s, "web_search_fallback", "") or "").split(","):
        n = raw.strip().lower()
        if not n or n in out:
            continue
        why = ("unknown" if n not in _PROVIDERS else "is the primary" if n == primary
               else "not configured" if not _ready(n, s) else "")
        if why:
            if n not in _warned:
                _warned.add(n)
                log.warning("web_search fallback entry ignored (%s): %s", why, n[:30])
            continue
        out.append(n)
    return out


async def _fallback(q: str, lang: str, n: int, s: Any, primary: str, turn: str) -> Optional[SearchResponse]:
    """The first fallback that returns results, or None. Never raises."""
    for name in fallback_chain(s, primary):
        cap = cap_for(name, s, "fallback")
        if time.monotonic() < _down_until.get(name, 0.0):
            continue
        if turn and _turn_calls.get(turn, 0) >= FALLBACK_PER_TURN:
            return None
        if _cap_reached(name, cap):
            continue   # the cap is per provider: the next one may still have budget
        if turn:
            if len(_turn_calls) > 256:
                _turn_calls.clear()
            _turn_calls[turn] = _turn_calls.get(turn, 0) + 1
        if cap > 0:
            _count_call(name)
        try:
            resp = await _IMPL[name](q, lang, n, s)
        except SearchError as e:
            _down_until[name] = time.monotonic() + FALLBACK_DOWN_S
            log.warning("web_search fallback %s failed: %s", name, e.kind)
            continue
        if resp.results:
            resp.provider = name
            log.info("web_search fallback %s answered", name)
            return resp
    return None


async def search(query: str, *, language: str = "", n: int = 6,
                 provider: Optional[str] = None, s: Any = None, turn: str = "",
                 fresh: bool = False, personal: bool = False) -> SearchResponse:
    """Run one search on the active provider; when it gives nothing or fails in a
    retryable way, the `WEB_SEARCH_FALLBACK` providers (SPEC §931). Raises `SearchError`
    only when the primary failed and no fallback answered. `turn` bounds the
    fallback calls of one user turn.

    Cache: shared by every user (the key holds no person), the reuse time depends on how fast the answer goes stale
    (`searchcore.time_class`). `fresh` skips the read (the new answer is still stored) and is passed on to the gateway;
    `personal` (the query came from the person's own data) neither reads nor stores. Concurrent identical searches
    share one call. The response says `cached` and when it was fetched."""
    from .config import settings
    s = s or settings()
    chained = provider is None and bool(chain_names(s))
    name = provider or provider_name(s)
    if chained:
        if not name:
            err = SearchError(NO_KEY, "")
            err.skipped = [(n_, searchcore.SKIP_NO_KEY) for n_ in chain_names(s)]
            raise err
    else:
        if not name or name not in _IMPL:
            raise SearchError(NO_KEY, name or "")
        if not _ready(name, s):
            raise SearchError(NO_KEY, name)
    q = " ".join((query or "").split())[:MAX_QUERY]
    lang = (language or "").strip().lower()[:8]

    async def run() -> SearchResponse:
        tok = _FRESH.set(bool(fresh or personal))
        try:
            r = await (_search_chain(q, lang, n, s, turn) if chained else _search_uncached(q, lang, n, s, name, turn))
        finally:
            _FRESH.reset(tok)
        if r.fetched_at <= 0:
            r.fetched_at = time.time()
        return r

    if provider is not None:       # an explicitly chosen provider is a different question: not cached
        return await run()
    cache = _result_cache(s)
    if cache.ttl_s <= 0:
        return await run()
    if personal:
        cache.bypassed += 1
        log.info("web_search cache=personal_bypass")
        return await run()
    ck = searchcore.cache_key(lang, q, n)
    cls, ttl = ttl_policy(s).for_query(q)
    if fresh:
        cache.bypassed += 1
        log.info("web_search cache=fresh_bypass class=%s", cls)
    else:
        hit = cache.get(ck)
        if hit is not None:
            log.info("web_search cache=hit class=%s age_s=%s", cls, hit.age_s())
            return hit      # no provider call, no counter, no per-turn spend
        flight = _flights.get(ck)
        if flight is not None:
            try:
                kind, val = await asyncio.shield(flight)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - the leader went away: run on our own
                kind, val = "gone", None
            if kind == "ok":
                cache.shared += 1
                log.info("web_search cache=shared class=%s", cls)
                return searchcore.clone(val)
            if kind == "err":
                raise val
    lead = None
    if not fresh:
        lead = asyncio.get_running_loop().create_future()
        _flights[ck] = lead
    try:
        resp = await run()
    except SearchError as e:
        if lead is not None:
            lead.set_result(("err", e))
        raise
    except BaseException:
        if lead is not None and not lead.done():
            lead.set_result(("gone", None))
        raise
    else:
        if lead is not None:
            lead.set_result(("ok", searchcore.clone(resp)))
        if resp.results:
            cache.put(ck, resp, ttl)
        log.info("web_search cache=miss class=%s stored=%s", cls, bool(resp.results))
        return resp
    finally:
        if lead is not None and _flights.get(ck) is lead:
            del _flights[ck]


async def _search_chain(q: str, lang: str, n: int, s: Any, turn: str) -> SearchResponse:
    """`WEB_SEARCH_CHAIN` (SPEC §931): the core walks the providers in order."""
    names = chain_names(s)
    cfg = searchcore.ChainConfig(
        names=names, caps={x: cap_for(x, s, "fallback") for x in names},
        has_key=lambda x: _usable(x, s), count=lambda x: x not in (SEARXNG, GATEWAY),
        down_s=FALLBACK_DOWN_S, per_turn=FALLBACK_PER_TURN)
    providers = {x: (lambda q_, l_, n_, x=x: _IMPL[x](q_, l_, n_, s)) for x in names}
    return await searchcore.run_chain(q, lang, n, providers, cfg, _tracker(), _chain_state, turn)


async def _search_uncached(q: str, lang: str, n: int, s: Any, name: str, turn: str) -> SearchResponse:
    err: Optional[SearchError] = None
    pcap = cap_for(name, s, "primary")      # 0 unless WEB_SEARCH_CAPS names it (SPEC §931)
    try:
        if _cap_reached(name, pcap):
            raise SearchError(CAP, name)
        if pcap > 0:
            _count_call(name)
        resp = await _IMPL[name](q, lang, n, s)
        resp.provider = name
        if resp.results:
            return resp
    except SearchError as e:
        if e.kind not in _RETRYABLE and e.kind != CAP:
            raise
        err, resp = e, SearchResponse(provider=name)
    alt = await _fallback(q, lang, n, s, name, turn) if getattr(s, "web_search_fallback", "") else None
    if alt is not None:
        return alt
    if err is not None:
        raise err
    return resp
