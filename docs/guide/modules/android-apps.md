# Android apps

Italiano: [android-apps.it.md](android-apps.it.md)

| App | What it is |
|---|---|
| **ERI Brain** | The full app, plus the **Assist** voice pill over the current app, with phone tools |
| **ERI Chat** | Chat by projects over the server history, with streaming, attachments and voice |
| **ERI Note** | Offline-first notes on your Nextcloud Notes |
| **ERI Task** | Tasks on CalDAV through the server's task API, offline-first |

Source and the honest status table (what was compiled, tested, and run): [`apps/brain-android/README.md`](../../../apps/brain-android/README.md) (Italian).

## Where to get the APKs

- There is no store listing. CI builds a versioned **debug** APK per app (`<app>-<version>-debug.apk`) and keeps it
  as a build artifact for 3 days (`.github/workflows/_android-app.yml`). Release signing is not in place yet.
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

The code is valid for 5 minutes and works only once. The device token lasts up to 365 days. The apps can also
sign in with a provider, if the server has one: see [OIDC](oidc.md).

## Notifications

ERI Brain, ERI Chat and ERI Task receive push notifications through **UnifiedPush**. The distributor tested
in the apps README is **ntfy**. Install a UnifiedPush distributor on the phone first.

## Limits

- Debug builds only, until release signing exists.
- Many parts were run only on an emulator, against a fake server. The apps README table lists what is
  unproven on a real phone (for example phone tools and camera features).
