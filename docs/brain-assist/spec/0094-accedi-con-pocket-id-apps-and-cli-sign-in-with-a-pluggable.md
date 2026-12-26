## 94. «Accedi con Pocket ID»: apps and CLI sign in with a pluggable identity provider (2026-10-20, branch `feat/oidc-login-server`)

The device signs in with the provider, then exchanges the provider's `id_token` once for the same `sbmcp_`
device token «Collega l'app» gives. Decision and alternatives: ADR 0007. The QR/code/pasted-token paths and the
dashboard login are unchanged.

### 94.1 Provider configuration (brain-assist)

`ERI_AUTH_PROVIDERS` (JSON array) or `ERI_AUTH_PROVIDERS_FILE` (path to the same JSON). Each object:

| Key | | Default |
|---|---|---|
| `id` | `[a-z0-9][a-z0-9_-]{0,31}`, unique | required |
| `name`, `icon` | button label, icon URL (https) | `id`, none |
| `type` | verifier: `oidc` built in; more via `ERI_AUTH_PLUGINS` (§94.5) | `oidc` |
| `issuer` | exact `iss`; discovery at `{issuer}/.well-known/openid-configuration` | required for `oidc` |
| `client_id` | the public client the apps and the CLI use | required for `oidc` |
| `audiences` | accepted `aud` values | `[client_id]` |
| `scopes` | requested scopes | `["openid","profile","email"]` |
| `flows` | `device` (CLI), `pkce` (apps) | both |
| `algorithms` | accepted JWS algorithms (never `none`/`HS*`) | `["RS256","RS384","RS512","ES256","ES384","EdDSA"]` |
| `max_age_s` | refuse an `id_token` issued longer ago | `600` |
| `map` | identity → ERI user, §94.2 | `{"claim":"sub","env":"OIDC_SUB_MAP"}` |
| `require_groups` | at least one of these in the `groups` claim | none |

Without a list, `ERI_APP_OIDC_CLIENT_ID` + `ERI_APP_OIDC_ISSUER` (compose: `OIDC_ISSUER_URL`) define one provider
`pocket-id`, name `ERI_APP_OIDC_NAME` (default «Pocket ID»), icon `ERI_APP_OIDC_ICON`, default map. Neither: no
provider, the routes answer an empty list / 404 and the clients show only the QR/paste.

### 94.2 Mapping (fail closed)

- `{"claim":"sub","env":"OIDC_SUB_MAP"}` — the same `sub=alice+assistant,…` list as the MCP servers; the
  **first** user of the set is the person (the token's scope is computed by mem0-api as `@me` anyway).
- `{"claim":"sub","users":{"<sub>":"alice"}}` — inline.
- `{"claim":"email","registry":true}` — opt-in: `email` must be present **and** `email_verified` must be `true`,
  then `GET /v1/users/by-email` (the same lookup as the dashboard identity).
- Anything unmapped, inactive, an agent or a shared account → 403 `auth.identity_unknown`, nothing minted.

### 94.3 Routes (brain-assist)

`GET /v1/auth/providers` — public, cached 5 min. Never contains a secret:

```json
{"providers": [{"id": "pocket-id", "name": "Pocket ID", "icon": null, "type": "oidc",
  "issuer": "https://auth.example.org", "client_id": "…", "scopes": ["openid","profile","email"],
  "flows": ["device","pkce"], "authorization_endpoint": "…", "token_endpoint": "…",
  "device_authorization_endpoint": "…"}], "default": "pocket-id"}
```

The endpoints come from the provider's discovery document (cached 1 h); when the server could not fetch it they
are absent and the client reads `{issuer}/.well-known/openid-configuration` itself.

`POST /v1/auth/exchange` — public (no bearer: the device has no token yet).

```json
{"provider": "pocket-id", "id_token": "eyJ…", "nonce": "…optional…",
 "device": {"kind": "app" | "cli", "name": "Pixel 9", "app": "brain" | "chat" | "notes" | "tasks" | "finance" | "mail" | "cli"}}
```

→ `200 {"token": "sbmcp_…", "name": "app-alice-pixel9", "user_id": "alice", "label": "Alice · Pixel 9",
"expires_at": "…"}` with `Cache-Control: no-store`. Name: `app-<user>-<slug(device.name)>`, the CLI
`app-<user>-eri-cli-<slug>`; `-2`, `-3`… when taken. Errors (`{"error":{"code"}}`): 400 `auth.bad_request`,
404 `auth.provider_unknown`, 401 `auth.idp_token_invalid` (signature, `iss`, `aud`, `exp`/`nbf`, age, nonce,
replay), 403 `auth.identity_unknown` / `auth.group_denied`, 429 `auth.rate_limited`, 503 `auth.unavailable`.

Checks: JWS signature against the provider JWKS (refetched at most once a minute on an unknown `kid`), `alg`
from the allow-list and matching the key, `iss` exact, `aud` ∋ an accepted audience (and `azp` = `client_id`
when `aud` has several), `exp`/`nbf` with 60 s leeway, `iat` within `max_age_s`, `nonce` equal when the client
sends one, each `id_token` usable once (SHA-256 kept until its `exp`). Rate limit 10/min per IP, 60/min
overall. Log: provider, user, a hash prefix of `sub`, the token name; never a token.

`POST /v1/auth/logout` — bearer `sbmcp_`: revokes **that** token (mem0-api `POST /v1/app-login/revoke` by hash),
`200 {"revoked": "<name>"}`.

### 94.4 mem0-api (service credential only)

`POST /v1/app-login/mint {user_id, name, provider, expires_days≤365, label}` — the user must be registered,
active and `human`; the token is minted by `create_mcp_token` with `user_scope "@me"` as that user
(`created_by` = the user, so it is in their «Telefoni collegati»); `409` → the next suffix. A row in
`brain_admin_audit` (`actor login:<provider>`, action `token.login_mint`, detail: name). `POST
/v1/app-login/revoke {token_hash}` deletes that one row.

### 94.5 Non-OIDC providers

`ERI_AUTH_PLUGINS=pkg.module,…` are imported at start; a module calls
`assist.auth_providers.register_type("ldap", factory)`. `factory(config) -> verifier` with
`async verify(body: dict) -> dict` (claims, or raise `ApiError(401, "auth.idp_token_invalid")`). The mapping of
§94.2 then reads those claims. `flows` tells clients what to show (`password` etc. are the plugin's own).

### 94.6 Clients

- **CLI** (`eri login`): with providers on the server, «Accedi con <name>» comes first (device grant: prints the
  URL and the code, polls the token endpoint with the server-advertised interval, honours `slow_down`), then the
  pasted QR/code/token as before. `eri login --provider <id>` / `--no-provider`. `eri logout` calls
  `POST /v1/auth/logout` and then removes the local token (also when the server is unreachable).
- **Apps**: onboarding shows one button per `pkce` provider above the QR/paste. Authorization code + PKCE S256
  in the browser, `state` and `nonce` checked, redirect `eri://oauth/callback/<app>` (`brain`, `chat`, `notes`,
  `tasks`, `finance`, `mail`); the code is redeemed at the provider's token endpoint by the app, the `id_token` goes to
  `/v1/auth/exchange`. Shared in `core:network` / `core:onboarding`.

### 94.7 Provider registration

One **public** client: grants authorization code (PKCE S256) and device code; redirect URIs
`eri://oauth/callback/brain`, `eri://oauth/callback/chat`, `eri://oauth/callback/notes`,
`eri://oauth/callback/tasks`, `eri://oauth/callback/finance`, `eri://oauth/callback/mail` (and `http://127.0.0.1/callback` for a future loopback CLI); scopes
`openid profile email`.

### 94.8 MCP OAuth front (`shared/brain_oauth.py`)

Endpoints come from `{OIDC_ISSUER}/.well-known/openid-configuration` at start; `OIDC_AUTHORIZATION_ENDPOINT`,
`OIDC_TOKEN_ENDPOINT`, `OIDC_JWKS_URI` override; Pocket ID's paths remain only the fallback when discovery fails.

