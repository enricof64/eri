# ERI Search: what exists and what is missing

*State of `main` on 2026-12-25, with the open pull requests. Update this table as parts land.*

ERI Search is a standalone Rust service (`rust/bins/eri-search`) with a metasearch-compatible JSON API. Decisions that bind the
work: an **API-first** chain (Brave, then Tavily, then Exa, the self-hosted metasearch last); encyclopedic queries go to the
local offline library (kiwix) first; everything is configurable from the UI; keys are referenced by secret **name** only.

| Part | State | Where |
|---|---|---|
| Rust crate, `/search` (metasearch JSON) and `/v1/search` | in `main` | `rust/bins/eri-search/src/app.rs`, `compat.rs` |
| Providers: brave, tavily, exa, searxng, kiwix | in `main` | `src/providers/` |
| Provider chain, `api_first` / `free_first`, thin-pool rule, circuit breaker, throttle | in `main` | `engine.rs`, `config.rs` |
| Per-provider day and month caps (persisted), "no cap = not asked", spend ceiling | in `main` | `store.rs`, `engine.rs` |
| Result cache (in memory, optional persist, TTL per profile, single-flight) | in `main` | `cache.rs` |
| Kiwix route for encyclopedic queries | in `main` | `routing.rs`, `providers/kiwix.rs` |
| Tokens (hashed), per-client rate and monthly budget, network allow-list | in `main` | `clients.rs`, CLI `token add\|revoke\|list` |
| Metrics, `/v1/usage`, kill switch, structured logs without queries | in `main` | `metrics.rs`, `app.rs` |
| `/v1/fetch` with SSRF protection (`fetch.rs`, `ssrf.rs`, `html.rs`) | **open PR #495** | owner of `/v1/fetch`; nothing else touches it |
| Python result cache in brain-assist `websearch.py` | **open PR #477** | independent of the Rust cache |
| Packaging: Dockerfile, `.github/images.json` entry, compose profile, health check | **missing** | |
| Admin API (read and change settings, token management, reload) | **missing** | the config is a TOML file read at start; the CLI is the only way to manage tokens |
| UI settings page (provider order, caps, cache, tokens, kill switch; key names only) | **missing** | |
| brain-assist integration (a provider that calls the service), behind a flag, off by default | **missing** | `websearch.py` talks to the providers directly today; pointing `SEARXNG_URL` at the gateway works but is not a first-class setting |
| Operations notes for the owner (port, reverse proxy, firewall, secret names) | **missing** | `docs/operate/eri-search.md` says "packaging and the settings page follow" |

## Order of the remaining work

1. **Packaging and admin API** (one PR): Dockerfile, image entry, `search-gateway` compose profile with a health check;
   `/v1/admin/*` (settings, usage, tokens, restart), admin tokens separate from client tokens, settings stored in a file next
   to the database, secrets by name only. Tests with fake providers and invented data.
2. **brain-assist integration and UI settings** (one PR): `WEB_SEARCH_PROVIDER=eri-search`, off unless set; an admin proxy
   in brain-assist and a settings page that shows and edits provider order, caps and cache, and lists secret names.
3. After #495 merges: rebase, and let `read_url` use `/v1/fetch` when the gateway is configured.

## Rules kept throughout

- Not deployed by these changes; every new service is a profile that is off unless asked for.
- A key is never stored, shown or logged: the settings hold the name of the environment variable or secret file.
- Tests use fake providers and invented data; no network.
