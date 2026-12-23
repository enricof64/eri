# ERI Finance app: signing in to your server

The ERI Finance phone app signs in the same way as ERI Chat, Note and Task: **«Accedi con <provider>»** (SPEC §94), or, as before, a
pairing QR / a pasted token. The app has its own app id, `finance`, and therefore its own redirect address,
`eri://oauth/callback/finance`. Nothing else is new: same public client, same exchange route, same device token.

What the person gets is an ordinary device token of their own (the same kind a pairing QR gives). The finance screens then read
`GET /v1/finance/view/*` with it, and the server decides what that person sees (their own accounts, the household totals only if
they chose to share, never another adult's rows).

## One-time steps (the operator)

1. **Deploy this version of brain-assist first.** An older server answers 400 `auth.bad_request` to `device.app = "finance"`, and the
   app shows a sign-in error. Nothing else changes on the server: no new variable, no new container.
2. **At your identity provider, add one redirect address to the existing public client** (the one `ERI_APP_OIDC_CLIENT_ID` or your
   `ERI_AUTH_PROVIDERS` entry points to, the same one the other apps use). Exactly this text, no trailing slash, no query:

   ```
   eri://oauth/callback/finance
   ```

   Do not create a new client and do not change its grants (authorization code with PKCE S256, no secret) or scopes
   (`openid profile email`). The other four redirects stay as they are.
3. **Finance must be on for the screens to show data.** `FINANCE_VIEW_ENABLED` and `FINANCE_VIEW_BASE` set, the finance service
   registered (see [finance-native.md](finance-native.md)). Without them the sign-in works but the app says the finance screens are
   switched off on this server.
4. **Each person must already be known to the server** (mapped from the provider's `sub`, or by verified e-mail if you enabled that).
   An unknown identity gets 403 `auth.identity_unknown` and nothing is minted.

## Check

- `curl https://<assist>/v1/auth/providers`: your provider is listed with `"pkce"` among its flows.
- On a phone: open ERI Finance, enter the server address, tap the sign-in button, authenticate. The app lands on Home.
- The device list of the web dashboard shows a new device `app-<person>-<phone name>`.
- In the app, **Sign out**. The app asks the server to revoke its device token (`POST /v1/auth/logout`) before it forgets it, so the
  device disappears from that list. It always signs out locally and deletes the cached figures, even when the server cannot be
  reached: in that case the device stays in the web list until you revoke it there (the app does not say so yet). Any stored device
  token is revoked the same way, whether it came from the provider or from a pairing QR.

## When it fails

| What the person sees | Cause | Fix |
|---|---|---|
| The provider's page says the redirect address is not allowed | step 2 not done (or typed with a trailing slash) | add `eri://oauth/callback/finance` exactly |
| A sign-in error right after the provider's page (HTTP 400, `auth.bad_request`) | step 1 not done | deploy the new brain-assist |
| «This account is not linked to an ERI user» | identity not mapped | map the `sub` (or the verified e-mail) to the person |
| Signed in, «Finance is switched off» | step 3 | enable the finance view and register the service |
| No sign-in button, only the pairing form | the provider is not offered to apps | check `/v1/auth/providers` (flow `pkce`, an https issuer) |

## Rollback

Remove the redirect address at the provider. The app falls back to the pairing QR / pasted token, which never needed any of this.
Tokens already issued keep working until they are revoked (sign-out in the app, or the device list on the web).
