## 434. Web Push for the web chat (2026-11-22, branch `feat/web-push`)

Push was UnifiedPush/ntfy only (§4.A): Android. The web chat — in Safari, Chrome or Edge on a Mac, as an installed PWA on iPhone/iPad (iOS 16.4+), or in the Mac desktop app (which loads the web pages) — only had timer alerts, so a person on iPhone or Mac got nothing when a long task ended. Web Push (W3C Push API + VAPID, RFC 8030/8291/8292) closes that, **in addition to** UnifiedPush: nothing of the existing push, ntfy or WhatsApp behaviour changes.

### 434.1 Feature flag and secrets
`WEBPUSH_ENABLED` (default off). Also needed, all outside the repository:

| Variable | Meaning |
|---|---|
| `WEBPUSH_VAPID_PRIVATE_KEY` or `WEBPUSH_VAPID_PRIVATE_KEY_FILE` | P-256 private key, base64url of the 32-byte scalar (or PEM). Prefer the `_FILE` form with a read-only mount. |
| `WEBPUSH_VAPID_PUBLIC_KEY` | optional; if set it must match the private key (else `vapid_keys_mismatch`), otherwise it is derived. |
| `WEBPUSH_SUBJECT` | `mailto:` or `https://` contact for the push services (required by Apple). |
| `WEBPUSH_ALLOWED_HOSTS` | extra push-service hosts (exact, or `.suffix`); tests and self-hosted autopush. |
| `WEBPUSH_STORE` (`/data/webpush.json`), `WEBPUSH_TTL_S` (86400), `WEBPUSH_MAX_PER_USER` (10), `WEBPUSH_MAX_AGE_DAYS` (90) | |

`python3 brain-assist/scripts/webpush_vapid.py --out <dir>` writes the pair (0600) and prints the lines to set; without `--out` it refuses to print the private key. A missing/invalid key or subject turns the feature off with a named reason (`GET /config` → `{enabled:false, reason}`: `disabled`, `vapid_private_key_missing`, `vapid_private_key_invalid`, `vapid_keys_mismatch`, `subject_missing`, `cryptography_missing`); the reason never contains key material. Changing the pair invalidates every browser subscription (people turn notifications on again). No new dependency: the existing `cryptography` signs the VAPID JWT (ES256) and `push.encrypt_webpush` does the aes128gcm encryption.

### 434.2 API (`/v1/app/webpush`, same auth as the other app routes; the web chat uses the session through nginx)
- `GET /config` → `{enabled, public_key}` or `{enabled:false, reason}`.
- `PUT /subscriptions` `{endpoint, keys:{p256dh,auth}, expiration_time?, device_id, label?, previous_endpoint?, labels?}` → stores/updates the caller's subscription. 503 `webpush.disabled` when off; 422 `webpush.endpoint_not_allowed` / `webpush.keys` / `webpush.expired` / `webpush.device_id`.
- `GET /subscriptions` → the caller's own, without endpoint or keys (`id`, `device_id`, `label`, `service` host, times, failures).
- `DELETE /subscriptions` `{endpoint}` or `{device_id}` → removes the caller's own (works even when the flag is off).
- `POST /test` `{device_id?}` → sends a test to the caller's own subscriptions; 404 `webpush.no_subscription`.

Rules: one record per (person, endpoint); the same `device_id` re-subscribing (the browser rotated the endpoint) replaces its old record; at most 10 per person, oldest dropped. The **endpoint must be https on a known push service** (FCM, Mozilla autopush, `*.push.apple.com`, `*.notify.windows.com`, plus `WEBPUSH_ALLOWED_HOSTS`), no port, credentials or IP literal (SSRF: the server POSTs to it). An endpoint has one owner: the browser that proves it holds the keys, signed in as someone else (a shared Mac), moves it to that person, so the first person never receives the second's alerts.

### 434.3 Fan-out and payload
`notify()` (§4.4) is the single exit: wherever it uses the `push` channel (preference `push` or `both`, or `push` as the fallback of WhatsApp) it now also calls `webpush.send_to_user(user_id, …)`, concurrently with UnifiedPush. Same triggers (long tasks `job`, approvals, «Serve a te», agent proposals, reminders, briefings, alerts, messages), same per-person category preferences. A person whose preference is WhatsApp-only gets no web push while WhatsApp delivers. One of the two channels delivering counts as delivered (and prevents the WhatsApp fallback); the Web Push detail is `channels.push.webpush`, and `GET /v1/app/notify/prefs` counts browsers in `available.push` / `webpush_devices`. `notify()` has no quiet hours or dedup today (only the proactive engine has), so web push has none either; the notification `tag` is the notification id, so a retry replaces rather than stacks.

The encrypted payload is `{"v":1,"k":<kind>,"t":<generic title>,"b":<generic body>,"u":<link>,"n":<notification id>}`: `kind` ∈ task, approval, needs_you, proposal, reminder, briefing, alert, message, test; titles come from the **translations the page sent when it subscribed** (`labels`, from `webpush.push.*` in the web i18n; English defaults on the server), so no message text, task name or person's name ever travels through the vendor's push service, and nothing server-side needs a language. `u` is `/chat.html`, `/chat.html?c=<conversation>` (from `brain://chat/<id>`) or `/chat.html?code=<session>` — details load after opening. `TTL` 24 h, `Urgency: high` for approvals, alerts and «Serve a te».

### 434.4 Cleanup
404/410 from the push service remove the subscription at once; other failures (429, 5xx, network) are counted (`failures`) and kept; 401/403 are reported as «push service rejected the VAPID credentials» and logged, not removed. A subscription whose browser-reported `expirationTime` passed, or that was neither refreshed (the page re-sends it on every visit of a device that turned notifications on) nor delivered to for 90 days, is dropped on the next list/send.

### 434.5 Web UI
- **Service worker** `mem0-dashboard/push-sw.js`, scope `/chat.html`, served with `no-cache`. `push` always shows a notification (Safari revokes subscriptions otherwise); click focuses/opens only `/chat.html…` of this origin. No `fetch` handler, no caches (the dashboard's `sw.js` stays the kill-switch it is). No `pushsubscriptionchange` handler: the page re-syncs on the next visit.
- **Control** `js/webpush.js` + pure `js/webpush-model.js`: a bell in the chat page's bar (the installed iOS PWA is the chat page, so it must live there) and a card at the top of Settings → Notifications (ERI proactive). The permission prompt appears **only from a click on «Turn on notifications on this device»**; on load the page only asks the server whether the feature is on and, for a device that already turned it on, re-sends its subscription and titles (no prompt).
- **States**, each with a precise text and at most one action: on («Turn off on this device», «Send a test»), off («Turn on…»), blocked by the browser (where to allow it in Safari/Chrome/Edge; «Check again»), server off (names `WEBPUSH_ENABLED` and the VAPID keys; no action), server unreachable (check connection or the VPN; «Check again»), iOS outside the installed app («Share → Add to Home Screen», iOS 16.4+), unsupported browser or iOS, insecure address. Errors say what failed (permission refused or dismissed, push service unreachable, service worker not started, server unreachable/refused). All text is `webpush.*` in `locales/{en,it}.json` (mirrored in `i18n/src`).
- `chat.html?c=<id>` opens that conversation (like `?code=` for Code sessions).
- `nginx.conf`: the three routes are on the `/assist/v1/` allowlist; `push-sw.js` has its own location; `Dockerfile` copies it.

### 434.6 Tests
`brain-assist/tests/test_webpush.py` (flag/keys, CRUD, per-person isolation and the shared-browser move, SSRF, caps, `notify()` fan-out with a fake push service that decrypts the payload and verifies the VAPID signature, generic payload, kinds, WhatsApp interplay, flag-off leaves `notify()` untouched, 410/404 cleanup, transient failures kept, expiry purge). `mem0-dashboard/tests/webpush.test.mjs` (states, i18n keys in both languages, link filter, worker guarantees, prompt only in `enable()`, nginx/Dockerfile).

### 434.7 Not verified
No real browser or device subscribed here. To check after deploy: set the variables (`WEBPUSH_ENABLED=1`, `WEBPUSH_VAPID_PRIVATE_KEY_FILE` mounted into `brain-assist`, `WEBPUSH_VAPID_PUBLIC_KEY`, `WEBPUSH_SUBJECT`), redeploy `brain-assist` and the dashboard image; on a Mac in Safari and Chrome press the bell, turn on, «Send a test»; on the iPhone add ERI Chat to the Home Screen, open it from there, turn on, test, then let a long task finish with the app closed; confirm that a second person signing in on the same Mac does not receive the first's alerts and that «Turn off» stops them. The Mac desktop app (a webview shell) may not offer the Push API at all; if so the panel says «unsupported».
