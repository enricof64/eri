# SPDX-License-Identifier: AGPL-3.0-only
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

Rows keep the SearXNG key names (`title`, `url`, `content`) so the older
callers (deep research, the caller lookup) read them unchanged.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import httpx

from . import http

log = logging.getLogger(__name__)

MAX_QUERY = 400
TIMEOUT_S = 10.0
SEARXNG = "searxng"

# provider -> (env var of the key, or "" when none is needed)
_PROVIDERS = {"searxng": "", "brave": "BRAVE_API_KEY", "tavily": "TAVILY_API_KEY", "exa": "EXA_API_KEY"}
PROVIDERS = tuple(_PROVIDERS)

# Error kinds. `unavailable` is the generic one (timeout, 5xx, bad body).
NO_KEY, AUTH, RATE_LIMITED, QUOTA, UNAVAILABLE = "no_key", "auth", "rate_limited", "quota", "unavailable"

MESSAGES = {
    NO_KEY: ("Web search is not set up: the provider has no API key on this installation. "
             "Do not retry: answer from what you know and say that you could not search the web."),
    AUTH: ("Web search is refused by its provider (the API key is invalid or expired). "
           "Do not retry: answer from what you know and say that you could not search the web."),
    RATE_LIMITED: ("Web search is rate limited right now. Do not retry in this turn: answer from what "
                   "you know and say that you could not search the web."),
    QUOTA: ("Web search has used up its quota or credit at the provider. Do not retry: answer from "
            "what you know and say that you could not search the web."),
}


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


def provider_name(s: Any = None) -> str:
    """The active provider, or "" when web search is off. An unknown name is
    off too (a typo must not silently fall back to another engine)."""
    from .config import settings
    s = s or settings()
    name = (getattr(s, "web_search_provider", "") or "").strip().lower()
    if not name:
        return SEARXNG if getattr(s, "searxng_url", "") else ""
    return name if name in _PROVIDERS else ""


def _key(name: str, s: Any) -> str:
    var = _PROVIDERS.get(name) or ""
    return (getattr(s, var.lower(), "") or "").strip() if var else ""


def configured(s: Any = None) -> bool:
    """True when `web_search` can be offered: a known provider with what it needs."""
    from .config import settings
    s = s or settings()
    name = provider_name(s)
    if not name:
        return False
    if name == SEARXNG:
        return bool(s.searxng_url)
    return bool(_key(name, s))


def problem(s: Any = None) -> str:
    """Why web search is off although a provider was named ("" when fine or
    deliberately off). For the Settings → Features row; never the key."""
    from .config import settings
    s = s or settings()
    raw = (getattr(s, "web_search_provider", "") or "").strip().lower()
    if raw and raw not in _PROVIDERS:
        return f"unknown provider '{raw[:30]}' (use one of: {', '.join(PROVIDERS)})"
    name = provider_name(s)
    if name and not configured(s):
        return "SEARXNG_URL is empty" if name == SEARXNG else f"{_PROVIDERS[name]} is empty"
    return ""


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


_IMPL = {"searxng": _searxng, "brave": _brave, "tavily": _tavily, "exa": _exa}


async def search(query: str, *, language: str = "", n: int = 6,
                 provider: Optional[str] = None, s: Any = None) -> SearchResponse:
    """Run one search on the active provider. Raises `SearchError`."""
    from .config import settings
    s = s or settings()
    name = provider or provider_name(s)
    if not name or name not in _IMPL:
        raise SearchError(NO_KEY, name or "")
    if name != SEARXNG and not _key(name, s):
        raise SearchError(NO_KEY, name)
    if name == SEARXNG and not s.searxng_url:
        raise SearchError(NO_KEY, name)
    q = " ".join((query or "").split())[:MAX_QUERY]
    return await _IMPL[name](q, (language or "").strip().lower()[:8], n, s)
