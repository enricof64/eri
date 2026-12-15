# ADR 0007: Sign-in for the apps and the CLI is a pluggable identity provider, exchanged for a device token

- Status: **accepted** (2026-10-20)
- Contract: SPEC §94

## Context

The phone apps (ERI Brain, ERI Chat, Notes, Tasks) and the `eri` CLI get their
`sbmcp_` device token from «Collega l'app» on the dashboard (a QR with a
one-time code, or a pasted token). That needs a second screen already signed
in. The owner wants «Accedi con Pocket ID» on the device itself, and ERI will
be open source: a person who deploys it with Keycloak, Authentik, Google or
something that is not OIDC at all must get the same button by configuration,
not by patching code.

Today the identity provider is wired in three places, each its own way:

1. the dashboard, behind oauth2-proxy (generic OIDC already: issuer URL in env;
   identity = the verified e-mail, looked up in `brain_users.emails`);
2. the MCP servers (`shared/brain_oauth.py`), whose OAuth front built the
   provider's URLs from Pocket ID's own paths (`{issuer}/authorize`,
   `{issuer}/api/oidc/token`, `{issuer}/.well-known/jwks.json`), and map an
   identity with `OIDC_SUB_MAP` / `OIDC_SCOPE_MAP` (`shared/brain_auth.py`);
3. brain-assist and eri-brain-api, which never see a provider token: they trust the
   e-mail nginx forwards with a shared secret.

## Decision

1. **The device keeps an `sbmcp_` device token; the provider token is only
   exchanged once.** After the person signs in with the provider, the client
   sends the provider's `id_token` to brain-assist `POST /v1/auth/exchange`.
   brain-assist verifies it, maps it to an ERI user and asks eri-brain-api to mint a
   device token with the rules of «Collega l'app» (scope `@me`, 365 days, named
   `app-<user>-<device>`, `app-<user>-eri-cli-<host>` for the CLI). Everything
   after login is unchanged: the same token, the same «Telefoni collegati»
   list, the same revocation. No provider token is stored on the server or the
   device.
2. **Providers are a list in configuration** (`ERI_AUTH_PROVIDERS`, JSON, or
   `ERI_AUTH_PROVIDERS_FILE`): id, display name, icon, type, issuer,
   client id, flows (`device`, `pkce`), claim mapping and optional group gate.
   Pocket ID is the default: with no list, `ERI_APP_OIDC_CLIENT_ID` plus the
   issuer the deployment already has (`OIDC_ISSUER_URL`) make one provider
   «Pocket ID» that maps `sub` through the existing `OIDC_SUB_MAP`, so one
   list of people serves the MCP servers and the apps. A new OIDC provider is
   one more JSON object; endpoints come from its discovery document.
3. **Clients ask the server which providers exist** (`GET /v1/auth/providers`,
   public): a self-hosted server shows its own button, with its own name and
   icon, and the apps and the CLI carry no provider in their code.
4. **Mapping fails closed.** An identity resolves to exactly one registered,
   active, human ERI user or to nothing: `sub` through an explicit map
   (default), or a *verified* e-mail through the user registry when the
   deployer opts in. No default user, no fallback to the administrator, no
   «first match». Unknown → 403 and nothing minted.
5. **Non-OIDC sign-in is an extension point, not a fork.** A provider's `type`
   selects a verifier; `oidc` is built in, and `ERI_AUTH_PLUGINS` names Python
   modules that register more types (`register_type(name, factory)`), each
   returning the claims the same mapping then reads.
6. **The MCP OAuth front stops assuming Pocket ID's paths**: it reads the
   provider's discovery document (with `OIDC_AUTHORIZATION_ENDPOINT`,
   `OIDC_TOKEN_ENDPOINT`, `OIDC_JWKS_URI` as overrides), and falls back to the
   old paths only if discovery is unreachable at start.
7. **Flows per client.** The CLI uses the device authorization grant (RFC
   8628): a code and a URL, works over ssh and on Termux. The apps use the
   authorization code grant with PKCE S256 in the browser, redirect
   `eri://oauth/callback/<app>` (one per app, so two ERI apps on one phone never
   steal each other's redirect). Both are public clients: no secret ships.

## Consequences

- The QR / code / pasted-token paths and the dashboard login are unchanged.
- The exchange is a public route: strict input checks, a per-IP and global rate
  limit, a single-use cache of `id_token` hashes (replay), a maximum token age,
  no token in any log, an audit row in eri-brain-api for every mint.
- A deployer registers one public client at their provider with the device
  grant and/or the redirect URIs above, and lists it; nothing else.
- The device token outlives the provider session on purpose (it is the same
  365-day token the QR gives). Removing a person from the provider does not
  revoke tokens already minted: the dashboard does, as today.
