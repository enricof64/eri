[Index](README.md)

# ERI Messages on its own address

`messages.html` is the Messages tab of the dashboard as a full-window page, for a host name of its own (`messages.example.org` below). It shows the same
conversations through your Matrix homeserver ([web-messages.md](web-messages.md), which must already work in the dashboard tab). How it is built: [../dev/messages-web-app.md](../dev/messages-web-app.md).

It is served by the dashboard image, so there is nothing new to run except a **sign-in proxy for the new host**, exactly like Chat, Mail and Finance have.
Restrict the host to your private network (LAN + tailnet) at the edge: it is your messages.

## Steps (in this order)

1. **Identity provider.** Add one redirect URI to the OIDC client the other sign-in proxies use, or create a client for it:
   `https://messages.example.org/oauth2/callback` (exact match, no wildcard). Nothing else changes in the provider.
2. **Sign-in proxy.** Copy the `brain-auth` service of `docker-compose.yml` (or the proxy of any other host you already added, such as the chat host in [../deploy/desktop-login.md](../deploy/desktop-login.md)) and change four things: the service/container name (`messages-auth`), the redirect URL (`https://messages.example.org/oauth2/callback`),
   the cookie name (`_oauth2_messages`, so the cookies of the hosts never collide), and the published port (the next free one on your host). Keep the upstream `http://eri-brain-dashboard:8770`, `--pass-user-headers=true`,
   `--skip-auth-strip-headers=true`, `--code-challenge-method=S256`, `--cookie-secure=true` and give it a fixed address on the dashboard's login network.
   Then add that address to `DASHBOARD_LOGIN_PEERS` (the regex of peers allowed on the internal port 8770, [../deploy/reverse-proxy.md](../deploy/reverse-proxy.md)) and recreate the dashboard service. Without it the dashboard answers 403 to the new proxy.
3. **DNS and Caddy.** An `A` record for `messages.example.org` on your private resolver (the same target as `finance.example.org`), then one site block:

   ```caddyfile
   messages.example.org {
       log
       @outside not remote_ip 100.64.0.0/10 192.0.2.0/24 127.0.0.0/8
       respond @outside 403
       @root path /
       rewrite @root /messages.html
       handle {
           reverse_proxy 192.0.2.10:4185 {   # the port of the new sign-in proxy
               header_up -X-Forwarded-Uri
               header_up -X-Forwarded-Email
               header_up -X-Forwarded-User
               header_up -X-Forwarded-Groups
               header_up -X-Forwarded-Preferred-Username
               header_up -X-Auth-Request-User
               header_up -X-Auth-Request-Email
               header_up -X-Auth-Request-Groups
               header_up -X-Auth-Request-Preferred-Username
           }
       }
   }
   ```

   Adapt the allowed ranges to your network; the `header_up -…` lines strip identity headers a client might send (a second defence behind the proxy).
4. **Homeserver CORS.** The browser now calls the homeserver from a **second origin**. Add `https://messages.example.org` next to the dashboard origin in the
   `Access-Control-Allow-Origin` handling of your homeserver's reverse proxy ([web-messages.md](web-messages.md) §2); `Vary: Origin`, never `*`.
5. **Dashboard setting.** Set `MESSAGES_WEB_URL=https://messages.example.org` on the dashboard service and recreate it; the tab then shows «Open Messages in its own window».
   The CSP is unchanged (the homeserver origin is already in `connect-src`).
6. **Desktop sign-in (only when the desktop wrapper exists).** Add `_oauth2_messages` to `DESKTOP_COOKIE_PREFIXES` ([../deploy/desktop-login.md](../deploy/desktop-login.md)) and the same
   `desktop_claim` import to the site block.

## Checks

- Outside the private network the host does not answer (403 or no DNS). Inside: `/` shows the sign-in, then the page; `/messages` redirects to `/messages.html`; `/room/%21abc%3Aexample.org` answers `302 Location: /messages.html#/room/!abc:example.org` (checked with nginx: the path is matched decoded; the page accepts both forms).
- Response headers are the dashboard's (`Content-Security-Policy` with `script-src 'self'`, `X-Frame-Options`, `Referrer-Policy: no-referrer`).
- The page asks for the Matrix sign-in on this origin (the token is in `sessionStorage`, which is per origin **and per browser tab**: another tab or the dashboard's tab does not share it).
- The dashboard still has its Messages tab, now with the link.

## Single sign-on: no second password (homeserver side)

Once you have signed in with the identity provider, the page can sign you in to the homeserver with the same account. The page asks the homeserver
(`GET /_matrix/client/v3/login`) what it offers; when it lists `m.login.sso`, the sign-in view shows the primary button «Accedi con il tuo account»
(one button per provider when the homeserver lists several) and keeps the username and password form below it. The button sends the browser to
`/_matrix/client/v3/login/sso/redirect[/<idp_id>]?redirectUrl=<this page>`; the homeserver returns to the page with a one-time `loginToken`, which the page
removes from the address bar and the history at once and exchanges (`m.login.token`) for a session. The session rules are those of the password path:
the token stays in `sessionStorage` only, the device is named like the other sign-ins, and signing out removes the device. Nothing changes on the page
side except the homeserver configuration below; without `m.login.sso` the page behaves as before.

Synapse, in `homeserver.yaml` (invented values; use the client created for the homeserver in your identity provider):

```yaml
oidc_providers:
  - idp_id: eri_sso                 # shows in the redirect path; letters, digits, - . _ only
    idp_name: "Example ID"          # the label offered by clients that list providers
    issuer: "https://id.example.org/"
    client_id: "<client-id>"
    client_secret: "<client-secret>"   # keep it in your secret store, not in a repository
    client_auth_method: client_secret_post
    scopes: ["openid", "profile"]
    pkce_method: always
    allow_existing_users: true      # the person's Matrix account already exists: link it instead of creating a second one
    user_mapping_provider:
      config:
        localpart_template: "{{ user.preferred_username }}"
        display_name_template: "{{ user.name }}"

sso:
  client_whitelist:
    - "https://messages.example.org/"   # the origin of this page (and the dashboard's, if the tab is used there)
```

Notes for the operator:

- **Callback.** Register `https://<matrix-host>/_synapse/client/oidc/callback` as a redirect URI of that client in the identity provider (exact match).
  The reverse proxy of the homeserver must forward `/_synapse/client/` and `/_matrix/client/v3/login/sso/` to Synapse (the usual `/_matrix` rule does not cover the first).
- **`sso.client_whitelist`.** Synapse only redirects back to origins on this list; without the page's origin the return is refused. Use the exact origin, with a trailing slash.
- **Same person.** `allow_existing_users: true` with `localpart_template` from `preferred_username` maps the identity to the Matrix account of the same name. Check that the
  names agree before enabling it; a mismatch creates or links the wrong account. Do not enable it where usernames can be changed freely by the people themselves.
- **Cross-origin.** The login calls are made with `fetch` to the homeserver, so the CORS rule of step 4 already applies. The SSO redirect itself is a top-level navigation,
  not a `fetch`, so it needs no CORS and no new `connect-src` entry: the homeserver origin is already allowed there, and the page's CSP is unchanged.
- **Password stays.** Leave `password_config.enabled` as it is: the form stays as the secondary option (and for accounts that have no identity-provider link).

Check: reload the page in a new tab; the button appears; it goes to the provider (already signed in, so no prompt), returns to the page, the address bar shows no `loginToken`,
and the conversations load. Signing out and back in repeats it.
