[Index](README.md)

# Push notifications on iPhone (APNs)

The four iOS apps (ERI Chat, Note, Task, Brain) get push notifications from Apple's service, APNs: answers that are ready, approvals (with Approve / Deny on the lock screen), schedules, shared lists, server reminders. The server side is built (SPEC §460) and **stays off until you finish this page**. It needs the paid Apple Developer Program (99 EUR/year); without it nothing below can be done and nothing breaks.

What you will end up with: one `.p8` key file on the server, three variables, and a build of each app signed with your team.

## 1. Create the key in the Apple portal

1. Sign in at <https://developer.apple.com/account> → **Certificates, Identifiers & Profiles**.
2. Note your **Team ID**: *Membership details* (10 characters, letters and digits). That is `APNS_TEAM_ID`.
3. **Keys** → **+** → name it «ERI push» → tick **Apple Push Notifications service (APNs)** → *Continue* → *Register*.
4. Note the **Key ID** (10 characters). That is `APNS_KEY_ID`.
5. **Download** the `AuthKey_<KEYID>.p8`. Apple lets you download it **once**: keep a copy in your password manager. One key serves sandbox and production, all four apps, and does not expire (unless you revoke it).
6. You do **not** create certificates by hand and do **not** need to register the App IDs yourself: with automatic signing Xcode creates them (`io.github.enricof64.eri.chat.ios`, `.notes.ios`, `.tasks.ios`, `.brain.ios`) and turns on *Push Notifications* and *Time Sensitive Notifications* from the apps' `.entitlements` files.

## 2. Put the key on the server

Never in the repository, never in the compose file as text.

```sh
mkdir -p /mnt/cache/appdata/brain-assist/secrets/apns
install -m 600 AuthKey_ABCDE12345.p8 /mnt/cache/appdata/brain-assist/secrets/apns/
chmod 700 /mnt/cache/appdata/brain-assist/secrets/apns
```

(In a generic installation: any directory outside the checkout, owned by the user the container runs as, mode `600` on the file. The server logs a warning if the file is readable by group or others.)

Mount it read-only into `brain-assist` (compose, `volumes:`):

```yaml
- /mnt/cache/appdata/brain-assist/secrets/apns:/run/secrets/apns:ro
```

## 3. The three variables

In `brain-assist.env` (or `environment:` of the service), then restart `brain-assist`:

```
APNS_KEY_FILE=/run/secrets/apns/AuthKey_ABCDE12345.p8
APNS_KEY_ID=ABCDE12345
APNS_TEAM_ID=FGHIJ67890
```

The key and the ids are the only secrets; the values above are examples. Optional: `APNS_TOPIC_PREFIX` (default `io.github.enricof64.eri.`: change it only if you changed the apps' bundle ids), `APNS_STORE`, `APNS_TTL_S`, `APNS_MAX_PER_USER`, `APNS_MAX_AGE_DAYS`.

Check it loaded (any signed-in token):

```sh
curl -s -H "Authorization: Bearer $TOKEN" https://<your-server>/v1/app/push/apns/config
# {"enabled": true}                       -> ready
# {"enabled": false, "reason": "..."}     -> the reason says what is missing:
#   not_configured, key_file_missing, key_id_missing, team_id_missing,
#   key_invalid (not an Apple .p8 / EC P-256), key_file_unreadable, http2_missing
```

## 4. Build the apps with your team

The Xcode projects are generated; the team is **never committed**. On the Mac:

```sh
export ERI_APPLE_TEAM=FGHIJ67890          # your Team ID
ruby apps/brain-ios/generate-xcodeproj.rb
```

With a team, the generator also writes `<App>/<App>.entitlements` (`aps-environment`, time-sensitive notifications) and points the project at them; without a team it writes neither, so a **free Apple account keeps working** (it cannot sign the Push Notifications capability: use `ERI_PUSH=0` to be explicit). Without `ERI_APPLE_TEAM` Xcode asks you to pick a team in *Signing & Capabilities*.

ERI Chat is the exception: its `ERIChat.xcodeproj` is committed (hand-maintained, see [`ios-mac-verification.md`](../dev/ios-mac-verification.md) §7) and has no team and no entitlements. Open it, pick your team in *Signing & Capabilities* and press **+ Capability** → *Push Notifications* (and *Time Sensitive Notifications*): Xcode writes the entitlements file itself. Do not commit that change.

Open the project, choose your iPhone, **Run**. The first launch asks «Allow notifications?». Debug builds register as **sandbox**; a Release build run straight from Xcode on a device would say `production` while its token is a development one: Apple then answers `BadDeviceToken` (use Debug for sandbox tests, TestFlight for production).

## 5. Test with a sandbox push

1. Run the app from Xcode on a real iPhone (the simulator cannot receive APNs pushes), sign in / pair as usual, accept notifications. The app registers by itself.
2. Check the server has it:
   ```sh
   curl -s -H "Authorization: Bearer $TOKEN" https://<your-server>/v1/app/push/apns/register
   # "environment": "sandbox", "app": "chat", ...
   ```
3. Send a test (put the app in the background first):
   ```sh
   curl -s -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{}' \
        https://<your-server>/v1/app/push/apns/test
   # {"ok": true, "sent": 1, ...}
   ```
   «Notifications are working» should appear. `"sent": 0` and `"error"`: see §7.
4. A real one: ask ERI a long task and leave the app; or trigger an approval and check Approve / Deny on the lock screen.

## 6. TestFlight and production

- A build from **TestFlight or the App Store** is signed for production: its tokens only work against `api.push.apple.com`. The apps register as `production` by themselves (Release configuration); the server picks Apple's host per device from what the app said, so **there is nothing to change on the server**: the same key and variables serve both.
- A sandbox token sent to production (or the reverse) is refused by Apple as `BadDeviceToken` and removed; the app registers again at its next launch with the right environment.
- Archive from Xcode (*Product → Archive → Distribute → App Store Connect*), once per app. Each of the four is its own record in App Store Connect.
- Do not rotate the key casually: revoking it in the portal stops all pushes at once. To change it, create a second key, point `APNS_KEY_FILE` / `APNS_KEY_ID` at it, restart, then revoke the old one.

## 7. If something does not arrive

| Symptom | Likely cause |
|---|---|
| `POST /register` answers 501 | variables not set or key unreadable: `GET /config` says why |
| `"error": "apns rejected the provider credentials"` | wrong `APNS_KEY_ID` / `APNS_TEAM_ID`, or the key was not created with the APNs service ticked, or it was revoked (the server log has Apple's reason) |
| `"error": "token gone"` and the device disappears from the list | token for the other environment, app deleted, or push permission removed: open the app once |
| `"error": "TopicDisallowed"` | the key does not cover that bundle id: it must belong to the same team as the app |
| the test arrives, real ones do not | the person's category preference is *WhatsApp only* (Settings → Notifications), or the notification belongs to another app (Task link → ERI Task) |
| arrives, but the text is generic | work-space notifications are always generic, and so is a device that did not register with `preview: true` (the default since 2026-12; no screen in the apps sets it yet, so every device gets the generic text until one does). With the opt-in the title and a short body travel, as on Android; hide them on the lock screen with iOS *Settings → Notifications → Show Previews* |
| no buttons on an approval | iOS shows them only after a long press / pull-down on the notification |

## Background pushes (SPEC 792)

The apps declare `UIBackgroundModes: remote-notification` in their `Info.plist`. It is a plist key, not a capability or entitlement: nothing to enable in the Apple portal. iOS delivers these silent pushes (dismiss of a notification read elsewhere, delivery confirmation) on a best-effort basis: they are throttled, and dropped after the app is force-quit or with Background App Refresh off. When an app becomes active it reconciles with the server anyway.
