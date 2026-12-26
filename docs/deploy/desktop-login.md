# ERI Desktop: sign in through the system browser

SPEC §208. The desktop app (`apps/eri-desktop`) cannot complete a **passkey** login inside its embedded web view
(WKWebView only allows WebAuthn with an entitlement that needs a paid Apple developer account). So «Sign in…» opens
the **system browser**, where passkeys work, and hands the resulting session to the app.

```
app                                   browser (passkey)                      server
 │ listener on 127.0.0.1:P, state S,
 │ verifier V, challenge C=sha256(V)
 │── opens {server}/desktop-login.html?port=P&state=S&challenge=C ──▶ normal web login, then a button
 │                                       │── POST /assist/v1/desktop/handoff {C}  (session cookie) ──▶ ticket T (90 s, once)
 │◀── 127.0.0.1:P/cb?ticket=T&state=S ───┘
 │── POST /assist/v1/desktop/claim {T, V}  (NO login: this is the route below) ───────────────────────▶ the session cookies
 └ installs the cookies in its web view, reloads its windows
```

`handoff` is behind the normal login (nginx allowlist, OIDC identity). **`claim` is not**: the app has no session yet,
so the reverse proxy must send exactly that route to brain-assist **without** passing oauth2-proxy. Without it the
app says «the server redirected the claim: the reverse proxy does not route /assist/v1/desktop/claim yet».

## Caddy

**Where it goes.** Only in the Caddy site blocks served on the LAN/Tailscale side (the TLS blocks), **never** in the
`:80` Cloudflare-tunnel ingress block. `handoff` + `claim` let any script running on the dashboard origin mint a
ticket with its own challenge and read the HttpOnly session cookie, so the route is kept off the internet path (the
strict CSP of the dashboard is the other line of defence). Consequence: the first sign-in from outside the home
network without Tailscale does not work; once signed in the session lasts as long as the proxy can renew it (30 days with a session store that survives token rotation, see `docs/deploy/oidc.md`).

Put this before the host's oauth2-proxy `reverse_proxy`, on **every** host the desktop app is pointed at (the
dashboard host and the chat host, whose proxies have different cookies). The `handle` blocks are mutually exclusive
and tried in order, so the fallback `handle` keeps everything else behind the login.

```caddyfile
(desktop_claim) {
	@desktop_claim {
		method POST
		path /assist/v1/desktop/claim
	}
	handle @desktop_claim {
		# A FIXED target: only this exact path, never a query string or a suffix, reaches
		# brain-assist through a route that bypasses the login proxy.
		rewrite * /v1/desktop/claim
		request_body {
			max_size 2KB
		}
		# brain-assist's INTERNAL address (its own port, not nginx, not oauth2-proxy).
		reverse_proxy 192.0.2.20:8790 {
			# Nothing the client sends may look like an identity or a credential.
			header_up -Cookie
			header_up -Authorization
			header_up -X-Brain-Proxy-Secret
			header_up -X-Brain-Identity-Source
			header_up -X-Real-Ip
			header_up -X-Forwarded-Uri
			header_up -X-Forwarded-Email
			header_up -X-Forwarded-User
			header_up -X-Forwarded-Groups
			header_up -X-Forwarded-Preferred-Username
			header_up -X-Forwarded-Access-Token
			header_up -X-Auth-Request-Email
			header_up -X-Auth-Request-User
			header_up -X-Auth-Request-Preferred-Username
			header_up -X-Auth-Request-Groups
			header_up -X-Auth-Request-Access-Token
		}
	}
}

brain.example.org {
	import desktop_claim
	handle {
		reverse_proxy 192.0.2.10:4180 {
			# your existing oauth2-proxy block, unchanged
		}
	}
}

chat.example.org {
	import desktop_claim
	handle {
		reverse_proxy 192.0.2.10:4181 {
			# the chat host's oauth2-proxy block, unchanged
		}
	}
}
```

Checked with `caddy adapt` (the routes come out as `request_body, rewrite, reverse_proxy` for the claim, then the
fallback; the rewrite is to the fixed `/v1/desktop/claim`). Replace the example addresses and wrap your existing block in the fallback `handle { … }`. Reload with
`caddy reload`. Test from outside: `curl -s -XPOST https://brain.example.org/assist/v1/desktop/claim -d '{}'` must answer
`400 {"error":{"code":"desktop.claim_refused",…}}` (JSON, not a redirect to the identity provider); a `GET` to the same
path must still redirect to the login.

Other things to set in brain-assist's environment:

| Variable | Default | Meaning |
|---|---|---|
| `DESKTOP_COOKIE_PREFIXES` | `_oauth2_proxy,_oauth2_chat` | Session cookies handed to the app: a name equal to a prefix or `<prefix>_<n>` (oauth2-proxy splits big sessions in `_0`, `_1`…). Must start with `_oauth2` for the app to recognise them. |
| `DESKTOP_COOKIE_MAX_AGE_HOURS` | `720` | Lifetime given to the cookies in the app. The browser's `Cookie` header carries no expiry, so this is oauth2-proxy's `--cookie-expire` (720 h by default): set the same value. The proxy then refreshes the cookie on use, and the app keeps the refresh: the web view's own requests natively, the app's background requests (notifications, offline copy, sign-in check) by reading the `Set-Cookie` of the answer into the web view and the credential store. |
| `FORWARDED_ALLOW_IPS` | leave it **unset** | Rate limiting is per source address (10 claims a minute each, 60 in all). Behind Caddy the address brain-assist sees is Caddy's, so the per-address limit is effectively global: 10 claims a minute in total, plenty for a couple of people. To count the real client instead, set `ASSIST_TRUSTED_PROXIES` to the proxy's address or CIDR (default empty = trust nothing): only for a peer inside that list is `X-Forwarded-For` read (right-most address that is not itself a trusted proxy), and only the login, pairing and desktop-claim limits use it (`assist/clientip.py`). Setting this variable makes brain-assist believe `X-Forwarded-For` from that address for **every** route, and `pairing.py` and `auth_exchange.py` also rate-limit on `request.client.host`, so their buckets would change too: set it only if you accept that. |

## Rate limit

Core Caddy has no rate limiter, so the limit lives in brain-assist: `POST /v1/desktop/claim` allows 10 requests a
minute per source address and 60 a minute overall (`429`). Tickets are 256-bit random values that die after the
first attempt, so the limit is a second line, not the only one. A `rate_limit` plugin in Caddy is optional.

## Threat model

1. The ticket alone is worthless: claiming needs the **verifier**, which never leaves the app (the server only sees its
   SHA-256, as in PKCE S256). A ticket stolen from the browser history or the loopback URL gives nothing.
2. A ticket lives 90 s, works once and is **burnt on the first attempt**, right or wrong; every refusal (unknown,
   expired, used, wrong verifier) is the same answer. At most 5 are outstanding per person.
3. Another program on the computer can listen on the loopback or probe the app's port. The app serves only
   `GET /cb` with the exact `state` (random, 256 bit) and `Host: 127.0.0.1:<port>`, accepts exactly one valid
   callback, then closes the port; the listener only exists for the 5 minutes of a sign-in.
4. What a local program that *starts its own* sign-in could do: it opens the real page with **its own** challenge
   and loopback port; the signed-in person must then press the button. That is why the page never mints a ticket on
   load, only on a click, with a text that names the app. A person who presses it for somebody else's request hands
   that program their session: the same as typing their password into it. (`frame-ancestors 'none'` stops
   clickjacking of the button.) For the same reason the address the app opens (with `state` and `challenge`) is briefly
   visible in the local process list: a local program that reads it could try to push its OWN session into the app
   (session fixation) by racing the callback; the one-shot listener, the `state` check and the 5-minute limit narrow it,
   they do not remove it. Same trust level as any program already running as the user.
5. Only cookies whose name is an allowed session cookie are copied, from the browser's request: the person's other
   cookies for the host never reach the ticket, and the answer contains nothing else.
6. The cookie transfer is **equivalent to the person logging in**: the app ends up holding the same session a browser
   holds, for its lifetime (720 h by default, refreshed on use). Nothing more privileged is created, nothing is stored
   on the server except the 90 s ticket in memory (a restart of brain-assist drops pending tickets; the person
   presses «Sign in…» again).
7. **Sign out** in the app deletes the cookies from its web view. With oauth2-proxy's default *cookie* session store
   that does not revoke the session on the server (it is the cookie): to revoke it everywhere, sign out of the web
   login, or use a server-side session store (Redis) and delete it there.
8. The claim answer is `Cache-Control: no-store`; no ticket, verifier or cookie value is ever written to a log.

## Device channel (computer use): OFF by default

Phase 2 of the desktop computer-use design adds a second route that bypasses the login proxy, for the same reason as `claim`:
the app's native WebSocket has no web session. It authenticates with its own **device token** (`Authorization: Bearer sbdesk_…`,
minted at sign-in, stored hashed, revocable) and nothing else; brain-assist's `/v1/desktop/ws` refuses cookies, the LAN identity
and every other token kind. It does nothing unless **both** `DESKTOP_COMPUTER_ENABLED=1` is set on brain-assist **and** the person
set `"computer_use": true` in the app's `config.json`.

```caddyfile
(desktop_ws) {
	@desktop_ws {
		path /assist/v1/desktop/ws
	}
	handle @desktop_ws {
		rewrite * /v1/desktop/ws
		reverse_proxy 192.0.2.20:8790 {
			header_up -Cookie
			header_up -X-Brain-Proxy-Secret
			header_up -X-Brain-Identity-Source
			header_up -X-Forwarded-Email
			header_up -X-Forwarded-User
			header_up -X-Auth-Request-Email
			header_up -X-Auth-Request-User
		}
	}
}
```

Same placement rule as `desktop_claim` (LAN/Tailscale site blocks only, never the Cloudflare-tunnel ingress; `import desktop_ws` next to
`import desktop_claim`). `Authorization` is deliberately NOT stripped here. The list and revoke calls
(`GET /v1/desktop/devices`, `DELETE /v1/desktop/devices/{id}`) need the dashboard login (`identity_source == oidc`); the dashboard
page for them does not exist yet, so revoking today is `DELETE` from a logged-in browser session or removing the row.
