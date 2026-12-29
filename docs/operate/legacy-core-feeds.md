# Legacy core feeds (finance and health)

Net worth and wearable scores belong to the finance and health add-ons, which brain-assist reaches
through their own services. Older installations also read them through the core API. Those routes are
now a **legacy path behind one switch**, and they are off on a fresh install.

## What the switch controls

`ERI_LEGACY_FEEDS` on `eri-brain-api`: `auto` (default), `on` or `off`.

| Value | Effect |
|---|---|
| `auto` | A feed is served only if the old variables of that feed are set in the core API process: finance = `WEALTHFOLIO_URL`, `WEALTHFOLIO_PASSWORD` or `WEALTHFOLIO_PASSWORD_FILE`; health = `WEARABLES_URL` or `WEARABLES_TOKEN`. |
| `on` | Both feeds are served, for an installation that configured the connector in the registry and set no variable. |
| `off` | Neither is served. |

Served means: `GET /v1/finance/overview`, `GET /v1/health/wearables` and the finance layer of
`POST /v1/ask` (and `ask_brain`). When a feed is off the routes answer `404` with
`X-Error-Code: feeds.legacy_off` before reading anything or building an upstream client, the finance
layer of `/v1/ask` comes back as an empty list, and `/v1/about` stops listing the two routes.
`/v1/today` and `/v1/stats` never used these feeds and are unchanged.

What still calls the legacy routes (each one shows "not configured" on a 404, nothing errors):
the app's Finance and Health screens, the briefing's sleep line, and the finance layer of `ask_brain`.
Switching a feed off therefore hides those; re-pointing them at the add-ons is the next step.

## The finance layer reads ERI Finance first

The finance layer of `/v1/ask` (and `ask_brain`) asks brain-assist (`/v1/internal/finance/brief`, the internal token, the
person's own identity) for the net worth and accounts of ERI Finance. Only when ERI Finance is not configured for that person
and the legacy feed is served does it call the old wrapper directly. `FINANCE_WEALTHFOLIO_ENABLED=0` on the core API
(the same switch as the finance service, see `finance-wrapper-source-off.md`) turns the finance feed off whatever
`ERI_LEGACY_FEEDS` says: no route and no layer of the core API contacts the wrapper. Documents already indexed from it stay. brain-assist honours the same switch: the app's classic finance section (`/v1/app/finance`)
answers 404 `finance.source_off` and calls nothing.

Location is not part of the switch: `/v1/location/*` and the `where_am_i` / `where_was_i` MCP tools
stay in the core and are fed by a phone or Dawarich source. Without a source they answer with a plain
"not configured" text.

## Changes that need an operator decision

1. **The Wealthfolio default URL is gone.** It used to be built from the primary user's name
   (`wealthfolio_<user>`). If your core API relied on that default, set `WEALTHFOLIO_URL` explicitly
   (or save the URL in the Wealthfolio connector of the user). A first-run seed of the registry now
   stores the Wealthfolio row only if both the password and `WEALTHFOLIO_URL` are set.
2. **If the core API process has none of the old variables** (credentials only in the connector
   registry, or only in the add-on's own environment), `auto` leaves both feeds off. To keep the app's
   Finance and Health screens and the finance layer of `ask_brain` working, set `ERI_LEGACY_FEEDS=on`
   on the core API and restart it.
3. To retire the legacy path once nothing needs it: set `ERI_LEGACY_FEEDS=off`.

## Ingest sources from connectors

The nightly ingest cycle now builds its list of sources from the connector registry: a connector
declares `ingest_sources = ((source_id, "package.module:function", order), ...)`. The built-in sources
keep their names, order and behaviour. An add-on can ship a connector file in a directory listed in
`ERI_EXTRA_CONNECTORS` (colon-separated) and its source runs in the same cycle, after the built-in
ones and before `digest`.
