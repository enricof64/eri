## 247. Tool sources: OAuth for remote MCP servers (2026-11-16, branch `feat/mcp-oauth-client`)
Until now a remote MCP server could only be added with a static header (token / API key). Several hosted MCP endpoints accept OAuth only; this
section adds the MCP authorization flow to the client (`assist/mcp_client/oauth.py`, SPEC §19 tool servers, §54.5 space-owned servers).
Specification read on 2026-11-16: the current revision is **2026-07-28** (the `basic/authorization` pages of the draft and of 2025-11-25 were read; the
2026-07-28 `client-registration` and `versioning` pages were fetched; the full 2026-07-28 text was not read line by line: **partly unverified**).

### 247.1 The flow
1. **Auth type per server.** `auth_type`: `none | header | oauth` (`POST/PATCH /v1/mcp/servers`; `oauth: {scopes?, client_id?, client_secret?}`). `oauth` is for
   `type: mcp` only and excludes a static header (422). A server without `auth_type` behaves exactly as before; `public()` only gains `auth_type` and
   `oauth{status, connected, account, expires_at, scope, scopes, issuer_host, client_source, client_configured, connected_at, last_error}`
   (`auth.configured` keeps its meaning). A new OAuth server is `pending`: no discovery, no 401 in `last_error`, no background refresh until connected.
2. **Discovery.** `POST /v1/mcp/servers/{id}/oauth/start` (web session of the person, manager of the server): an unauthenticated `initialize` to the server
   gives the `WWW-Authenticate` challenge (`resource_metadata`, `scope`); else the RFC 9728 well-known URIs (path form first, then root). The protected-resource
   metadata must be on the **same origin** as the server; its `resource` must be this server (same origin, path prefix; a vendor publishing only the origin is
   accepted) and is the RFC 8707 value sent. Authorization-server metadata: RFC 8414 / OIDC URLs in the spec's order (path insertion, then OIDC); `issuer` must
   equal the issuer used to build the URL, `S256` must be in `code_challenge_methods_supported` (else refused), every endpoint must be HTTPS.
3. **Client.** Priority: the person's pre-registered client (manual `client_id` / `client_secret`), then Dynamic Client Registration (RFC 7591: public client,
   `application_type: web`, our redirect URI, `authorization_code` + `refresh_token`), else `409 mcp_oauth.client_required` (the UI opens «Permissions and client»).
   Client credentials are **bound to the issuer** that issued them: another issuer → a DCR client is redone, a manual one is refused (`issuer_changed`).
   Client ID Metadata Documents are **not implemented** (the document would have to be served at a public HTTPS address behind the dashboard's login).
4. **Authorization request** (opened by the person in a NEW tab of their own browser): `response_type=code`, PKCE `S256`, `state`, `resource`, `redirect_uri`,
   `scope` = the person's scopes, else the challenge's `scope`, else the metadata's `scopes_supported`, plus `offline_access` only when the provider lists it.
5. **Return.** The redirect URI is the fixed `WEB_PUBLIC_URL + "/"` (HTTPS), the same setting «Connect GitHub» uses. The dashboard's boot (`js/mcp-oauth-return.js`,
   state prefix `mo1.`) moves `code/state/iss/error` to sessionStorage, cleans the address bar and opens Studio → Tool sources, which posts them to
   `POST /v1/mcp/oauth/callback` with the person's own session. **There is no unauthenticated callback route**; nginx's existing `/assist/v1/mcp/.*` allowlist carries
   `start`, `callback` and `disconnect`. The tab that clicked «Connect» refreshes on `visibilitychange`.
6. **Tokens.** Authorization-code exchange with `code_verifier` and `resource`; Bearer only; access + refresh token stored in `mcp_oauth`, encrypted with the
   existing `MCP_SECRET_KEY` (Fernet) **bound to `server|owner|space|field`** (the binding is part of the plaintext and compared on decryption: a ciphertext copied to
   another server's row is refused). Refresh happens `60 s` before expiry, single flight per server, rotation honoured, a `401` from the MCP server allows ONE forced
   renewal and ONE retry. `invalid_grant` / 4xx (after re-reading in case another path rotated it) → `needs_reauth`, a notice to the person who connected it (once, on the
   transition), no further network call, tools answer with a fixed text; 5xx / network → status unchanged, 30 s back-off. A changed server address, a switch of
   `auth_type` or **Disconnect** revokes (RFC 7009, best effort, vetted) and forgets the tokens; **delete** revokes and removes every row.
7. **One person's account.** A personal server must be owned by the person who connects it (`409 mcp_oauth.personal_only` for a household-owned one: with OAuth a shared
   owner would make everybody act as one person's provider account; a pasted token stays allowed as before). `GET /v1/mcp` publishes `oauth_redirect_uri` (not a secret)
   so a person who must register a client by hand knows the exact return address; a refresh that finishes after a disconnect never writes its token back.
8. **Space servers (§54.5).** A space's server is connected by a space manager who is also an MCP owner; the callback re-checks membership with
   `spaces.for_person` (the landing tab need not be in the space); the token lives on the space's server row and is used by whoever may use that server, like the static header.

### 247.2 Security guarantees (each has a test in `tests/test_mcp_oauth.py`)
- **SSRF on every request** (metadata, registration, token, revocation) through `netguard`: pinned vetted address, no redirects (a 3xx is an error), 256 KB, 10 s.
  When the MCP server resolves to a **public** address every discovered URL is vetted **without** `MCP_ALLOWED_NETWORKS`/`MCP_ALLOWED_HOSTS` (a hostile provider cannot
  point `token_endpoint` at the Docker network); only an allowlisted private server may use the allowlist. Plain `http` only for loopback with `MCP_OAUTH_ALLOW_HTTP=1`.
- `state`: random, single use, 10 min, stored as SHA-256, bound to person, server, space, issuer, client, redirect URI, resource and the encrypted verifier; a new
  «Connect» replaces the old; the callback needs the `web:<person>` session, the same person, and `can_manage` evaluated now. `iss` is checked before the code
  leaves (RFC 9207: present must equal the recorded issuer; missing when the provider advertises it → refused; the provider's `error` text is never shown).
- Tokens are never logged, returned, shown (only status, account label from the token endpoint's `id_token` payload, expiry, scopes) or sent to the model. Provider
  answers are never copied into errors: only a whitelisted RFC 6749 `error` code. Tool schemas/results of an OAuth server stay untrusted (the existing wrapping).
- Tests: happy path + DCR, manual client with secret, state replay/expiry/other person/garbage/bearer token, redirect URI needs HTTPS, `iss` mismatch/missing, denied
  answers, 7 hostile metadata variants (internal, metadata address, loopback, plain http, credentials in URL) with the production allowlist set, private
  authorization server, foreign resource-metadata origin, issuer/PKCE/resource mismatch, redirects, unsaved test = discovery only, rotation, single-flight (8
  concurrent callers → 1 refresh), `needs_reauth` once with one notice and no loop, transient failure back-off, 401 → one renewal → `needs_reauth`, canary (logs,
  responses, raw sqlite bytes), moved ciphertext, disconnect/delete revoke, address change, isolation between people and spaces, existing header servers unchanged.

### 247.3 UI (Studio → Tool sources)
The custom form has an «Sign-in» choice (None / Token or API key / OAuth) with optional scopes and client; the OAuth templates show a note. The source screen shows a
badge (Connected / Not connected / Sign in again), the account label, the provider host, the access expiry, **Connect / Reconnect** (opens the provider in a new tab, with a
link when a pop-up blocker wins), **Disconnect and revoke**, and «Permissions and client». Texts it/en (`tab.chat.mcp.oauth.*`); node tests: `tests/mcp-oauth-model.test.mjs`,
`tests/assist-allowlist.test.mjs`. Android keeps working: only additive fields; it cannot start the browser leg (`403 mcp_oauth.web_only`).

### 247.4 Templates (public documentation read on 2026-11-16, no vendor server contacted)
`linear` `https://mcp.linear.app/mcp` (OAuth 2.1 with dynamic client registration, per its docs), `sentry` `https://mcp.sentry.dev/mcp` (all connections use OAuth),
`amplitude` `https://mcp.amplitude.com/mcp` (EU `https://mcp.eu.amplitude.com/mcp`; OAuth 2.0 sign-in). Optional client ID/secret fields for a provider without DCR.
**Not added:** Vercel (its MCP accepts only clients that publish a Client ID Metadata Document or were reviewed by Vercel), Contentful (docs not readable), Notion,
PostHog, Netlify (public pages did not state the authentication).

### 247.5 Not verified
Nothing was run against a real vendor: whether Linear/Sentry/Amplitude accept ERI's dynamic registration (`application_type: web`, a redirect URI on the person's own
domain) is unknown; token/`id_token` shapes of real providers; the full 2026-07-28 authorization text; real traffic through oauth2-proxy/Caddy for the return page.
Deploy needs `WEB_PUBLIC_URL` (HTTPS) and `MCP_SECRET_KEY` already set; no new service or port.
