## 996. Connect GitHub with the device flow: only the App's public client id (2026-12-22, branch `feat/github-device-flow`)

Extends §89 («Connetti GitHub», the web sign-in). Modules: brain-assist `code/github_users.py`, `integrations.py`,
`tools/github.py`; dashboard `tabs/github-connect-dialog.js` (new), `tabs/github-connect.js`, `nginx.conf`.
Operator guide: `docs/operate/github-app.md`; manifest: `docs/operate/github-app-manifest.json`.

Why: §89's sign-in needs the operator's own App (id, private key, **client secret**, an https **callback URL**). A
self-hosted ERI behind Tailscale has no public callback, and every operator creating an App is friction. GitHub's
**device flow** needs none of that: only the App's public `client_id`. One shared App («ERI») can serve every
instance, and the person signs in with their own GitHub account. Pasting a token stays as «Advanced» and for
Forgejo.

### 996.1 Configuration

`GITHUB_APP_CLIENT_ID` (public; default = the constant `DEFAULT_CLIENT_ID` in `github_users.py`, empty until the
maintainer has created the App) and `MCP_SECRET_KEY(_FILE)` (encrypts the tokens). Optional `GITHUB_APP_SLUG` (default
`DEFAULT_SLUG`): the link to the App's installation page, where the person picks the repositories. **No client
secret, no callback, no private key.** Unset client id (or no key) = `available: false`: the button is not drawn and
the token path is what the person sees. When the install also has the §89 web sign-in (`methods.web`), that one is
used for the button; the device flow is used when only `methods.device` is true.

### 996.2 Routes (`/v1/github/device/…`, dashboard session only, `403 github.web_only` for a bearer token)

| Route | What |
|---|---|
| `POST /device/start` | `POST github.com/login/device/code` with `client_id` and `scope=offline_access` (expiring token + refresh token even if the App's own setting is off). Answers `{flow_id, state: "pending", user_code, verification_uri, expires_in, interval, retry_in, install_url}`. The `device_code` is kept server-side, encrypted, and never returned. `verification_uri` is GitHub's own page (anything else is replaced by `<web>/login/device`). Five starts per person per ten minutes (`429 github.rate_limited`); a new start cancels the previous pending flow. `409 github.device_disabled` when the App has «Enable Device Flow» off. |
| `POST /device/{flow_id}/poll` | The client may call as often as it likes; the **server** contacts GitHub (`POST /login/oauth/access_token`, `grant_type=urn:ietf:params:oauth:grant-type:device_code`) at most once per `interval`, else answers `pending` with `retry_in`. `authorization_pending` → keep; `slow_down` → interval +5 s (or GitHub's new value if larger); `expired_token` or our own `expires_in` clock → `expired`; `access_denied` → `denied`; `device_flow_disabled`/others → `error` + code. Four consecutive network failures → `error: github.unreachable`. Terminal states are not asked again. On success: tokens saved encrypted (`gh_users.flow = "device"`), `/user` read (login, id, name, avatar as a small `data:` image: the dashboard's CSP allows no third-party image host), the ERI Code connection created, the installations read: `{state: "done", status: <GET /v1/github>}`. |
| `DELETE /device/{flow_id}` | Cancel a pending flow. |

A web sign-in (§89) made later by the same person replaces the marker (`flow = "web"`): its tokens refresh with the
secret. **Work spaces:** linking an *installation* needs the App's private key (it mints installation tokens), so on
a device-only install `POST /v1/github/spaces/{id}/installations` answers `409 github.no_app_key` and `available`
is empty; a person's own connection can still be linked to a space through ERI Code's connections (§54.7).

A flow belongs to the person who started it (`404 github.no_flow` for anyone else, even with a valid id). Everything
after success is §89 unchanged: ERI Code (clone, push, draft PR, the runner's `/v1/code/github-app/token`), the
repository inventory, ERI Chat's `github_*` tools and the work-space links read the person's user token; the App's
permissions bound what it can do.

### 996.3 Tokens, refresh, revocation

- The user token (`ghu_…`, 8 h) and refresh token (`ghr_…`, 6 months, single use) are encrypted at rest, never
  returned or logged. A token within 10 minutes of expiry is refreshed before use, **with the `client_id` alone**:
  GitHub's docs ask `client_secret` for a refresh «unless the user access token was generated using the device
  flow». A refused refresh marks the connection `broken` (`connected: false, broken: "refresh_refused"`): the card
  asks to connect again, the ERI Code row shows `ok: false`, and `forges.ready` answers `409 github.reconnect`.
- **Known limit, by design: remote revocation needs the client secret.** `DELETE /applications/{client_id}/grant` and
  `/token` require Basic `client_id:client_secret` (GitHub docs); a device-only install has none (and must not).
  «Disconnetti» then deletes everything locally (tokens, installations, the ERI Code row and its links into work
  spaces) and answers `{connected: false, revoked: false, revoke_url}`; the UI points to
  `github.com/settings/apps/authorizations`, where the person can revoke. The access token expires on its own within 8
  h. An install that also holds the secret (the §89 App) still revokes remotely.
- Audit lines (`github.audit device.start|connected|denied|expired|cancelled|rate_limited user=… `): names and
  outcomes, never a code or a token.

### 996.4 Permissions the App asks (from what the code calls with the person's token)

Metadata **read** (always); Contents **read/write** (clone, branch push); Pull requests **read/write** (draft PR,
`pr_state`); Actions **read** (`forge_view` lists workflow runs); Issues **read/write** (ERI Chat's `github_issues`
tools read; the tracker sync of a work space writes comments and labels, and a person's connection linked to a space
(§54.7) is a credential it may use). Not requested: Checks (nothing calls check-runs), Administration (no
repository creation: `create_repo` stays false for App connections, §89.4), webhooks and events (none). Fine-grained access is
the installation: the person chooses the repositories on GitHub; the card lists them and links to the page.

### 996.5 Egress

Only `github.com` (device code, token) and `api.github.com` (`/user`, `/user/installations`, REST calls), the same
hosts §89 and the forge code already use (`CODE_GITHUB_WEB`, `CODE_GITHUB_API`), plus **one deliberate
addition**: the avatar host `*.githubusercontent.com`, fetched once at connect and kept as a `data:` image (the only
CSP-safe way to show it; if brain-assist sits behind an egress allowlist the avatar simply never appears, nothing else
breaks). code-runner gets no new host: it still receives the token from
brain-assist for one approved push.

### 996.6 Web

`GithubConnectDialog` (`js/tabs/github-connect-dialog.js`): the code in large type with «Copy code», «Open GitHub»
(opens `verification_uri` in a new tab, also at start), a waiting state, success (avatar, name, @login, «Choose
repos» link), denied / expired / disabled / rate-limited / error with «Try again». i18n keys
`tab.sistema.github.dialog.*`. nginx proxies `github/device/start` and `github/device/gd1.<24>(/poll)?` only.
`GET /v1/github` also answers `methods: {web, device}`, `name`, `avatar_url`, `flow`, `revoke_url` (the Android
status model ignores unknown keys). `available` is now true with the client id alone, while
`POST /v1/github/connect` (the browser sign-in) still answers `409 github.unavailable` without the §89 half: a client
that offers the browser sign-in must gate it on `methods.web`. No shipped client calls `connect` from this tree
beyond the typed `GithubApi`; Android keeps the §89 browser sign-in; a native device-flow screen is not part of this section (the routes are
dashboard-session only on purpose, like `/callback`).

### 996.7 Tests

`tests/test_github_device.py` (fake GitHub, no network): code shown and device code absent from answers, logs and
the database; pending → success; the interval enforced whatever the client does; `slow_down`; denied, expired (by
GitHub and by our clock), device flow disabled; foreign `verification_uri` replaced; per-person isolation and bearer
refusal; rate limit and cancel; GitHub unreachable is bounded; refresh with no secret keeps the connection; a refused
refresh → needs reconnect; disconnect without and with the secret; config unset or no key = unavailable; tokens
encrypted at rest. Dashboard: `tests/github-connect.test.mjs` (`deviceView`, `connectMethod`, nginx routes).
