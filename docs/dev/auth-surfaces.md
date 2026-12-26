# Authentication surfaces: every way in, and what each one needs if the host goes public

Audit note, 2026-12-24. Read-only: it changes no code. It answers one question: **if an ERI host were reachable from the open
internet, which doors would a password (or a single static secret) be enough to open, and what should each one require?**
Invented names only; no host, no secret.

## The finding that shapes everything else

**ERI implements no login of its own.** `docs/deploy/oidc.md` says so in its first line, and the code agrees: no route of
brain-assist, eri-brain-api, the dashboard, the MCP servers or the Rust services takes a person's user name and password and
turns it into a session. A person is authenticated by an **identity provider** (the default deployment uses a passkey-first OIDC
provider; any OIDC provider works) and ERI reads the result:

- the web UI: `provider -> oauth2-proxy -> X-Forwarded-Email -> nginx -> registry lookup by verified e-mail`;
- the apps and the CLI: the provider's `id_token` is exchanged once for an `sbmcp_` device token (`POST /v1/auth/exchange`, ADR 0007);
- the desktop app: the system browser does the provider login, then hands the session over (`docs/deploy/desktop-login.md`).

So "a simple user+password login" does **not** exist in ERI code. Whether the person's *provider* offers a password is the
provider's setting, outside this repository. The password-shaped doors that do exist are listed below; none of them is a
per-person login that a second factor in ERI could sit in front of. A second factor for people therefore belongs, first, at the
provider (require a passkey or a second factor there) and, in ERI, at the few places where ERI itself decides to trust a
credential or to widen one (see `docs/dev/auth-second-factor.md`).

## The table

"Password-only" means: knowing one string is enough, with no second factor and no device binding.

| # | Entry point | Where | Credential | Authenticates through | Password-only? | Exposed if the host goes public? |
|---|---|---|---|---|---|---|
| 1 | Web UI (dashboard, chat, files, mail, wiki pages) | `docs/deploy/oidc.md`, `docker-compose.yml` profile `auth` | provider session cookie | IdP via oauth2-proxy; ERI joins on verified e-mail | no, IdP decides; no `amr`/`acr` is read today (only `X-Forwarded-Email` is passed) | yes, this is the door; strength = the provider's policy |
| 2 | App and CLI sign-in | `brain-assist/assist/auth_exchange.py`, `auth_providers.py` | provider `id_token` (code+PKCE, or device grant) | IdP; ERI verifies the JWT (signature, nonce, age, single use) and maps `sub` or verified e-mail | no; the claims, including `amr`/`acr`/`auth_time`, ARE visible here and unused | yes (public route, rate limited per IP) |
| 3 | Desktop sign-in hand-off | `brain-assist/assist/desktop_login.py`, `docs/deploy/desktop-login.md` | one-use ticket + PKCE verifier | IdP in the system browser first | no | `claim` is deliberately outside the proxy login; docs keep it off the internet path |
| 4 | MCP OAuth front (Brain / Coding MCP) | `shared/brain_oauth.py` | provider JWT | IdP, discovery document; `OIDC_REQUIRE_VERIFIED_EMAIL=strict` | no | yes, by design (remote MCP clients) |
| 5 | Device token `sbmcp_` (apps, MCP clients, REST) | `packages/brain_core/auth/tokens.py`, `docs/dev/mcp-token-model.md`, `token-verdict.md` | bearer string, hash at rest | possession only | **yes, a bearer secret**: whoever holds it is the person, within its scope; 365 days for app tokens, 90 days default for others, idle timeout 90 days | yes; minting a wide (`all`) token needs a fresh OIDC `auth_time` (`ERI_TOKEN_REAUTH`, default `log` = warn only) |
| 6 | Service tokens (`internal-services`, `-ro`) | `docs/dev/service-token-narrowing.md` | bearer, never expires | possession only | **yes**, and no human behind it | must never be reachable from outside (internal networks only) |
| 7 | Admin secret `X-Admin-Token` | `packages/brain_core/auth/actor.py` (`_from_admin_token`), `BRAIN_ADMIN_TOKEN` | one static string | constant-time compare; acts as the primary user with scope `all` and admin | **yes, the strongest password-only door**: full admin, no second factor, no expiry, counts as "fresh" for step-up | **the single biggest exposure** (since the hardening PR it is refused from a public source unless `BRAIN_ADMIN_TOKEN_ALLOW_PUBLIC=1`, is never "fresh" while `ERI_REQUIRE_2FA` is on, and each use is logged). Off when the variable is empty. Must be unreachable from the public edge (strip the header, or refuse it off the private network) |
| 8 | LAN identity | `brain-assist/assist/auth.py` (`ASSIST_LAN_IDENTITY`, `ASSIST_LAN_EMAIL`) | none: the network | anyone on the allowed network chats as the registered e-mail | **no authentication at all** | yes, catastrophic if a public port is open; `install.sh` sets it only while every published port is loopback and the `auth` profile is off |
| 9 | Chat proxy secret | `ASSIST_PROXY_SECRET`, `ASSIST_PROXY_IDENTITIES` | shared string between dashboard and brain-assist | trusts the forwarded e-mail | **yes** (shared secret, no person) | internal only; leak = impersonate anyone the proxy could |
| 10 | Identity header on internal listeners | `BRAIN_TRUST_IDENTITY_HEADER`, nginx `:8770`, `docs/deploy/reverse-proxy.md` | `X-Forwarded-Email` | trusted only on the unpublished port | n/a | if the trusted port is published, anyone sets the header: the reverse-proxy rules (strip inbound `X-Forwarded-*`) are the control |
| 11 | ERI Files device token `erif_` / WebDAV Basic | `rust/bins/eri-files-server/src/auth.rs`, `docs/dev/eri-files-identity-and-invites.md` | bearer sent as the Basic "password" | BLAKE3 hash, failure lock-out | **yes, but it is a generated device token, not a chosen password** | yes if the Files listener is public; session JWTs (EdDSA, 15 min) are the stronger path |
| 12 | CalDAV / CardDAV device token `erip_` | `rust/bins/eri-pim/src/dav/auth.rs`, `docs/dev/eri-pim-dav-devices.md` | bearer as Basic password | BLAKE3 hash, rate limit + failure lock-out | **yes**, same class as 11; no expiry or idle timeout yet (see `mcp-token-model.md`) | yes if the DAV listener is public |
| 13 | Public share links | `rust/bins/eri-share`, `brain-assist/assist/share_links.py`, `docs/dev/eri-files-share-links.md` | optional link password (argon2), then a 2 h cookie | password only, by design (an outside recipient has no account) | **yes, intentionally** | this is the one public gateway; per-link back-off (0,0,1,2,4... s) and per-IP limits run before the argon2 step; a second factor is not applicable, link expiry and download caps are the controls |
| 14 | Files "host read-only" helper | `rust/bins/eri-files-hostro`, spec 992 | owner token **plus TOTP**, private-network only | token + RFC 6238 code (6 digits, step 30 s, window +-1, each counter once, fail window lock-out) | **no: already has a second factor** | private network only by construction (`check_network`) |
| 15 | Messaging bridge facts | `matrix-login-proxy` | one shared bearer, read-only route | possession | yes (service secret) | internal only; not a login despite the name |
| 16 | Bridge and sandbox services | `wa-bridge`, `attachment-gate`, `code-runner`, `browser-agent`, `code-hostd` | service bearer or socket | possession / network | yes (service secrets) | internal only, never published |
| 17 | Bundled third-party apps | Monica, Weblate, Wealthfolio, Synapse | their own user+password logins (their option) | the app | **yes, if left on defaults** | out of ERI code. If exposed they must sit behind the same provider, or have their own second factor turned on; Wealthfolio's API needs its password hash unless it listens on loopback |
| 18 | Messaging app sign-in (chat server account) | `apps/brain-android/app-messaggi` `LoginScreen` | homeserver user + password (the client of a separate chat server) | the homeserver | yes, as set on that server | the homeserver is its own deployment; enable its second factor or SSO |

## What each door should require if the host goes public

1. **The identity provider is the person's second factor.** Require a passkey or a second factor *at the provider* for every user
   (rows 1-4). This is the cheapest and strongest control and needs no ERI code. ERI cannot tell today whether it was done,
   because row 1 forwards only the e-mail. Rows 2 and 4 can read `amr`/`acr`/`auth_time` from the verified JWT.
2. **Close the admin secret (row 7) before anything else.** For a public host: leave `BRAIN_ADMIN_TOKEN` empty, or refuse the
   `X-Admin-Token` header at the edge and on every non-private source address. It is also the break-glass for step-up, so it
   must be a long random string kept offline.
3. **Never expose rows 6, 8, 9, 10, 15, 16.** They are network-trust or service secrets by design. The `install.sh` guard for row 8
   is the model: refuse to start (or warn loudly) when a public listener and a no-authentication mode coexist.
4. **Bearer tokens (rows 5, 11, 12) are what an attacker with a leaked phone or a pasted log line gets.** For a public host:
   short expiry and idle timeout, first-use notification (done for `sbmcp_`), step-up with a recent *strong* authentication to
   mint a wide token (`ERI_TOKEN_REAUTH=enforce`), and the same expiry and idle columns for `erip_` and `erif_` (open).
5. **Public share links (row 13)** stay password-or-link only; require an expiry and a download cap on a public host, and keep
   the per-link back-off.
6. **Third-party apps (rows 17, 18)**: put behind the provider or enable their own second factor; not an ERI code change.

## Gaps this audit found (inputs to the design)

- **G1.** No place records whether a person's last sign-in used a second factor. Row 1 drops `amr`/`acr`; row 2 sees them and
  discards them.
- **G2.** Step-up (`ERI_TOKEN_REAUTH`) checks only *how recent* the authentication is (`X-Forwarded-Auth-Time`), not *how strong*;
  and the admin secret is accepted as "always fresh".
- **G3.** The admin secret has no second factor, no expiry and no audit of who held it.
- **G4.** Device tokens (`erip_`, `erif_`) have no expiry or idle timeout, and nothing tells the person a new device connected
  (the `sbmcp_` family has both).
- **G5.** There is no per-user second-factor store in ERI, because there is no local login to attach one to. If a deployment
  does add a local credential (a provider plug-in of type `password`, via `ERI_AUTH_PLUGINS`), nothing would require a second
  factor of it.
- **G6.** The only TOTP in the repository is the Rust helper in row 14; it is single-owner and in-memory. It is the reference for
  step, window and replay rules, not a reusable per-user component.

Next: `docs/dev/auth-second-factor.md` (the design).
