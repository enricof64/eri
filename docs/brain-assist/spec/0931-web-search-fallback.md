## 931. Web search fallback provider (2026-12-14, branch `feat/web-search-fallback`)

§830.5 lets an operator pick one search provider. When it returns nothing (SearXNG with blocked engines) or is down, `web_search` and
deep research came back empty. This section adds an optional, ordered **fallback** so people can choose their own alternatives.
With no new variable set, nothing changes.

### 931.1 Contract

| Variable | Meaning |
|---|---|
| `WEB_SEARCH_FALLBACK` | Comma-separated provider names (`searxng`, `brave`, `tavily`, `exa`), tried in order. Empty = off. |
| `WEB_SEARCH_FALLBACK_MONTHLY_CAP` | Max fallback calls per UTC calendar month, **counted per provider** (each fallback has its own budget), the default for providers with no `WEB_SEARCH_CAPS` entry, and for fallbacks only. `0` = no cap. |
| `WEB_SEARCH_CHAIN` | `brave,tavily,exa,searxng`: ordered providers, the first is the primary. Skipped without a call when no key (or `SEARXNG_URL`), at the monthly cap, or failed in the last 60 s; moves on when empty or on any failure (an auth error too). `searxng` anywhere, never capped or counted. Replaces `WEB_SEARCH_PROVIDER`/`WEB_SEARCH_FALLBACK` when set (ignored, one warning); the default cap then covers every hosted provider; at most 3 calls beyond the first per turn id. Unset = the behaviour above, unchanged. Core: `searchcore.run_chain`. |
| `WEB_SEARCH_CAPS` | `brave:1000,tavily:900,exa:900`: calls per UTC month **per provider**, the primary counted too. Overrides the default above; `searxng` is never capped; `0` = none. A capped primary is skipped (the fallbacks are tried; with none, the tool reports a budget message and no outage is assumed). Core in `assist/searchcore.py` (pure: no assistant imports, storage behind `Store`/`JsonFileStore`), wired by `websearch.py`. |
| `WEB_SEARCH_CACHE_TTL_S` | Seconds an answer is reused, default class (default 86400, `0` = cache off). Reuse time depends on the query class (`searchcore.time_class`, word lists IT/EN, no model): `news` (weather, news, "today") `WEB_SEARCH_CACHE_TTL_NEWS_S` 1200; `volatile` (prices, scores, traffic) `..._VOLATILE_S` 1800; `evergreen` (how-to, reference, academic) `..._EVERGREEN_S` 172800; everything else this value. Key: language + normalised query (`searchcore.normalise_query`: casefold, accents, punctuation, IT/EN stopwords, sorted tokens unless an order word is present, tracking params) + count, hashed; no user id: the cache is shared by everyone. Only responses with results are kept (never an error or an empty answer, which is what triggers a fallback); a hit calls no provider, counts no cap and spends no per-turn call; `search(provider=...)` bypasses it. `search(fresh=True)` skips the read, stores the new answer and tells the gateway (`fresh=1`); `search(personal=True)` (the query came from the person's own data: a tainted turn, or a research brief built with memories) neither reads nor stores. Concurrent identical searches share one call (`_flights`). The response carries `cached` and `fetched_at`; the `web_search` tool prints the age after the results and offers a `fresh` argument. In memory plus `WEB_SEARCH_CACHE_STORE` (hash and public results only, at most `WEB_SEARCH_CACHE_MAX` = 500 entries, oldest first, each with its own TTL). With the gateway as provider this is a thin front over the gateway's persisted cache: both use the same classes, so they agree. |
| `WEB_SEARCH_FALLBACK_STORE` | Counter file, default `/data/web_search_fallback.json` (`{"month": "YYYY-MM", "counts": {"tavily": n, ...}}`, only written for providers with an effective cap). |

**Where.** Inside `websearch.search()`, the one entry point of both the `web_search` tool and `research._search_once`. The response
carries `provider`, the backend that actually answered; the tool reports it as the source and research returns it as `backend`
(a name, never a key). Research keeps its SearXNG-specific `engines_blocked` diagnostics: they run when the primary and every
fallback came back empty.

**When.** After the primary returns **no results**, or raises `unavailable`, `rate_limited` or `quota`. `no_key` and `auth` are
configuration errors and are not retried elsewhere. A fallback that returns results ends the chain. If the primary raised and no
fallback answered, the primary's error is raised unchanged; if the primary was merely empty, its empty response is returned. A
fallback's own failure is never raised.

**Which.** Names are lower-cased and de-duplicated. Unknown names, the primary itself and providers without their key (or
`SEARXNG_URL`) are skipped with one warning per value. The primary is unchanged: no primary means web search is off (§251), whatever
the fallback says, and the readiness checks do not look at the fallback.

**Free-tier protection.** (1) Cap: the call is counted before it is sent (a failed call can still cost credit); at a provider's cap that provider is skipped
(the next one in the list is still tried) and logged once per provider and month. An unwritable counter logs once and the cap is not enforced. (2) Negative cache: a
fallback that failed is skipped for 60 s. (3) Per-turn guard: at most 3 fallback calls per turn id (the tool context's turn; the
research run's id). No turn id = no per-turn limit, the cap still applies. The state is in process memory, except the counter.

**Privacy.** A hosted fallback receives the clipped query, as §830.5 already says, and nothing else. Queries reach a third party only
when the primary gave nothing and a fallback is configured. Keys are sent in headers only and never logged; failures are logged by
provider and kind. The query is not logged.

### 931.2 Tests and what is verified

`brain-assist/tests/test_websearch_fallback.py` (mocked HTTP only): default unchanged, fallback on empty / 5xx / 429 / 402 primary,
no fallback on a primary with results or an auth error, primary error re-raised when the fallback fails, ordering of two
fallbacks (`tavily,exa`), per-provider cap, the Exa request shape (checked against Exa's published `/search` reference: `x-api-key`, `numResults`, `type`, `contents.highlights`; no change needed), unknown/self/unconfigured entries, fallback alone is off, cap counting and month rollover, negative cache, per-turn guard,
the tool and `research._search_once` both use it, no key or query in logs or errors. No real provider was called.

### 931.3 Usage

`GET /health/deep` carries `web_search: {month, providers: {name: {used, cap}}}`: names and numbers, no query, key or result, and it never changes `status`. Reaching a cap logs one line per provider and month.

`/health/deep` `web_search.cache` adds `hits`, `misses`, `hit_rate` (since the process started), `entries`, `ttl_s`.

### 931.4 When every provider fails

In chain mode `SearchError.skipped` lists `(provider, reason)` with the fixed reasons `cap`, `no_key`, `down` (failed in the last minute), `auth`, `failed`, `turn_limit`; the error kind is the last failure's, `cap` when all were capped, `no_key` when none had a key. An honest empty answer from a working provider is returned as empty, not raised. The `web_search` tool appends `Skipped: brave (monthly budget reached), exa (no API key).` to its message (names and fixed phrases only: no key, query or provider text) so the assistant can say which providers were out. A chain stopped only by budgets or missing keys does not start the tool's 60 s outage pause. In legacy fallback mode the primary's error is raised unchanged.

### 931.5 Structure

`assist/searchcore.py` holds the result shape, caps and counters (`Store`, `JsonFileStore`), the result cache and the chain, and imports nothing from brain-assist: settings come in as plain values, providers as `async (query, lang, n)` callables, so it can be lifted into a standalone search service. `websearch.py` is the adapter: brain-assist settings, the provider functions and the legacy primary + fallback path. Tests: `test_websearch_caps.py`, `test_websearch_cache.py`, `test_websearch_chain.py` (incl. a check that the core imports no assistant module).
