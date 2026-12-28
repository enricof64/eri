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
