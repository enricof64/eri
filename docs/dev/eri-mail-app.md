# ERI Mail on the phones (M4a: read and triage)

ERI Mail is a phone app for the mail that the ERI server already holds. This page is the architecture of the first phone slice
(roadmap `docs/design/2026-12-eri-mail-roadmap.md`, row M4, part **a**: read and triage, Android first). It follows ERI Files and ERI Finance:
a contract module, a shared UI module, an Android host, a catalog entry released as a dev pre-release (tag `mail-vX.Y.Z`; the Obtainium filter `^eri-mail-` applies to the asset name, `eri-mail-<version>.apk`, not to the tag). Every name, address and message in the
tests, the demo and the screenshots is invented (`alice`, `bob`, `example.org`).

**State.** Android: built and tested against a fake backend. iOS: `:core:mail` and `:core:mailui` compile for `iosArm64` and
`iosSimulatorArm64` (the Linux klib check lists them); there is **no iOS host yet** and nothing here was run on a device, a simulator or against
a real server. The device checks and the iOS app are the owner's next step on the Mac (see "Not done").

## The rule of the product

The phone never talks to Gmail, Microsoft or an IMAP server. It reads **ERI's stored copy** through the mail routes of the ERI server
(`/v1/mail/...`, `docs/dev/eri-mail-core-contract.md` and the routes of `brain-assist/assist/mailclient/`), signed in with the same
profile (server address + token) as the other ERI apps, kept in this app's own Keystore. Connecting an account stays a web job.

## Modules

| Module | What it holds |
|---|---|
| `:core:mail` (KMP, no UI) | wire models; `MailBackend` with `NativeMailBackend` (ktor) and `FakeMailBackend` (invented data); `MailRepository` (inbox, conversation, search, actions, outbox, device snooze, sync); `MailController` (StateFlows for the screens); the cache (`MailCache`: `MemoryMailCache`, `SqlMailCache`) and its size policy; `PayloadCipher` (Android Keystore AES-GCM, iOS Keychain + encrypt-then-MAC) |
| `:core:mailui` (KMP + Compose Multiplatform) | the gate (`MailApp`: app lock, sign-in or demo), the inbox, the conversation, search, settings; strings en + it as Compose Resources; `AppLockController` |
| `:app-mail` (Android) | `MailApplication` (profiles, the sealed SQLite file in `noBackupFilesDir`, the BiometricPrompt lock, the network signal), `MainActivity` (`FLAG_SECURE`, no deep link), icon, manifest |

`PayloadCipher` and `AppLockController` are **copies** of the ones in `:core:finance` / `:core:financeui` (alias `eri_mail_cache_`, prefs `mail_lock`),
on purpose: depending on those modules would put Finance inside the Mail APK. If a third app needs them they move to a neutral module in their own PR.

## What the app reads and writes

| Screen | Routes | Notes |
|---|---|---|
| Inbox (all mailboxes in one list) | `GET /v1/mail/inbox` (filters `account`, `unread`, `starred`, `view`; the server merges mailboxes and pages with its own cursor) | the server answers per conversation; `INBOX` label = in the inbox; the server's snooze state (`snoozed_until`) hides a row, as the contract says |
| Conversation | `GET /v1/mail/conversations/{mailbox}/{cid}` (list) then `GET /v1/mail/mailboxes/{m}/messages/{id}` (cleaned text) for the newest four | bodies of the conversations opened are kept in the cache; older ones load on tap |
| Search | `GET /v1/mail/search` (`sort=date`), the server's operators | offline: a scan of the cache (see below) |
| Archive, star, read | `POST /v1/mail/mailboxes/{m}/actions` with `Idempotency-Key` | see the outbox |
| Mailboxes and who may write | `GET /v1/mail/mailboxes` (`write.available`, `write_enabled`) | the actions are offered only where both are true; otherwise the screens say why |
| Sync check | `GET /v1/mail/mailboxes/{m}/changes` (a version counter, **not** a delta) | `MailRepository.sync` re-reads the first page when it moved (live mailboxes always re-read) |

The ids that come from the server go into URL paths: `NativeMailBackend` accepts only `^[A-Za-z0-9_.:~=-]{1,300}$` and never `.` or `..`.

## Offline: the cache, the size setting, search

- One SQLite file per profile (`noBackupFilesDir/mail/<profile>.mail1.db`, out of every backup). Mail text lives only in **sealed** columns (AES-GCM under a key
  generated in the Android Keystore; the row key is the associated data, so a ciphertext copied onto another row does not open). The clear columns are the mailbox id,
  the date as a number and three booleans (in Inbox, unread, starred) so the list can be walked without decrypting everything. **There is no full-text index on disk.**
  Sign-out deletes the file, its `-wal`/`-shm` and the key. A lost key reads as an empty cache, never as an error.
- **Size setting** (a per-device choice, in Settings; roadmap decision 6): *Recent* (default: the last 30 days **plus** the 500 newest conversations whatever their age), the last
  3 months, the last 12 months, or *everything stored on the server* (hard caps 5 000 / 20 000 / 60 000 / 200 000 conversations). The policy runs after each refresh and when the
  setting changes (`evictionVictims`, tested), and drops the bodies of what it drops. The outbox and the device snoozes are never evicted.
- **Offline search** decrypts the bounded cache in memory and scans it (subject, snippet, sender, participants, the bodies opened before; `from:`, `is:unread`, `is:starred`,
  `has:attachment`). Online search is the server's.
- The list is the cache when the server cannot be reached, with a banner that says so; the controller shows the cache first and the server's answer when it arrives.

## The outbox

Archive, star and read are applied to the cached row **at once**, queued in the outbox (a table in the same sealed file, so it survives a restart) and sent as
`POST .../actions` when the network is there (on start, on foreground, when Android reports a network, on refresh). A queued entry names the conversation; the **message ids are
resolved at send time** (all the messages of the conversation, at most 200 ids and 20 operations per call).

- The opposite of a change that has not been sent cancels both (star then un-star offline sends nothing). This is also how Undo works.
- **Retry** (429, 5xx, no network): back-off 30 s, 2 min, 10 min, then hourly; a manual refresh or a network signal tries again at once.
- **Permanent refusal** (403 `mail.write_off` / `mail.write_disabled`, 409 `write_unsupported` / `scope_needed` / `needs_reauth`, 422, 404): the change is **rolled back on the phone**
  and kept as a failed entry, shown at the top of the inbox with the reason until dismissed. A refresh never undoes a change that is still waiting.
- 401 stops the flush and keeps everything queued.
- The server writes are **off by default** (`MAIL_CLIENT_WRITES` and, per mailbox, `write_enabled`). Where they are off the screens do not offer archive or star (the outbox would only
  collect refusals) and say how to turn them on in ERI Brain. Nothing in the app sends or deletes mail.

## Snooze is on the phone only

The server has no snooze to set: it is not in `WRITE_OPS`, setting it is M5 (`docs/dev/eri-mail-core-contract.md`: «state only: the snooze action is M5»). So snooze on the phone is a
record in the sealed cache («back at <time>», presets of 3 hours, 24 hours, 3 days, a week), it hides the conversation **on this phone only**, says so in the dialog, and nothing is sent.
It does not go through the outbox because there is nothing to send. When M5 adds the server operation, the preset sends it through the outbox and this local record goes.

## App lock and privacy

- The lock is **on by default** (BiometricPrompt with the device credential as the fallback; the OS owns the retry limits). While locked nothing is composed, so no mail is drawn or read from
  the cache whatever started the app. A new process is always locked; the unlocked state is never stored. A phone with no screen lock gets an explicit «use without a lock».
- `FLAG_SECURE` on the window (no screenshot, no recents thumbnail), `allowBackup=false`, one exported component (the launcher), **no deep link** (a test reads the manifest).
- No analytics, no crash reporter, no remote images, no HTML: the phone shows the server's cleaned text.

## Tests

`:core:mail` (JVM and Robolectric): the models and dates, the HTTP client against a stub (paths, bearer, idempotency key, error taxonomy, hostile ids), the repository over the fake backend
(unified list, offline, reconcile, optimistic action, outbox, coalescing, batching, rollback, retry, snooze, search, size policy), the controllers, the sealed SQLite file (nothing readable at rest, a lost
key, a transplanted row, eviction). `:core:mailui`: the screens over the demo data (list, filters, conversation, archive and undo, a read-only mailbox, snooze, search, settings, lock, offline),
en and it keys in step. `:app-mail`: the lock default, the manifest, `FLAG_SECURE`, the file out of backups and gone with its key on sign-out; `MailShotsTest` writes reference screenshots of the demo
(light and dark, en and it) when `MAIL_SHOTS_DIR` is set: `MAIL_SHOTS_DIR=/some/dir ./gradlew :app-mail:testDebugUnitTest --tests '*MailShotsTest'`.

## Catalog, CI and release

`.github/android-apps.json` has the entry `eri-mail` with `release: true`: the PR builds and tests it (module `:app-mail`) and `android-release.yml` plans it. `mail-v0.1.0` exists as a **pre-release** (the dev channel: with «Include prereleases» off in Obtainium nobody receives it; the stable channel needs the promote workflow, `android-promote.yml`). `ios-compile-linux.yml` lists `mail mailui` among the modules it compiles.

## Signing in

Three ways, all ending in an ordinary device token named `app-<user>-<device>` (the name the `/v1/mail/*` own-session check accepts):
a pairing QR or pasted token; «Use the ERI Brain profile» (same signing key); and
**«Accedi con <provider>»** (SPEC §94.6). The last one has the app id `mail`, so its redirect address is `eri://oauth/callback/mail`
(the only deep link of the app; a manifest test pins it) and the server accepts `device.app = "mail"` on `POST /v1/auth/exchange`.
Register that redirect at the identity provider (docs/deploy/oidc.md section 8) and deploy this brain-assist **before** the app: an older
server answers 400 `auth.bad_request` to the new app id.

**Sign-out and a shared token.** `Profile.shared` (persisted with the profile list, default false = older profiles unchanged) is set when the
profile was taken through «Use the ERI Brain profile» (`ProfileSharePolicy.parseResult` marks the invite `shared`). `MailSignOut` then deletes the
saved mail and the profile but does **not** call `POST /v1/auth/logout`: that token is ERI Brain's own and revoking it would sign ERI Brain and the
other apps out; sign out of ERI Brain to revoke it. Tokens from a QR, a pasted token or a provider sign-in are still revoked. A profile saved by an
earlier build cannot be told apart: its first sign-out still revokes.

## Refresh and new mail

- **Pull to refresh** on the inbox (the refresh button stays). The list also refreshes on start, foreground and when the network comes back.
- **New-mail alert** (push, opt-in): Settings > New mail > «Notify me of new mail». It registers this phone with the server as push app `mail`
  (UnifiedPush, so it needs a distributor app and, on Android 13+, the notification permission, asked only then). The server sends it when
  `MAIL_EVENTS_ENABLED` and `MAIL_NOTIFY_NEW` are on (default off, `docs/operate/mail-client.md`). The text is **a count only**: the phone
  builds «N new mails» itself from the number, so a sender or a subject can never show, and the notification is private on the lock screen.
  Signing out first removes the registration on the server.
  If the system refuses the notification permission (or it was refused before, or notifications are off for the app), the switch stays off and
  Settings says why, with a button that opens the app's notification settings; coming back with notifications allowed clears the message.
- **Periodic check** (on by default, switch in the same section): about every 30 minutes, only on a network and not on a low battery, and
  only while the app was opened in the last 7 days (it stops itself after that and starts again when the app is opened). It asks for one
  number (`GET /v1/mail/inbox/counts`, the unread count), never opens the sealed cache, and announces a rise as a count only when the push
  alert is not registered (so nobody is told twice). The first check only remembers the number.

## Not done (next, in order)

1. **Verify on a device against a real server.** Nothing ran outside the JVM. Open points: that a device token (`sbmcp_...`) is accepted by `/v1/mail/*` («the person's own session only»), the sealed file on a
   real Keystore, BiometricPrompt, and a mailbox with writes switched on.
2. **iOS app** (`:app-ios-mail` + SwiftUI host, TestFlight): `:core:mail` and `:core:mailui` are written for it; the Keychain cipher compiles but is not tested; on the Mac.
3. Attachments (names are listed, opening them goes through the sandbox gate, §844), the AI panel and reply, compose (M5), the section inside ERI Brain,
   a final launcher icon.
4. Server-side snooze and the `snoozed=only` list, when M5 lands.
