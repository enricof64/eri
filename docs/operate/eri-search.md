# ERI Search

A small web-search gateway. Consumers (the assistant, the terminal, the dashboard, external services) call one endpoint
instead of a search engine. It speaks the SearXNG JSON API, so a consumer only changes its base URL, and it decides which
provider answers each query.

Every caller needs a bearer token (`ers_...`, from the admin API or the `token` command) unless its network is in
`[clients] allow_cidrs`. The gateway is packaged (image, compose profile `search-gateway`) and has an admin API for the
settings page; it is **not** switched on by anything else.

## What it does

- `GET /search?q=...&format=json[&language=it][&pageno=2][&categories=news][&time_range=week]` returns a SearXNG-shaped
  answer (`results[]` with `url`, `title`, `content`, plus `query`, `number_of_results`, `answers`, `infoboxes`,
  `unresponsive_engines`).
- `POST /v1/search` with `{"query": "...", "language": "it", "count": 8, "freshness": "week"}` returns the typed answer and
  names the `provider` that served it and whether it came from the cache (`cached`, plus `fetched_at` and `age_s`). Add
  `"fresh": true` to skip the cache read for that call (the new answer is still stored). `GET /search` takes `fresh=1` and
  answers with the headers `X-Eri-Cached` (`1`/`0`) and `X-Eri-Age-S`; its body keeps the SearXNG shape.
- `GET /health`, `GET /v1/usage` (names and numbers: per provider the day and month used against the cap and its state,
  cache hit rate, spend), `GET /metrics` (Prometheus text).

Providers: `kiwix` (the offline library on this host), `brave`, `tavily`, `exa`, `searxng` (your internal instance). A
provider is one adapter in `rust/bins/eri-search/src/providers/`; adding another is one struct and one line in the registry.

## Routing

The default policy is **api first**: the quota providers in the configured order (`brave`, `tavily`, `exa`), then SearXNG as
the unlimited last resort. `policy = "free_first"` reverses it: SearXNG first while its pool is healthy.

The pool rule: a SearXNG that answers with fewer than `min_engines` working engines (default 2), or whose engines report
CAPTCHA, access denied, too many requests or suspension, is thin. The next provider is asked straight away, a thin pool is
moved to the end of the chain for `thin_recheck_secs`, and its answer is used only when nothing else can answer. A light probe
(at most twice a day, `probe_per_day`) keeps the picture current without spending anything.

**By query type.** A small classifier names the kind of query; the first rule that matches wins:

| Rule | Type | Goes to |
|---|---|---|
| `news_category` (category `news`), `freshness` (a `time_range`/`freshness`), `news_word` | news | the APIs |
| `local_word` (weather, opening hours, nearby) | local | the APIs |
| `code_word` (programming words, `::`, `()`) | code | the APIs |
| `lookup_phrase` (what is, who was, definition of, chi era, che cos'è, qui était...) | encyclopedic | the offline library first |
| `short_name` (one to three plain words, no digit: a thing's name) | encyclopedic | the offline library first |
| `default` | general | the APIs |

For an encyclopedic query the offline library leads, and the APIs are asked only when it has no good hit (no result, or the
top result's title shares no meaningful word with the query), so lookups do not spend quota. The word lists can be extended
(`[routing.classifier]`: `news_words`, `code_words`, `local_words`, `lookup_phrases`, `short_words`), and any type can have
its own order (`[routing.types.news] order = [...]`). Every routing decision is a metric
(`eri_search_routing_total{type,rule,provider}`) and a log line with the type, the rule and the provider; never the query.

## Page fetcher

`POST /v1/fetch` with `{"url": "...", "max_chars": 20000}` (or `GET /fetch?url=...`) downloads one page and returns clean
Markdown. It is **off by default**: set `[fetch] enabled = true`. It needs a client like search does.

The answer carries `title`, `final_url`, `fetched_at`, `content_type`, `truncated`, `cached`, and `content`: the Markdown inside a
fixed envelope that says it is untrusted web content, data and not instructions, the same way mail and chat messages are
treated. A marker inside the page cannot close the envelope. No script runs: scripts, styles, menus, comments and hidden
nodes (`display:none`, `hidden`, `aria-hidden`, zero size) are dropped; headings, lists, tables, links, emphasis and code
are kept. A page over `max_bytes` (2 MiB) or `max_chars` (40,000) is cut and flagged `truncated`. HTML, plain text, Markdown,
JSON and XML are returned; PDF and other types are refused (`unsupported_content_type`).

**What it will never fetch.** The URL comes from a client, so it is checked as hostile input:

- only `http` and `https`, no credentials in the URL, only the ports in `[fetch] ports` (default 80 and 443);
- the name is resolved by the gateway itself and **every** address it resolves to must be public: loopback, private ranges,
  link-local (including the cloud metadata address), shared address space (CGNAT, Tailscale), IPv6 unique-local and
  link-local, multicast, unspecified and documentation ranges are refused, and so is an IPv4 address hidden inside an IPv6 one
  (mapped, compatible, NAT64, 6to4). A name that points both outside and inside is refused whole;
- the connection goes to the address that was checked (it is pinned; the name is looked up once per hop), so the name cannot
  change its answer between the check and the connection (DNS rebinding);
- IP literals in any spelling other than plain dotted decimal or bracketed IPv6, names such as `localhost` and `*.local`, and
  non-ASCII names are refused;
- every redirect hop is checked again, with the same rules, at most 5 hops;
- no proxy is used, the answer is size- and time-capped, compressed answers and unknown content types are refused.

Politeness: `respect_robots` (default on; the site's `robots.txt`, cached for an hour), a user agent you can set
(`user_agent`), a per-host rate (`per_host_per_sec`, `per_host_burst`), a per-consumer rate (`per_consumer_per_min`), a cache
(`ttl_secs`, `cache_entries`), and optional `allow_hosts` / `deny_hosts` lists (a name covers its subdomains).

```toml
[fetch]
enabled = true
respect_robots = true
per_consumer_per_min = 20
allow_hosts = []                    # empty = any public host
```

Metrics: `eri_search_fetch_total{consumer,result}`. Logs: status and latency, never the URL.

**A long page cache.** Pages change less often than search results, so a long `ttl_secs` is usually fine for reference reading:
`[fetch] enabled = true`, `ttl_secs = 172800` (48 h), `cache_entries = 300` (the default; it is a memory cache). It stays
off until you enable it in the operator's file; nothing in the search cache depends on it.

## Caps, spend, cache

- **Caps** per provider, per UTC day and month (`daily_cap`, `monthly_cap`; 0 = none). Counters are persisted (SQLite in
  `data_dir`) and the check and the increment are one transaction. A quota provider with **no cap at all** is not asked (reason `no_cap`, state `no_cap`): the gateway cannot know the
  free tier, so you set a cap, or lift the rule on purpose with `allow_over_cap = true`. A provider at its cap is skipped
  with the reason `cap_daily` or `cap_monthly`; going over needs the explicit flag `allow_over_cap = true` on that provider. The state
  becomes `alert` at 80% (`[budget] alert_at`). A call is counted when it is sent, whatever the answer. **Take the figures
  from your provider's dashboard**; this page does not state any provider's limits.
- **Global spend ceiling**: `cost_per_call` on a quota provider (an estimate, in the unit you choose) and
  `[budget] monthly_ceiling`; when the month's estimate reaches the ceiling no quota provider is asked any more (reason
  `budget_reached`). Free and local providers are not affected.
- **Cache**, shared by every client (the key holds no client, the entry holds only public results). How long an answer is
  reused depends on how fast it goes stale: the profile TTLs (`[profiles.<name>] ttl_secs`) default to **24 h** for
  `general` and `deep`, **48 h** for `academic`, `code` and `reference`, and **20 min** for `news` and `local`; a query that
  looks time-sensitive (weather, forecast, snow, prices, quotes, scores, traffic, availability, "today", "now", news, in
  English, Italian and a few French words) is capped at `[cache] volatile_ttl_secs` (default **1800 s**) whatever its profile.
  The key is a hash of the normalised query: case, accents, punctuation, spacing, common English/Italian stopwords, word
  order (kept when the query has `from`, `to`, `vs`, `da`, `prima`, `dopo`...) and tracking parameters (`utm_*`, `fbclid`,
  `gclid`, `ref`) do not change it; the query actually sent is never altered. No semantic (embedding) matching yet.
  `max_entries` bounds the cache (default 2000, memory and disk). `persist` is **on by default**: entries are kept in
  `eri-search.sqlite3` under `data_dir`, so a redeploy keeps them (it needs `data_dir` on a volume). Errors and empty or thin
  answers are never cached. A hit costs no cap and carries no client identity. Concurrent identical queries share one provider
  call. `eri_search_cache_total{result}` counts `hit`, `miss` and `bypass` (a `fresh` call). `POST /v1/admin/cache/clear`
  empties it.
- **Circuit breaker**: two consecutive failures (`[breaker] threshold`) open it for `base_secs`, doubling up to `max_secs`;
  a refused key, an empty quota or a rate limit open it at once (a key or quota problem for at least ten minutes). After the
  back-off one request goes through as the probe. State is in memory.
- **Throttle**: `rate_per_sec`, `burst`, `throttle_wait_ms` on a provider keep bursts away from the internal SearXNG: a
  request that would wait longer than `throttle_wait_ms` moves on (reason `throttled`).

## Configuration

A TOML file (`--config PATH` or `ERI_SEARCH_CONFIG`, default `/etc/eri-search/config.toml`); `eri-search check-config`
validates it. An unknown or wrong setting stops the service at start. Secrets come from the environment, never the file:
`BRAVE_API_KEY`, `TAVILY_API_KEY`, `EXA_API_KEY`, each also as `NAME_FILE=/run/secrets/...`. A provider without a key is
skipped, with the reason `no_key`.

```toml
[server]
listen = "127.0.0.1:8811"
data_dir = "/data"                  # the service's own SQLite file
kill_switch_file = "/data/KILL"     # create the file to stop answering, remove it to resume

[routing]
policy = "api_first"                # or "free_first"
min_engines = 2

[routing.types.news]
order = ["tavily", "brave", "searxng"]

[providers.kiwix]                   # the offline library (kiwix-serve), one book per provider
base_url = "http://kiwix:8080"
public_url = "https://library.example.org"   # what links in answers point at
content = "wikipedia_en_all_maxi_2026-02"   # the book's name in the library

[providers.searxng]
base_url = "http://searxng:8080"
rate_per_sec = 2.0
burst = 4

[providers.brave]
monthly_cap = 1000                  # from your provider dashboard
daily_cap = 50
cost_per_call = 0.005

[budget]
monthly_ceiling = 5.0

[cache]
max_entries = 2000
persist = true
volatile_ttl_secs = 1800

[profiles.general]
ttl_secs = 86400                    # 24 h; academic, code and reference default to 172800 (48 h)
```

Other variables: `ERI_SEARCH_KILL=1` starts the service switched off; `ERI_LOG_LEVEL` sets the log level.

The hosted providers have fixed hosts. Only the operator's file can name a URL; a request never can. A provider with an API
key must be reached over https (plain http only for a loopback host).

## Reading a page

Searching returns addresses; reading a page is a separate chain used by `read_url` and deep research (brain-assist,
`research_read.read_chain`). Every address is first checked to be public. Then, in order:

1. a **plain fetch** (fast, no extra service);
2. the **browser-grade readers** that are configured, for pages that need scripts: `FIRECRAWL_URL` (a self-hosted Firecrawl) and
   `CRAWL4AI_URL` (a self-hosted Crawl4AI, `CRAWL4AI_API_TOKEN` if it asks for one, `CRAWL4AI_FILTER` `raw` by default or `fit`);
   `WEB_READER` chooses: `auto` (every configured one, Firecrawl first, so a failure of one falls through to the other),
   `firecrawl` or `crawl4ai` (only that one);
3. a **paid scraping API** (`FIRECRAWL_API_KEY`, off without it and without `SEARCH_FIRECRAWL_MONTHLY_CREDITS`), see below;
4. the optional **last-resort reader** at `RESEARCH_READER_URL` (off by default; it sends the page address to that service, so name only one you run or trust).

A reader that answers a short anti-bot notice instead of the page is treated as a failure and the chain goes on. A reader that
fails with a retryable status is tried twice. The reason of every failed link is kept and shown when nothing could read the page,
for example `crawl4ai_timeout`, `firecrawl_429`, `thin`. Crawl4AI has no search, so the search fallback stays with Firecrawl
whatever `WEB_READER` says; `WEB_READER=crawl4ai` switches Firecrawl off everywhere while its URL stays set. Contract: SPEC
sections 929 and 948. Check: read a page that needs scripts and look at which reader the step timeline names.

### The paid link and its daily budget

The paid link is the only one that sends a page address to an outside company, so it is guarded twice and metered.

- **Budget.** `SEARCH_FIRECRAWL_MONTHLY_CREDITS` (the credits of your plan) and `SEARCH_FIRECRAWL_RENEWAL_DAY` (day of the month
  they renew, default 25; a day past the end of a short month means its last day). Each day may spend
  `credits left at the start of the day / days until renewal`, rounded up, so a quiet day leaves more to the following ones and
  a heavy day cannot eat the month. `SEARCH_FIRECRAWL_CREDITS_PER_READ` (default 1) is what one read counts; a call is counted
  when it is sent, whatever the answer. Counters live in `/data/read_paid_budget.json` (`READ_PAID_STORE`); when that file
  cannot be written the link stays off (it cannot keep the cap). Check the figures on your provider's dashboard.
- **Private addresses never leave.** Before any call the address must be `http(s)`, on port 80 or 443, without credentials, a
  dotted public name (no `localhost`, single-label names, `.local`, `.internal`, `.lan`, `.home.arpa`, `.ts.net` and similar,
  no numeric IP spellings such as `127.1`) or a public IP, and **every** address its name resolves to must be public (loopback,
  RFC 1918, link-local, CGNAT/Tailscale, IPv6 local ranges refused), so a name pointing inside is refused. If the provider reports
  that it was redirected to a private address, the answer is dropped.
- **Fail closed.** No key, no credits, budget used, private address or an unwritable counter: no outside call, and the reason
  (`paid_off`, `paid_budget`, `paid_private_url`, `paid_thin`...) is listed when nothing could read the page.
- `SEARCH_FIRECRAWL_API_URL` (default the provider's public API) changes the endpoint; the key is sent as a bearer header only.

## Where the settings are today

The gateway's behaviour is in its TOML file and the secrets in its environment (above). The assistant's own provider choice is in
`WEB_SEARCH_PROVIDER`, `WEB_SEARCH_FALLBACK` and `WEB_SEARCH_CAPS` ([Web search](../install/web-search.md)). Nothing shows a key.

## Metrics

`/metrics` has `eri_search_requests_total{consumer,provider,cached}`, `eri_search_cache_total{result}`,
`eri_search_errors_total{provider,kind}`, `eri_search_provider_calls_total{provider,class}`,
`eri_search_estimated_cost_total{provider}`, `eri_search_cap_used_ratio{provider,period}`, `eri_search_cap_alert{provider}`,
`eri_search_breaker_open{provider}`, `eri_search_pool_engines_ok|unresponsive|thin{provider}`,
`eri_search_budget_spent|ceiling`, `eri_search_skipped_total{provider,reason}`, `eri_search_routing_total{type,rule,provider}`.
Labels hold provider names and consumer names, never a query or a key.

## When nothing answers

The error is `503` with `error: no_provider_available` and a `providers` list that names every provider and why it did not
answer: `no_key`, `page_unsupported`, `circuit_open`, `throttled`, `cap_daily`, `cap_monthly`, `budget_reached`, `no_cap`, `client_budget`, `auth`,
`rate_limited`, `quota`, `unavailable`.

## Logs

One JSON line per provider call: provider, HTTP status, latency; one per routing decision: type, rule, provider. Never the
query, never a key.

## Running it

```
# .env
COMPOSE_PROFILES=search-gateway          # add search as well to run the self-hosted metasearch behind it
BRAVE_API_KEY=...                         # the keys are read by NAME; leave out a provider you do not use
ERI_SEARCH_ADMIN_TOKEN=<openssl rand -hex 32>   # opens the admin API; empty = no admin API
docker compose up -d eri-search
```

- Image `ghcr.io/enricof64/eri/eri-search`, built from `rust/bins/eri-search/Dockerfile` (static binary, no shell, read-only,
  all capabilities dropped, uid 10005). Health: `eri-search health` (the image's `HEALTHCHECK`).
- Port 8811 inside the container, **not published**. Consumers on the compose network use `http://eri-search:8811`. To reach
  it from elsewhere put a reverse proxy in front and keep client tokens on; do not open the port to a public address.
- Configuration: `install/eri-search.toml` (the default) or your own file with `ERI_SEARCH_CONFIG=/path` in `.env`. Hosts and
  URLs (including the offline library) are written there only.
- State: the volume `eri-search-data` (`eri-search.sqlite3`: counters, tokens, optional cache; `settings.json`: what the
  settings page saved). Back it up with the other SQLite volumes.

## Admin API (the settings page)

Exists only when `ERI_SEARCH_ADMIN_TOKEN` (or `_FILE`) is set, and only for that token: a client token and the network
allow-list do not open it. Without the variable every admin route is a 404.

| Route | Does |
|---|---|
| `GET /v1/admin/settings` | the running configuration (providers, caps, order per query type, cache, budget, profile TTLs), what is saved, `restart_required`. Secret **names** and whether they are present; never a value |
| `PUT /v1/admin/settings` | saves a change after the same validation as the start-up; refused whole if anything is wrong |
| `DELETE /v1/admin/settings` | forgets the saved settings (back to the file) |
| `GET /v1/admin/usage` | the same numbers as `/v1/usage`, without a client token |
| `GET`/`POST /v1/admin/tokens`, `DELETE /v1/admin/tokens/{name}` | client tokens; a new token's value is shown once |
| `POST /v1/admin/cache/clear` | empties the result cache |
| `POST /v1/admin/restart` | stops the process cleanly so that the container's restart policy applies the saved settings |

What a change can touch: `routing` (`policy`, `order`, `types.<kind>.order`), `providers.<name>` (`enabled`, `daily_cap`,
`monthly_cap`, `cost_per_call`, `allow_over_cap`, `key_env`), `cache`, `budget`, `profiles.<name>` (`ttl_secs`, `count`),
`clients` (defaults). It cannot touch a URL, a listen address or a key: `key_env` takes the **name** of the variable (capitals,
ending in `_KEY`), so the settings page can say "use `BRAVE_API_KEY`" but cannot read or invent a value, and cannot point a
provider at some other secret of the process.

A saved change takes effect at the next start (`restart_required: true` until then).
