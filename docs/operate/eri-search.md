# ERI Search

A small web-search gateway. Consumers (the assistant, the terminal, the dashboard, external services) call one endpoint
instead of a search engine. It speaks the SearXNG JSON API, so a consumer only changes its base URL, and it decides which
provider answers each query.

This page grows over four changes. The first one ships the API, the providers and the chain; caps, cache and metrics,
clients and tokens, and the packaging follow. Until the third change there is no authentication: keep the default
listen address, `127.0.0.1:8811`.

## What it does today

- `GET /search?q=...&format=json[&language=it][&pageno=2][&categories=news][&time_range=week]` returns a SearXNG-shaped
  answer (`results[]` with `url`, `title`, `content`, plus `query`, `number_of_results`, `answers`, `infoboxes`,
  `unresponsive_engines`).
- `POST /v1/search` with `{"query": "...", "language": "it", "count": 8, "freshness": "week"}` returns the typed answer and
  names the `provider` that served it.
- `GET /health`.

Providers: `searxng` (your internal instance), `brave`, `tavily`, `exa`. A provider is one adapter in
`rust/bins/eri-search/src/providers/`; adding another is one struct and one line in the registry.

## Routing

The default policy is **free first**: the internal SearXNG is asked first while its pool is healthy, then the quota
providers in the configured order. `policy = "api_first"` reverses it. A SearXNG that answers with fewer than
`min_engines` working engines (default 2), or whose engines report CAPTCHA, access denied, too many requests or
suspension, is treated as thin: the next provider is asked straight away, and the thin answer is returned only when no
other provider can answer.

A simple classifier (news, code, local, general) can pick a different order per kind of query.

## Configuration

A TOML file (`--config PATH` or `ERI_SEARCH_CONFIG`, default `/etc/eri-search/config.toml`); `eri-search check-config`
validates it. An unknown or wrong setting stops the service at start. Secrets come from the environment, never the file:
`BRAVE_API_KEY`, `TAVILY_API_KEY`, `EXA_API_KEY`, each also as `NAME_FILE=/run/secrets/...`. A provider without a key is
skipped, with the reason `no_key`.

```toml
[server]
listen = "127.0.0.1:8811"
max_query_chars = 400
kill_switch_file = "/data/KILL"     # create the file to stop answering, remove it to resume

[routing]
policy = "free_first"               # or "api_first"
min_engines = 2

[routing.types.news]
order = ["tavily", "brave", "searxng"]

[providers.searxng]
base_url = "http://searxng:8080"    # your internal instance; only providers you list here are used

[providers.brave]
class = "quota"
```

Other variables: `ERI_SEARCH_KILL=1` starts the service switched off; `ERI_LOG_LEVEL` sets the log level.

The hosted providers have fixed hosts. Only the operator's file can name a URL; a request never can.

## When nothing answers

The error is `503` with `error: no_provider_available` and a `providers` list that names every provider and why it did not
answer: `no_key`, `page_unsupported`, `auth`, `rate_limited`, `quota`, `unavailable`.

## Logs

One JSON line per provider call: provider, HTTP status, latency. Never the query, never a key.
