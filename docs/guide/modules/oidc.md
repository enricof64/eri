# Sign-in with OIDC (dashboard, apps and CLI)

ERI does not implement login. A proxy in front of the dashboard (oauth2-proxy) signs you in with
your identity provider, and ERI looks up the e-mail address it receives in its user registry.
This page is only a summary: the full guides are [`docs/deploy/oidc.md`](../../deploy/oidc.md)
and [`docs/deploy/reverse-proxy.md`](../../deploy/reverse-proxy.md).

## Dashboard sign-in

- Chain: provider → oauth2-proxy → nginx → eri-brain-api. The **e-mail address** is the join key.
  The same address must exist on an active ERI user, or the request is refused (403).
- The dashboard port that trusts the identity header must not be published. The edge must strip inbound `X-Forwarded-*`.
- Worked example, Pocket ID (`docs/deploy/oidc.md` §4.1): in **Settings → OIDC Clients → Add client**, set the
  callback URL to `https://<your-dashboard>/oauth2/callback`, enable PKCE, then copy the client ID and secret into
  `OIDC_CLIENT_ID` and `OIDC_CLIENT_SECRET`. The user needs an e-mail address that matches the ERI user.

## Sign-in from the apps and the CLI

The phone apps and `eri login` can sign in at the provider themselves (ADR 0007, `docs/deploy/oidc.md` §8).

1. At the provider, create a **public** client (no secret): authorization code with PKCE S256 and the device
   code grant. Redirect URIs: `eri://oauth/callback/brain`, `.../chat`, `.../notes`, `.../tasks`, `.../finance`, `.../mail`. Scopes:
   `openid profile email`.
2. On the server, set `ERI_APP_OIDC_CLIENT_ID`. The issuer is `OIDC_ISSUER_URL` in `.env` (the compose file passes
   it on as `ERI_APP_OIDC_ISSUER`). The name shown on the button is `ERI_APP_OIDC_NAME` (default «Pocket ID»).
3. People are mapped by the `sub` claim with `OIDC_SUB_MAP`, the same map the MCP servers use. An unknown `sub` gets nothing.
4. Other providers, or several: set `ERI_AUTH_PROVIDERS` to a JSON list, or `ERI_AUTH_PROVIDERS_FILE` to a file with the same JSON.
   E-mail mapping is opt-in (`"map": {"claim": "email", "registry": true}`) and accepts only verified e-mails.
5. Check: `GET /v1/auth/providers` lists the configured providers without any mapping.

## Limits

- Only Pocket ID has actually been run against this project (`docs/deploy/oidc.md`). The guide's Authentik
  and Keycloak sections are not a tested setup.
- The MCP OAuth front reads the provider's discovery document and accepts `OIDC_AUTHORIZATION_ENDPOINT`,
  `OIDC_TOKEN_ENDPOINT`, `OIDC_JWKS_URI` as overrides. `OIDC_FORWARD_RESOURCE=1` makes the `oidc` front forward the RFC 8707 `resource` parameter upstream (default off: Pocket ID v2 rejects it). Section 4.1 of the guide describes an older behaviour with fixed Pocket ID paths.
- Non-OIDC sign-in is possible through a Python module named in `ERI_AUTH_PLUGINS`. That is for developers.
- Removing a person at the provider does not revoke device tokens already issued. Revoke them in the dashboard.
