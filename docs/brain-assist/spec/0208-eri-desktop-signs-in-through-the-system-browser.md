## 208. ERI Desktop signs in through the system browser (2026-11-15, branch `feat/desktop-login`)

**Problem.** The server is behind oauth2-proxy and the identity provider logs in with passkeys. Inside the desktop app's web view (WKWebView, WebView2)
the passkey fails: Apple only allows WebAuthn in an embedded view with an entitlement that needs a paid developer account. The login is done in the
**system browser**, where passkeys work, and the app receives the session.

- **Flow.** «Sign in…» (macOS menu Account ⌘L, tray item on every OS; automatic the first time a server is saved and at start when the server asks for a
  login and the web view has no session cookie) starts a one-shot listener on `127.0.0.1:<random port>`, makes a `state` and a `verifier` (32 random bytes,
  base64url) and opens `<server>/desktop-login.html?port&state&challenge` (`challenge = base64url(sha256(verifier))`, RFC 7636 S256) in the system browser.
  After the normal login the page waits for a **click**, calls `POST /assist/v1/desktop/handoff {challenge}` and sends the browser to
  `http://127.0.0.1:<port>/cb?ticket&state`. The app checks `state`, calls `POST /assist/v1/desktop/claim {ticket, verifier}`, installs the returned cookies
  in the web view (`set_cookie`: host-only, `Path=/`, `HttpOnly`, `SameSite=Lax`, `Secure` on https, lifetime from the server), deletes any older session
  cookie first, and reloads its windows. A second «Sign in…» cancels the first; 5 minutes at most.
- **`POST /v1/desktop/handoff`** (`brain-assist/assist/desktop_login.py`). Authenticated as a WEB login: the proxy identity must be `oidc` (a bearer token, the
  LAN identity and a missing source are refused) AND the request's `Cookie` header must contain a session cookie. It keeps ONLY cookies whose name is an allowed
  prefix or `<prefix>_<n>` (`DESKTOP_COOKIE_PREFIXES`, default `_oauth2_proxy,_oauth2_chat`; the `_csrf` cookie is not one), parsed by hand with RFC 6265
  cookie-octet validation, and stores `{cookies, person, challenge, expires}` in memory under a random 256-bit ticket (TTL 90 s, one use, at most 5 outstanding
  per person and 200 in all). The challenge must be 43 base64url characters.
- **`POST /v1/desktop/claim`** is **unauthenticated by design** (the app has no session yet): possession of the ticket plus the verifier is the credential.
  The ticket is popped before anything else is checked (burnt by the first attempt, right or wrong); `sha256(verifier)` is compared with the stored challenge in
  constant time; unknown, expired, used, wrong-verifier and malformed bodies get the same `400 desktop.claim_refused`; 10 a minute per source address and 60
  overall (`429`); `Cache-Control: no-store`. Answer: `{cookies:[{name,value,max_age}]}`, `max_age` = `DESKTOP_COOKIE_MAX_AGE_HOURS` (default 720: the browser
  sends no expiry, so it is oauth2-proxy's `--cookie-expire`). No ticket, verifier or cookie value is ever logged. Tickets live in memory in the single
  uvicorn worker: they do not survive a restart (the person signs in again).
- **Routing.** nginx's `/assist/v1/` allowlist gets `desktop/handoff` only. `claim` must reach brain-assist around oauth2-proxy: an exact-path, POST-only
  Caddy `handle` before the proxy, with the identity and credential headers stripped (the owner applies it, only in the LAN/Tailscale TLS blocks and never in the Cloudflare-tunnel `:80` block; the snippet rewrites to the fixed `/v1/desktop/claim`; `docs/deploy/desktop-login.md`, which also has the threat model).
- **Page.** `mem0-dashboard/desktop-login.html` + `js/desktop-login.js` + `js/desktop-login-model.js` (no inline script, CSP unchanged, i18n it/en, `Referrer-Policy:
  no-referrer`). It validates `port` (integer 1024–65535), `state` (`[A-Za-z0-9_-]{16,128}`) and `challenge` (43 base64url), refuses repeated parameters, never
  reflects other input, and mints nothing until the person presses the button (otherwise any page could send a signed-in person there with an attacker's
  challenge and port).
- **App** (`apps/eri-desktop/src-tauri/src/auth.rs`, a new module; `lib.rs` only wires it). The loopback listener answers anything but the exact callback with
  400/404 and keeps waiting (16 strays at most), accepts only `GET /cb` with the exact `state` and `Host: 127.0.0.1:<port>`, no repeated parameter, a head of at
  most 8 KiB, and closes after the one valid callback. The claim goes through `ureq` (rustls + the operating system's trust store, redirects NOT followed, 20 s
  timeout; pinned `=3.4.3`, Cargo.lock committed). Sign out deletes the `_oauth2*` cookies of the shared store (0.1.4: **a lost session is noticed**: at start and after a server change the app asks the login page WITH the web view's session cookies, no redirect followed, and a redirect/401/403 starts the sign-in (200 = logged in or no login wall, network error = nothing), instead of trusting the cookie's presence; while running, a server window's navigation to another https origin after a session existed (the proxy sending the lost session to the identity provider) starts it once, never while one runs and at most every 10 minutes, and the navigation is still allowed; pure decisions unit-tested); menu «Reload ⌘R». Sign in needs an `https` server.
- **Tests.** pytest `tests/test_desktop_login.py` (happy path, RFC 7636 vector, wrong verifier burns the ticket, expiry, reuse, identical refusals, missing identity,
  bearer/LAN refused, cookie filter and parsing, per-person cap, rate limit, no secret in the logs); node `tests/desktop-login.test.mjs` and the allowlist test;
  Rust unit tests of the pure parts plus real loopback sockets and a fake claim server (`cargo test --locked`, macOS arm64); the page, its assets, the `handoff` forwarding (with the `Cookie` header and the `oidc` source), the 404 of `claim` and the
  CSP (`frame-ancestors 'none'`) checked against the real image in a throwaway container. **Not tested**: a real passkey
  login in a system browser, the running app (menu, tray, `set_cookie` on WKWebView/WebView2, the reload), Windows, and the Caddy snippet against the real edge.
  `set_cookie` needs an explicit domain on every platform (wry): the app sets the exact host, no leading dot; if a platform stores it as a domain cookie the
  proxy's refresh could leave a duplicate.

