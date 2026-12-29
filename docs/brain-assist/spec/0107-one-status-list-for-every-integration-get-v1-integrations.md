## 107. One status list for every integration: GET /v1/integrations (2026-10-27, branch `feat/integrations-status`)

**Why.** Every screen derived «connected» from its own source: the ingest status row (web → Connettori), mem0-api's
environment (web → Collegamenti, while the credentials of Home Assistant and the mail live in brain-assist's and the
media services' in media-agent's), the GitHub App (ERI Brain's «Connetti GitHub»), nothing at all for Kiwix,
Valhalla and the map tiles. Working integrations showed «non collegato». Now the server decides once, from every
source, and every client (web, ERI Brain, ERI Chat, a future desktop app) renders the same answer. Clients never
compute a state: they show `state`/`message` and link `configure_at`. Settings are edited on the web only.

**Contract** — `GET /v1/integrations[?user_id=]` (any principal, `p.ensure(user_id)`):
`{version: 1, user_id, generated_at, web_base, items: [...], errors: [...]}`. Each item:
`id` (stable: catalog key, `github_app`, `github_connect`, `forge:<id>`, `space-forge:<id>`, `tool:<slug>`, add-on name),
`name`, `kind` (`personal` | `space` | `server` | `addon` | `tool_server`), `state` (below), `reason` (stable snake_case
code, clients translate it), `message` (short Italian fallback; names the service or the missing fields),
`configure_at {route, web}`, `provided_by`, `used_by`, `verified`, `checked_at` (ISO or null), `note`.

- Five states, the same everywhere: `connected`, `needs_action` (missing fields, failed import, rejected token,
  add-on not responding), `off`, `provided_by_server`, `unavailable` (this server lacks the piece).
- `configure_at.route` ∈ `settings.links`, `settings.connectors`, `settings.models`, `settings.tools`,
  `settings.github_app`, `settings.spaces`, `server.env`; `web` is the dashboard path `/?settings=<section>&focus=<id>` (`/?studio=tools&focus=<slug>` for
  `settings.tools`, §108)
  (`null` for `server.env`: set in the server environment). `web_base` (env `WEB_PUBLIC_URL`, https only) lets an
  app build the absolute link; the dashboard opens the section from the query (`js/settings-link.js`).
- `provided_by`: `registry`, `server:<service>`, `connector:<key>`, `forge`, `github_app`, `env`, `""`.
- `verified=false` only when the state is a catalog declaration nobody here can check (media-agent's environment).
- `errors` names the parts that could not be read (`registry`, `github`, `forges`, `tools`, `addons`); their rows are
  left out, the endpoint still answers 200. No secret, URL or host name ever appears.
- Versioning: additive fields keep `version: 1`; a breaking change is `version: 2`, both served for one release.

**Connectors.** mem0-api `GET /v1/internal/integrations?user_id=` (service token, blocked in nginx like the other
internal routes) returns per catalog connector only booleans and labels: `row` (a saved non-empty row; multi-account:
≥ 1 instance), `missing`, `env` (mem0-api's environment supplies fields: primary user or shared only), the
`ingest` run (`status`, `last_completed_at`, `error`), and the new catalog attributes `provided_by` (whose
environment holds a server-wide credential for the primary user: `brain-assist` for home_assistant and email,
`media-agent` for the media services, `mem0-ingest` for immich, wearables, hinotes) and `reuses` (caldav → nextcloud).
brain-assist decides, first rule wins:
1. `row` or usable `env` → `needs_action` if fields are missing or the last import failed, else `connected`
   (`provided_by_server` when only mem0-api's environment provides it);
2. primary user, `reuses` a configured connector → `connected`, «Usa le credenziali di Nextcloud»;
3. primary user, `provided_by=brain-assist` → checked against brain-assist's own env (HA_URL+HA_TOKEN, the himalaya
   config) → `provided_by_server`; another service except mem0-ingest → `provided_by_server`, `verified=false`;
4. primary user and the ingest ran → `provided_by_server` (`needs_action` if it failed);
5. otherwise `off`.

**GitHub.** Two rows, on purpose: `github_app` (the install's App; `unavailable` «manca la GitHub App» when
`GITHUB_APP_ENABLED` is on but no App is configured) and `github_connect` (the person's «Connetti GitHub», which gives
ERI Chat its GitHub tools). The pasted GitHub/Forgejo tokens are separate `forge:<id>` rows, used by ERI Code and
Lavoro, and stay `connected` when the App is missing; the `note` says this in one line.

**Tool servers** (`tool:<slug>`): off when disabled, `needs_action` after a failed call, else `connected`.
**Add-ons**: Kiwix (`/`), Valhalla (`/status`) and the map tiles (tile 0/0/0) are probed with a GET, 2 s timeout,
result cached 60 s per process; voice STT/TTS, reasoning levels and weather come from the environment. The optional
`ocr` add-on (only when `OCR_PROXY_URL` is set in brain-assist; probes GET `<url>/health`, 2 s, cached 60 s) shows
`provided_by_server` / `unavailable` depending on the probe.

**Template field**: each item now includes `template` (stable MCP template id, or `null`). Integration rows that a native
Studio template covers show «Integrato» instead of «+» (e.g. `home_assistant`, `paperless`, `github`). Connectors
`home_assistant` → `"home-assistant"` and `paperless` → `"paperless"`, GitHub token/App → `"github"`, Forgejo → `null`.

**Consumers in this release:** web Impostazioni → Connettori (catalogue chips) and → Collegamenti (badges, «Fornito dal
server (brain-assist)», «Usa le credenziali di Nextcloud», plus read-only GitHub, tools and server features), ERI Brain
→ Sistema («Collegamenti e funzioni», read-only, «Configurato in … ›» opens the web). ERI Chat follows (plan PR 3).


**Card contract (additive; every old field is unchanged).** Each item also carries: `reason_code` (same value as `reason`,
the stable code a client translates; the Italian `message` stays only as the fallback), `reason_args` (values a translated
sentence needs, e.g. `{"fields": [...]}`, `{"name": ...}`, `{"days": 5}`, never a secret), `error` (`{code, hint_key}` when
`state` is `needs_action`, else `null`; `hint_key` is the web catalogue key `tab.sistema.int.reason.<reason>`), `last_ok_at`
(last time it was seen working: the check time while it works, or what the source says; `null` when unknown) and
`actions[]`: `reconnect` (needs re-linking: expired Google/GitHub/token/bank consent; carries `route` and `web`), `retry`
(look again; no destination) and `configure` (open its settings; absent on server-environment items).

**Bank feeds** (`kind: "bank"`, id `bank:<ref>`, the opaque handle of the finance service): read from the finance read
contract (`native/connections`) with the caller's own identity, only when `FINANCE_VIEW_ENABLED` is on; cached 60 s, 4 s
timeout. Consent over -> `needs_action` / `consent_expired`; ending -> `consent_expiring` (`reason_args.days`); a failed
sync -> `bank_error` (`error.code` is the finance error code); no data for days -> `bank_stale`. Not linked / off / not
registered leave no rows and no error; any other failure is named `banks` in `errors`. The Finance page keeps its detailed card.
