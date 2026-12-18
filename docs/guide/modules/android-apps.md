# Android apps

| App | What it is |
|---|---|
| **ERI Brain** | The full app, plus the **Assist** voice pill over the current app, with phone tools |
| **ERI Chat** | Chat by projects over the server history, with streaming, attachments and voice |
| **ERI Note** | Offline-first notes on your Nextcloud Notes |
| **ERI Task** | Tasks on CalDAV through the server's task API, offline-first |

Source and the honest status table (what was compiled, tested, and run): [`apps/brain-android/docs/testing-status.md`](../../../apps/brain-android/docs/testing-status.md) (Italian).

## Where to get the APKs

- There is no store listing. Each app has its own [GitHub Release](https://github.com/enricof64/eri/releases)
  (tags `<app>-v1.1.N`, for example `chat-v1.1.24`) with a signed release APK and `SHA256SUMS`. CI also builds a
  versioned **debug** APK per app and keeps it as a build artifact for 3 days (`.github/workflows/_android-app.yml`).
- Step by step: [Install with Obtainium](../obtainium.md).
- Two channels, same app and signing key: **stable** (the default for everyone following the releases) and **dev**
  (a GitHub pre-release, only for people who ask). In Obtainium, turn on *Include prereleases* in an app's entry to
  get dev builds. The owner promotes a dev release with `gh workflow run android-promote.yml -f app=chat -f version=1.1.25`.
  Releases published so far are stable.
- A server can host the APKs for you. Obtainium matches the file names (see the apps README).
- If you do not have an APK from your server, **build from source**: see [`docs/dev/android.md`](../../dev/android.md).

## Install and update

- Use [Obtainium](https://github.com/ImranR98/Obtainium) to update from your own server.
- All ERI apps share one signing key. A build signed with another key cannot update the installed ones
  (`INSTALL_FAILED_UPDATE_INCOMPATIBLE`). Do not mix APKs from different builds.

## Pair the app with your server

1. In the dashboard, open **Impostazioni → «Collega l'app»** and create the pairing. It shows a QR code.
2. In the app, scan the QR. In ERI Chat or ERI Note, use **Cambia token** and choose the QR, or paste the text.
3. The app sends the one-time code to brain-assist (`POST /v1/app/pair`), which exchanges it for your device token.

**Pair once, reuse everywhere.** Every app can pair on its own and works without the others. If ERI Brain is
installed and paired, another ERI app (Chat, Note...) can take its profile instead: in the app, use
**Use the ERI Brain profile**. Only apps signed with the same key can ask, and ERI Brain shows a dialog naming the
app each time before it shares the server and the token.

The code is valid for 5 minutes and works only once. The device token lasts up to 365 days. The apps can also
sign in with a provider, if the server has one: see [OIDC](oidc.md).

## Notifications

ERI Brain, ERI Chat and ERI Task receive push notifications through **UnifiedPush**. The distributor tested
in the apps README is **ntfy**. Install a UnifiedPush distributor on the phone first.

## Limits

- Many parts were run only on an emulator, against a fake server. The apps README table lists what is
  unproven on a real phone (for example phone tools and camera features).
