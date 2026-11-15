# iOS push notifications and background sync

- Status: **proposed** (research and design only; no code, config or service was changed); 2026-11-15
- Scope: how the iOS apps (Chat, Brain, Note, Task, Messaggi; SPEC §201–§207, §209–§213) receive
  notifications and stay in sync, on the **free** Apple account that exists today and on the **paid**
  one planned once the apps are solid. Android is the reference (UnifiedPush through a self-hosted ntfy,
  WorkManager).
- SPEC §209–§212 are not on `main` at the time of writing and were not read.
- Grounded in the code on `main` at the time of writing: `brain-assist/assist/{notify,push,notes_push,approvals}.py`,
  `apps/brain-android/core/{push,sync}`, `core/model/.../push/Push.kt`, `app-messaggi/.../push`.

---

## Riepilogo in italiano

**Sull'account gratuito non esiste nessuna push firmata da noi** (niente entitlement push, profili da 7
giorni, al massimo 3 app per dispositivo): per ora l'app si aggiorna quando è aperta, programma notifiche
**locali** dai dati sincronizzati e tiene una casella «Notifiche» interna. L'unica consegna istantanea
possibile subito è l'**app ntfy ufficiale** per iOS (che ha già l'entitlement) collegata al nostro ntfy: il
server ha **già** `upstream-base-url` su ntfy.sh, quindi il costo di privacy c'è già oggi (ntfy.sh vede
l'hash del topic e l'id del messaggio, mai il testo). Con l'account a pagamento si passa ad **APNs diretto**
(chiave `.p8`, HTTP/2, payload con solo un id, estensione di servizio che decifra/recupera sul telefono):
niente intermediari oltre Apple. Lato server serve un trasporto `apns` accanto a UnifiedPush in
`push.py`/`notify()`, un gateway Matrix per Messaggi e pochi test. Costo stimato: 2–3 giorni ora, 6–9
giorni il giorno dell'account a pagamento.

---

## 1. Push on iOS: the options

### 1.1 Facts from vendor documentation

Apple pages are JavaScript-rendered; the figures below were read from Apple's published documentation
JSON (developer.apple.com/tutorials/data/documentation/...) or the ntfy docs, not recalled.

| Fact | Source |
|---|---|
| Payload limit is **4 KB** (4096 bytes) for ordinary notifications, 5 KB for VoIP; JSON must not be compressed | [Sending notification requests to APNs](https://developer.apple.com/documentation/usernotifications/sending-notification-requests-to-apns), [Generating a remote notification](https://developer.apple.com/documentation/usernotifications/generating-a-remote-notification) |
| Token-based auth: a JWT must be refreshed **no more than once per 20 minutes and no less than once per 60**; APNs rejects tokens older than an hour and errors on a new token more than once per 20 minutes on a connection | [Establishing a token-based connection to APNs](https://developer.apple.com/documentation/usernotifications/establishing-a-token-based-connection-to-apns) |
| Background (`content-available`) pushes are low priority, **delivery is not guaranteed**, may be throttled, and Apple says not to send more than **two or three per hour**; a notification held for an app the user force-quit is discarded | [Pushing background updates to your app](https://developer.apple.com/documentation/usernotifications/pushing-background-updates-to-your-app) |
| A **notification service extension** modifies a push before display; it has about **30 seconds**; if it fails or times out the system shows the original content (which can be a still-encrypted placeholder) | [Modifying content in newly delivered notifications](https://developer.apple.com/documentation/usernotifications/modifying-content-in-newly-delivered-notifications) |
| A free account: **3 apps per device**, provisioning profiles **expire after 7 days**, 3 registered test devices, 10 App IDs, testing only (no TestFlight/App Store) | [Choosing a membership](https://developer.apple.com/support/compare-memberships/) (as quoted by search results; reconfirm in Xcode, see §4) |
| Web Push for Home Screen web apps: iOS/iPadOS **16.4+**, installed to the Home Screen with a `standalone` manifest, permission asked from a user gesture, standard Push/Notifications/Service Worker APIs, **no Developer Program membership needed**; allow `*.push.apple.com` | [WebKit: Web Push for Web Apps on iOS and iPadOS](https://webkit.org/blog/13878/web-push-for-web-apps-on-ios-and-ipados/) |
| Self-hosted ntfy on iOS: instant delivery needs `upstream-base-url`; each message makes the server publish a **poll request** upstream carrying only the **message id** (`X-Poll-ID`) and the **SHA-256 of the topic URL**; the device then fetches the real message from your server; the visible fallback text is the literal "New message"; without upstream delivery "can take hours" | [ntfy docs: iOS instant notifications](https://docs.ntfy.sh/config/#ios-instant-notifications) |
| ntfy.sh logs topic names and IP addresses for troubleshooting/rate limiting; the iOS app can add topics on your own server; the author calls the iOS app "bare bones" | [ntfy FAQ](https://docs.ntfy.sh/faq/) |
| Pushover: one-time **$4.99 per platform**, 10,000 messages/month free | [Pushover pricing](https://pushover.net/pricing) |

Not verified from a primary source (treat as unverified until tried): the exact set of capabilities Xcode
offers to a Personal Team (the capability table did not render; widely reported: no Push Notifications, no
App Groups, no Associated Domains; Xcode's Signing & Capabilities tab is the authority); the
critical-alerts entitlement (requested from Apple by form, granted case by case; not worth having for a
home server); the ~64 pending local-notification cap (recalled, check on a device); the exact
`apns-collapse-id` limit (64 bytes, recalled) and whether a collapse id replaces a notification **already
on screen** (test it, §3.6).

### 1.2 The options

**A. Native APNs (paid account).** brain-assist signs an ES256 JWT with a `.p8` key (Key ID + Team ID),
opens HTTP/2 to `api.push.apple.com` (production) or `api.sandbox.push.apple.com` (development builds),
and `POST /3/device/<token>` with `apns-topic` = bundle id, `apns-push-type`, `apns-priority`,
`apns-collapse-id`, `apns-expiration`. Needs: paid account, Push Notifications capability on each App
ID, one key (a single key works for all five apps), a sender module. Privacy: Apple sees that *a push for
bundle X reached device Y* and the (small) payload. Our rule: the payload carries **no content**, only
ids, and a notification service extension on the phone either **decrypts** a sealed blob (reusing the
RFC 8291 encryption `push.py` already has) or **fetches** the text by id. Reliability: best available on
iOS. Setup effort: highest, but one-off.

**B. The official ntfy iOS app + our ntfy.** The ntfy app already carries the push entitlement and its
App Store build is wired to ntfy.sh's APNs/Firebase path. Our ntfy publishes a poll request upstream, the
phone wakes the ntfy app, which fetches the message from our server. **Works on the free account** because
the entitlement belongs to the ntfy app, not ours. Facts about our setup, read on the server today:
`upstream-base-url` is **already set to ntfy.sh** (Android pushes already trigger a poll request upstream,
for *every* message on *every* topic, because the setting is server-wide). Hence option B adds **no new
leak**: ntfy.sh sees a topic hash, a message id and timing, never the text; Firebase/Apple relay a
body-less poll. What it does reveal is volume and timing of all pushes, and the iOS user's IP to ntfy.sh.
For a privacy stance that already accepts this for Android it is acceptable; if the stance changes, remove
`upstream-base-url` and Android keeps working (UnifiedPush does not use it).
Catches: (1) the iOS app cannot render the existing `up*` messages, whose bodies are RFC 8291 ciphertext:
iOS needs **its own plaintext topic per person** carrying generic text ("ERI: 2 new items") and a `Click`
URL; (2) the tap opens the ntfy app, and from there our app only through a **custom URL scheme**
(`eri-chat://...`) which works on a free account (universal links need Associated Domains = paid);
(3) the phone must reach our ntfy to fetch the real text: if that host is only reachable over the private network, the iPhone shows the generic "New message" whenever the VPN is off; (4) the ntfy app needs the oauth/token login of our ntfy (deny-all); (5) a separate ntfy instance used
only for iOS, with upstream enabled, would keep the Android instance fully isolated if wanted.

**C. Pushover and similar relays.** Cheap ($4.99 once), works with a free account (their app holds the
entitlement), simple API. Cost: the message text transits a third party in clear, and it is another
account/secret. Worse on privacy than B (B sends no text out) and not better on reliability. Not
recommended.

**D. UnifiedPush.** Does not exist on iOS (it relies on a distributor app holding a background
connection; iOS forbids that). Nothing to do.

**E. Web Push to the dashboard PWA.** Fits the **web dashboard / desktop** story (a person who installs
the dashboard to the Home Screen on iOS 16.4+ gets real push with no Apple fee), but not the native apps.
`push.py` has no VAPID signing today and its endpoint allowlist is the ntfy host only; supporting it means
VAPID keys, a `webpush` transport and `*.push.apple.com` in the allowlist. Optional, low priority; useful
only for "dashboard in the pocket".

### 1.3 Comparison

| | Privacy | Cost | Reliability | Setup | Free account |
|---|---|---|---|---|---|
| A. Native APNs | best (id only, sealed or fetched) | 99 EUR/yr | best | high, one-off | no |
| B. ntfy iOS app | good (hash + id upstream, already the case) | 0 | good, but a 3rd-party chain and a "bare bones" app | low | **yes** |
| C. Pushover | worse (text in clear to a third party) | $4.99 | good | low | yes |
| D. UnifiedPush | n/a | n/a | n/a | n/a | n/a |
| E. Web Push (PWA) | good (Apple relays encrypted Web Push) | 0 | fair (PWA must be installed) | medium | yes, web only |

### 1.4 What the app does on the free account

Nothing push-wise is ours, so the app is **pull-first**:

1. **Foreground refresh**: sync on `scenePhase == .active` and on pull-to-refresh (§2).
2. **Local notifications scheduled from synced data**: task due dates and reminders, note reminders
   (`notes_push.py` keeps only id and title), the daily briefing time, calendar events. Rescheduled at every
   sync. iOS caps pending local notifications (about 64, unverified): schedule the nearest N and re-fill.
3. **`BGAppRefreshTask`** (and `BGProcessingTask` for heavier work): opportunistic and **not guaranteed**;
   the system decides from usage patterns, battery and network, typically a few runs a day, none for an
   app the user never opens or has force-quit, none when Background App Refresh is off. Use it to top up
   the local-notification schedule and pull small deltas; never as a delivery guarantee. Needs the
   `UIBackgroundModes` entries `fetch`/`processing` (these are Info.plist keys, not a paid capability).
4. **An in-app inbox** (the existing `inbox.py` / «Notifiche» section): every notification is archived
   server-side whatever the channel, so the app shows what it missed when it is opened.
5. **Optional: B (ntfy app)** for the few things that cannot wait: approvals, alarms, a finished Code
   session, a new Messaggi message. It is the only instant path on the free account.

Consequences to accept on the free phase: approvals have a 15-minute expiry (`approvals.py`) and many
will lapse unless B is on; **`device_action` / `action_result` does not apply on iOS** (phone tools are
out of v1, §201), so there is no "wake the phone to act" requirement to meet; with at most **3 apps per
device** and 7-day profiles, install **Chat** first (the orb/voice app), plus **Task** and **Note**;
Brain and Messaggi wait for the paid account. Re-signing every 7 days is manual (Mac over SSH,
`xcodebuild` with the free team), so the free phase is a development phase, not daily use.

---

## 2. Sync design on iOS (Notes, Tasks, Messaggi, Inbox)

**Prerequisite, not yet true today:** the engines are *not* common code yet. `SyncLoop` (`core:sync`) is
plain Kotlin and can move to `commonMain`, but `core:sync` itself is an Android module (it imports
`android.content.Context` and `androidx.work`), and the engines and their stores live in Android app
modules (`app-notes/.../sync/SyncEngine.kt`, `app-tasks/.../sync/{SyncEngine,TaskMerge}.kt`,
`MatrixSyncEngine` in `app-messaggi`); §201 lists a shared SQLite layer for Notes/Tasks/Messaggi as "not
done yet". Moving them to common code is the shared-storage agent's scope; this design **depends on it**
and, once done, iOS reuses the engines unchanged, with only the **triggers** differing. Android's
`SyncSchedule` (WorkManager: one job 5 s after a local change, a periodic pull every 30 min for Task and
60 min for Note) has no iOS twin, so an `expect/actual` `BackgroundScheduler` replaces it.

| Trigger | iOS mechanism | Notes |
|---|---|---|
| App comes to front | `scenePhase == .active` → `SyncLoop.syncNow()` | Primary. Debounce 2 s; skip if the last full sync was under 30 s ago |
| Local edit | existing debounce in `SyncLoop`, plus `UIApplication.beginBackgroundTask` so a sync started on the way to the background can finish (~30 s) | Replaces WorkManager's "after local change" job |
| Pull-to-refresh | forced `syncNow(force = true)` | Ignores the "offline" rule like the Android worker |
| Periodic | `BGAppRefreshTask`, request again at each run (`earliestBeginDate` is only a hint, no interval is promised) | Opportunistic: do not promise freshness |
| "Something changed" | silent push (`content-available`) when paid | See below |
| Network back | `NWPathMonitor` feeds `ServerReachability` (the shared rule in `core:network`) | Equivalent of Android's connectivity trigger |

**Battery and data policy**: one sync at a time (the engine's lock); delta only (etag/`modified` the
engines already use); no sync while Low Power Mode is on except foreground and pull-to-refresh;
background runs stop at the 30 s system budget and resume at the next trigger; attachments and images are
fetched lazily in foreground, never from `BGAppRefreshTask`; Wi-Fi/Tailscale reachability is checked first
so a refresh on an unreachable server costs one failed request, not a retry loop.

**Conflicts** are the engines' business, unchanged: Note keeps conflict copies, Task uses `TaskMerge`,
the etag rule of §24.3 applies. iOS adds one rule: a background run that ends mid-merge must leave the
store consistent (the engines already commit per item).

**Mapping `notes_push` to a silent push.** `notes_push.changed()` today coalesces changes to one
data-only `{"type":"refresh"}` per 15 s and sends it to the person's *other* Note devices (the origin
phone says who it is with `X-Push-Device`). On iOS the same event becomes one APNs **background** push
(`apns-push-type: background`, `apns-priority: 5`, `content-available: 1`, no alert). Because Apple asks
for **no more than 2–3 per hour** and drops the rest, the iOS transport must coalesce to **minutes**, not
15 s: a per-device token bucket (≤ 3/hour), last-wins, with the app syncing on the next foreground
anyway. The silent push is a bonus that warms the store, never the way the user learns of a change; a
visible notification (below) is used when the user must know. Messaggi does not use it: Matrix has its own
sync and its own pusher (§3.7).

---

## 3. Server-side changes (small and concrete)

### 3.1 Registry: a transport per registration
`push.py`'s store assumes every registration is a URL: `endpoint` is the key, `validate_endpoint()`
enforces the ntfy prefix, `409 push.endpoint_taken` compares endpoints, and a 404/410 from ntfy sets
`gone`. Keep that path untouched and add a field:

```
{ "transport": "apns",              # missing = "unifiedpush" (every existing row)
  "user_id", "device_id", "instance", "app", "token_name", "updated", "stale", "failures",
  "apns": { "token": "<hex>", "env": "sandbox|production", "bundle_id": "<id>" } }
```

- `POST /v1/app/push/register` accepts `transport: "apns"` with `apns_token`, `apns_env`, `bundle_id`
  (and no `endpoint`/`p256dh`/`auth`). Validation: token = 64–200 hex characters; `env` in the two values;
  `bundle_id` must be one of an allowlist `APNS_BUNDLE_IDS` (one id per app: `brain|chat|notes|tasks`,
  plus messaggi), which also fixes the `app` field, so a client cannot aim the server's key at another bundle.
- Uniqueness key for apns rows: `(bundle_id, token)` (replaces the endpoint check); the `409` rule becomes
  "this device token belongs to another user".
- **Per-app topics**: the app is already a first-class field (`brain|chat|notes|tasks`); `apns-topic` is the
  bundle id of that app. Add `messaggi` only if the gateway in §3.7 is built.
- **E2E key for the extension**: the app generates a P-256 key pair in the Keychain and sends `p256dh` +
  `auth` as today; `encrypt_webpush()` is reused to seal the payload (§3.4).

### 3.2 The APNs sender (`assist/apns.py`)
- **Auth**: ES256 JWT (`iss` = Team ID, `kid` = Key ID, `iat`) signed with `cryptography` (already a
  dependency: **no PyJWT needed**); the `.p8` and ids come from env/secret (`APNS_KEY_FILE`,
  `APNS_KEY_ID`, `APNS_TEAM_ID`), never from the repo. Cache the token and **re-mint it every 40 minutes**
  (inside Apple's 20–60 minute window); a constant mint-per-request would trigger `TooManyProviderTokenUpdates`.
- **HTTP/2**: `httpx` needs the `h2` extra (`httpx[http2]`; add to `requirements.txt`/`.lock`), a long-lived
  `AsyncClient(http2=True)` per environment (`api.push.apple.com`, `api.sandbox.push.apple.com`); the
  connection is kept open (Apple recommends it).
- **Headers**: `apns-topic` = bundle id, `apns-push-type` (`alert` | `background`), `apns-priority`
  (10 for alerts the user waits for, 5 otherwise and always 5 for background), `apns-collapse-id`,
  `apns-expiration` (now + `PUSH_TTL_S`, default 24 h as for UnifiedPush; 0 for ephemeral ones), body
  ≤ 4096 bytes enforced before sending.
- **Error handling** (response `reason`): `BadDeviceToken` (400) and `Unregistered` (410) → mark `gone` and
  remove the row (as 404/410 do today); `DeviceTokenNotForTopic` and `TopicDisallowed` → log an error,
  count a failure, do **not** retry (a config bug); `ExpiredProviderToken` / `InvalidProviderToken` →
  re-mint once and retry once, then alarm; `TooManyRequests` (429), `InternalServerError`, `ServiceUnavailable`
  (5xx) → retry with exponential backoff (1 s, 4 s, 16 s, max 3 attempts, honouring `Retry-After`); a
  sandbox token sent to production (`BadDeviceToken`) is the classic mistake, hence `env` per row.
- Result shape identical to `_deliver()`'s (`ok`, `status`, `gone`, `error`, `encrypted`) so `send_push()`
  and `notify()` aggregate it unchanged.

### 3.3 One `notify()` path
`send_push()` already splits per registration. Change: `_deliver(reg, data, cfg)` dispatches on
`reg.get("transport", "unifiedpush")` to `_deliver_unifiedpush` (today's code) or `apns.deliver`. A person
with an Android phone and an iPhone gets both; `_pick_per_device` still keeps one row per
`(device, app)`. Fallback to Second Brain when the target app has no usable registration stays, and an
iOS device whose app is not installed (no row) simply is not targeted. `notify()`, its categories,
preferences, inbox archive and WhatsApp channel need **no change**.

### 3.4 Payload shape and privacy rules
Android pushes carry `{type, title, body, deep_link, notification_id, priority_hint, approval?, checkin?}`
sealed with RFC 8291 when the app sent keys. For APNs the rule is **the visible APNs alert never contains
user text**:

- **Visible push** (`apns-push-type: alert`, `mutable-content: 1`):
  `{"aps": {"alert": {"title": "ERI", "body": "New notification"}, "mutable-content": 1, "thread-id": "<app-or-conversation>", "category": "<UNNotificationCategory id>", "interruption-level": "active"|"time-sensitive"}, "e": "<base64 RFC 8291 blob of the same JSON as Android>", "nid": "<notification_id>"}`.
  The **notification service extension** decrypts `e` on the phone (no network: works with the server
  unreachable) and replaces title/body; if it cannot (no key, timeout, 30 s) it **fetches by `nid`** from
  the notification archive (`/v1/app/notifications`, by id; a by-id read route may need adding) with the shared login, and failing that the generic text stays. The sealed blob
  must fit the 4 KB limit: bodies are already capped at 1000 characters; if the blob is larger, drop `body`
  and keep `nid` only.
- **Approvals**: the approval `nonce`, verb and argument travel **only inside the sealed blob** (as today:
  "only in the encrypted push, never in the archive"); never in `aps`. The extension builds the Approve/Deny
  actions from the decrypted data; the action posts to the existing approval route with the app's token.
- **Silent push** (`apns-push-type: background`, `content-available: 1`, priority 5): `{"aps": {"content-available": 1}, "t": "refresh", "app": "notes"}` and nothing else.
- **Time-sensitive** interruption level (a Time Sensitive Notifications capability on the App ID; unverified,
  Apple's entitlement page did not load) is the right level for approvals and alarms if it is available. **Critical alerts** need a separate
  Apple-granted entitlement and are not worth requesting here.

Type/channel mapping (Android channel → iOS):

| `PushChannel` (Android) | When | iOS `UNNotificationCategory` / interruption | priority |
|---|---|---|---|
| ASSIST (`assist`, `confirm`, chat/code deep links) | answer ready, session ended | `assist`, active | 10 |
| APPROVAL (`approval`, `approval_result`) | action needs a decision | `approval` with Approve/Deny, time-sensitive | 10 |
| ALERT (`priority_hint` warning/critical) | infra alarms | `alert`, time-sensitive | 10 |
| REMINDER (`reminder`, `briefing`) | reminders, daily briefing | `reminder`, active | 10 (5 if > 1 min ahead) |
| SYSTEM (job, test) | everything else | `system`, passive | 5 |
| `refresh` | data-only change | background push | 5 |

Users configure channels in iOS Settings per category (the iOS equivalent of Android channels); per-category
preferences already live on the server (`/v1/app/notify/prefs`) and still choose push vs WhatsApp.

### 3.5 Retry, TTL, collapse
- TTL: `apns-expiration` = now + `PUSH_TTL_S` (24 h); `refresh` and `test` use 0 or 5 minutes (stale refreshes are useless).
- `apns-collapse-id`: the **approval id** for approvals and results (so the result replaces the question,
  as on Android), the conversation id for chat, the note/task id for reminders, a fixed `refresh-<app>` for
  silent pushes. Max 64 bytes: hash anything longer.
- No server-side retry beyond the 3 attempts above; a failed iOS delivery is still in the inbox archive.

### 3.6 Tests to write (pytest, no real APNs; same style as the existing push tests)
- Registration: valid/invalid token, env, bundle allowlist, `endpoint_taken`-style ownership, legacy rows
  with no `transport` still go through UnifiedPush.
- JWT: header/claims, ES256 signature verifies with the public key, 40-minute re-mint, no mint per request.
- Headers per type (alert/background/priority/topic/collapse/expiration) against a fake HTTP/2 transport.
- Error table: each `reason` produces the documented action (gone removal, retry/backoff, no retry on topic
  errors, one re-mint on expired token); 4096-byte limit enforced.
- Payload privacy: no `title/body` text, no approval nonce, and no personal text in `aps`; the sealed blob
  round-trips with the existing RFC 8291 decrypt.
- Mixed fleet: one person, Android + iOS rows, `send_push` returns per-device results; fallback to Brain
  works for an iOS app with no row.
- Token bucket for silent pushes (≤ 3/hour/device, last-wins).
- To run by hand once on the paid account (not unit-testable): collapse-id replacing a notification already
  on screen; extension decryption on a device; sandbox vs production tokens.

### 3.7 Messaggi (Matrix)
Android's Messaggi registers a Matrix pusher (`pushers/set`, `format: event_id_only`) whose gateway URL is
derived from the UnifiedPush endpoint (`NtfyMatrixGateway`): Synapse → ntfy's Matrix gateway → the phone.
iOS has no UnifiedPush endpoint, so the pusher URL must point at a **Matrix push gateway that speaks
APNs**: a small `POST /_matrix/push/v1/notify` route in brain-assist (or Sygnal, extra container) where
`pushkey` is the APNs token and `app_id` the bundle id. `event_id_only` already keeps text and sender out of
what Synapse hands the gateway; the gateway sends a visible push with only the room/event id plus
`mutable-content`, and the extension fetches the event (it then needs the Matrix access token in the shared
keychain group → paid account). Until then Messaggi on iOS is pull-only, like the rest.

---

## 4. Phased plan

### Phase 1 - free account, now (≈ 2–3 days, mostly app side; **after** the engines/stores are in common code, see §2)
- `expect/actual BackgroundScheduler`: `scenePhase` sync, pull-to-refresh, `NWPathMonitor`,
  `beginBackgroundTask` after local edits, one `BGAppRefreshTask` (0.5–1 d).
- Local notifications from synced data: tasks, note reminders, briefing, calendar; respect the pending cap
  (1 d). Permission prompt copy and per-category switches in the app (0.5 d).
- In-app Notifications inbox on `inbox.py` (probably exists in the shared screens; wire it, 0.5 d).
- Optional: the ntfy-app route (B): one plaintext iOS topic per person, generic text and `Click:
  eri-chat://...`; server work is a new category sink in `notify()` (0.5–1 d). Do it only if the owner
  wants instant approvals before paying; skip otherwise.
- Verify in Xcode which capabilities a Personal Team offers, and install Chat + Task + Note (3-app cap).
- **Not** to build now: any APNs code path that cannot be tested (no key, no entitlement).

### Phase 2 - the day the paid account exists (≈ 6–9 days)
Checklist:
1. Enrol (99 EUR/year); create App IDs for the five bundle ids with **Push Notifications**, **App Groups**,
   **Keychain Sharing**, **Time Sensitive Notifications**, **Associated Domains** (universal links), Background Modes (remote notification, fetch).
2. Create one **APNs auth key (.p8)**; store key + Key ID + Team ID in the secrets store, not in the repo.
3. Server: §3.1–3.6 (≈ 3 d): registry transport, `apns.py`, dispatch, tests, `httpx[http2]`. First test
   against the sandbox with a debug build.
4. App: `registerForRemoteNotifications`, token upload (with `env`), notification service extension (+ its
   target in `generate-xcodeproj.rb`), categories and Approve/Deny actions, silent push handler (≈ 2–3 d).
5. **Keychain/App Group migration for the shared login** (§201's `KeychainSecretStorage` access group and
   `UserDefaultsKeyValueStorage` suite): the extension needs the token, so extension and shared login are
   one milestone (≈ 1–2 d, includes a one-time migration of the login saved by free-account builds).
6. TestFlight build (internal testers) so profiles stop expiring; production environment test; switch
   `APNS_ENV` per build (debug = sandbox, TestFlight/App Store = production).
7. Messaggi gateway (§3.7, ≈ 1–2 d) if wanted; optional Web Push for the dashboard PWA (≈ 1–2 d).

### Risks and unknowns
- Free-account capability set and the 3-app limit: reconfirm in Xcode before planning installs.
- Sandbox vs production tokens, a wrong bundle id in the topic, a revoked key: each fails silently except
  for the `reason`; the sender must alarm on repeated 4xx configuration errors, not swallow them.
- The extension has ~30 s and limited memory; decryption must stay cheap and offline-capable.
- iOS drops or delays background pushes freely; every design above treats them as a hint.
- The ntfy iOS app is described by its author as "bare bones"; B is a stopgap, not a platform.
- `send_push`'s fallback to Brain is decided per person, not per device: an iPhone registered for Chat suppresses the fallback for an Android phone of the same person that lacks Chat; make it per device when the iOS transport lands.
- `upstream-base-url` is server-wide and already on; it is a metadata leak for Android today too (topic hash,
  message id, timing). Decide consciously whether that stays.
- Apple fees and rules change; the numbers above are as read on 2026-11-15.

### Not worth doing
- Critical alerts (special entitlement, no use case at home scale).
- VoIP pushes / CallKit for the voice orb (strictly for real calls; Apple requires CallKit use).
- Background-polling hacks (silent audio, location keep-alive) to fake push: rejected by review and drain battery.
- Pushover or other third-party relays (text in clear to a vendor).
- Sending full text in `aps.alert` ("simpler"): leaks content to Apple and breaks the privacy rule above.
- A self-built persistent socket to the server for iOS: iOS suspends it; that is what APNs is for.
