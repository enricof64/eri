# ERI Search

A small web-search gateway. Consumers (the assistant, the terminal, the dashboard, external services) call one endpoint
instead of a search engine. It speaks the SearXNG JSON API, so a consumer only changes its base URL, and it decides which
provider answers each query.

This page grows over several changes. So far: the API, the providers and the chain; caps, spend ceiling, cache, circuit
breaker, metrics and the routing by query type. Clients and tokens, the packaging and the settings page follow. Until
clients and tokens land there is no authentication: keep the default listen address, `127.0.0.1:8811`.

## What it does

- `GET /search?q=...&format=json[&language=it][&pageno=2][&categories=news][&time_range=week]` returns a SearXNG-shaped
  answer (`results[]` with `url`, `title`, `content`, plus `query`, `number_of_results`, `answers`, `infoboxes`,
  `unresponsive_engines`).
- `POST /v1/search` with `{"query": "...", "language": "it", "count": 8, "freshness": "week"}` returns the typed answer and
  names the `provider` that served it and whether it came from the cache (`cached`).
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
- **Cache** for identical normalised queries: `[cache] ttl_secs` (default 900 s) for recent topics, `static_ttl_secs`
  (default 6 h) for static ones (general, code and lookup queries without a freshness hint), `max_entries`, `persist`
  (off by default). Errors and empty or thin answers are never cached. A hit costs no cap and carries no client identity;
  the key is a hash, the query text is not stored. Concurrent identical queries share one provider call.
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
ttl_secs = 900
static_ttl_secs = 21600
```

Other variables: `ERI_SEARCH_KILL=1` starts the service switched off; `ERI_LOG_LEVEL` sets the log level.

The hosted providers have fixed hosts. Only the operator's file can name a URL; a request never can. A provider with an API
key must be reached over https (plain http only for a loopback host).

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

## Install

The image is `eri-search` (built with the others, `scratch`, one static binary, non-root uid 10004). Nothing is on by default:
without a configuration it starts, answers `/health`, and refuses everything else.

```yaml
# compose project "search"; not part of the default stack (profile)
services:
  eri-search:
    image: ghcr.io/example/eri-search:<tag>      # your registry and a pinned tag
    profiles: ["search"]
    restart: unless-stopped
    user: "10004:10004"
    read_only: true
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]
    mem_limit: 256m
    memswap_limit: 256m
    pids_limit: 128
    cpus: 1.0
    healthcheck:
      test: ["CMD", "/eri-search", "health"]
      interval: 30s
      timeout: 3s
    volumes:
      - ./config.toml:/etc/eri-search/config.toml:ro
      - eri-search-data:/data
    environment:
      BRAVE_API_KEY_FILE: /run/secrets/brave
      TAVILY_API_KEY_FILE: /run/secrets/tavily
      EXA_API_KEY_FILE: /run/secrets/exa
    secrets: [brave, tavily, exa]
    networks:
      search: {}                                # its own network: only the consumers and SearXNG join it
    # no ports: a consumer reaches it by name on the shared network; publish one only to the address that needs it

networks:
  search:
    driver: bridge
    ipam:
      config: [{ subnet: 192.0.2.0/24 }]        # an explicit subnet of your own; this one is a documentation example

volumes:
  eri-search-data: {}

secrets:
  brave: { file: ./secrets/brave }              # one file per key, never in the compose file or the image
  tavily: { file: ./secrets/tavily }
  exa: { file: ./secrets/exa }
```

Keys are read from the file named by `NAME_FILE` first, then from `NAME`; they are never logged and never in a response. The
service holds no other credential and has no Docker socket. Put the consumers (and SearXNG, and the offline library) on the
`search` network, and give the consumers no other route to it. `docker compose --profile search up -d`.

## Switching a consumer from SearXNG

A consumer that calls SearXNG with `GET <base>/search?q=...&format=json` only changes its base URL (`SEARXNG_URL`) to
`http://eri-search:8811` and, outside the allow-listed network, adds `Authorization: Bearer ers_...`. It reads `results[]`
(`url`, `title`, `content`), `answers`, `infoboxes` and `unresponsive_engines` as before. A consumer that wants more (the
provider, the cache flag, a profile, the page fetcher) uses `POST /v1/search` and `POST /v1/fetch`.

## An external service or chat

1. `docker exec eri-search /eri-search token add --name partner-chat --rate 30 --budget 200` (or the settings page); give the token to the service.
2. Publish it under a dedicated hostname behind your reverse proxy (`search.example.org`), with TLS, and a proxy rule that passes
   only `/search`, `/v1/search`, `/v1/fetch` and `/health`. Do not add the proxy's address to `allow_cidrs`.
3. The token is the identity: its rate and its monthly budget of quota calls bound what that service can spend, and `eri-search
   token revoke --name partner-chat` cuts it off at once.

## What the limits mean

- A **cap** is yours: the number of calls you allow per day or month at one provider. The gateway stops there. The figures of a
  provider's free tier, and whether a call is counted when it fails, are on **that provider's dashboard**: check them there and
  set the caps below them. This page states none.
- The **spend ceiling** is an estimate you give (`cost_per_call`); it is not read from any bill.
- A **client budget** counts quota-provider calls made on that client's behalf. Cache hits and free providers do not count.
- Counters are per UTC day and month, kept in the service's own SQLite file. Back that volume up if the counts matter.

## Network and firewall

The profile is the one of [public-exposure.md](../dev/public-exposure.md), with the allow-list the service really needs. The
container's own network is shared only with its consumers and SearXNG. The host firewall (per container address or subnet)
applies, in this order:

| Direction | Allowed | Why |
|---|---|---|
| in | the consumers' addresses, tcp 8811 | the API |
| out | the internal SearXNG address and port | the free provider |
| out | the offline library's address and port | lookups |
| out | the resolver, udp and tcp 53 | names of the hosted providers (and, with the fetcher, of any site) |
| out | the provider hosts you use, tcp 443: `api.search.brave.com`, `api.tavily.com`, `api.exa.ai` | the APIs. Firewalls match addresses: resolve and refresh them, or use an egress proxy that matches names |
| out | **everything else: drop** | |

With the page fetcher **off** this is the whole profile, and it is the strict one. With it **on**, the service must reach any
public site on tcp 80 and 443: allow those ports to the public internet and drop the private, loopback, link-local and shared
ranges (the same refusals the fetcher applies itself, as a second line of defence), keep everything else dropped, and keep the
fetcher's own limits low.

Roll it out in two steps. First in **log mode**: a rule that logs (does not drop) new outgoing connections of the subnet that
match none of the allowed rows, run for a few days of real use, and read the log for hosts you did not expect. Then in
**enforce mode**: the same rule with `DROP`. Probe it afterwards from inside the container namespace with a throwaway, the way
`scripts/public-exposure-check.sh` does for the public services: a provider host must connect, a LAN address must not.

## The admin API (for the settings page)

Everything above can be edited from a page instead of a file. The page talks to a small **admin API**, which is **off by
default**: it has its own listen address and its own token, separate from the clients' tokens.

```toml
[admin]
listen = "127.0.0.1:8812"           # empty (the default) = no admin API at all
```

and `ERI_SEARCH_ADMIN_TOKEN` (or `ERI_SEARCH_ADMIN_TOKEN_FILE`), at least 24 characters, from your secrets manager. The service
refuses to start with an admin address and no such token. Keep the listener on the private side (the dashboard's server calls
it; never publish it).

What it does, under `/admin/v1/`: `GET state` (the settings in force, the stored overrides, the list of keys that can be
changed, the version, a `config_error` when the stored overrides could not be applied), `PUT config` (new overrides, checked
by the same parser as the file, stored as a new version, in force at once), `GET config/versions`, `POST config/rollback`
(stores the old overrides as a new version, so the history stays whole; the last 50 are kept), `POST reload` (re-reads the
overrides and the key files, after a key was replaced), `POST cache/purge`, `GET usage` (with the clients), and the clients'
tokens: `GET`/`POST tokens`, `PUT`/`DELETE tokens/{name}`. A new token is in the answer of its creation and nowhere else.

What it can change: the policy and the order, per-type orders, the classifier word lists, each provider's enabled flag, class,
caps, cost, throttle and timeout, the profiles (order, TTL, result count), the spend ceiling and alert level, the breaker, the
loop guard, the cache switch and the clients' default limits. What it **cannot**, however it is asked: a URL, a listen address,
the data directory, the network allow-list, the fetcher, or a key. These stay in the settings file and need a restart. A key
is never read or written through it: the state says `configured: true|false` and the **name** of the secret
(`BRAVE_API_KEY`); the page lets the operator pick another name (`key_env`, an environment variable name and nothing else), and
that secret must already be in the container's environment or files, put there by your secrets manager.

The stored overrides are applied at start on top of the file; if they no longer validate (a provider removed from the file, a
key name that went away), the file alone is used and `config_error` says why. Failed token guesses on the admin listener are
slowed down on a shared bucket.

## The settings page (dashboard)

In the dashboard, **Settings, Admin, Services, Web search** (administrators only) edits the same things as the admin API: policy and
order, the order per kind of query, the classifier's extra words, each provider (on or off, the name of its secret and whether
it is configured, caps per day and month, cost per call, the explicit "allow over cap" switch), the spend ceiling and alert level,
the profiles (cache time, result count, order), the clients' defaults, the loop guard, the clients' tokens (a new token is shown
once on the page), the usage of each provider and client, and the version history with a rollback. Strings are in English and
Italian. A save is validated by the gateway itself; an invalid value comes back as a sentence and nothing is stored.

The browser never talks to the admin API and never sees its token. The dashboard calls brain-assist as the signed-in person
(`/assist/v1/app/search-admin/...`); brain-assist checks that she is an administrator and forwards only the admin API's own paths
to the gateway with the admin token, which lives only in brain-assist's environment:

| Variable (brain-assist) | Meaning |
|---|---|
| `SEARCH_ADMIN_URL` | the admin listener of the gateway, for example `http://eri-search:8812` (empty = the page says it is not set up) |
| `SEARCH_ADMIN_TOKEN` or `SEARCH_ADMIN_TOKEN_FILE` | the same value as the gateway's `ERI_SEARCH_ADMIN_TOKEN` |

Put the gateway's admin listener on a network that only brain-assist shares with it (not the consumers' `search` network).
