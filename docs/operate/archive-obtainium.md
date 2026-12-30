# Installing ERI Archive via Obtainium

ERI Archive is the Android file manager with ERI Files built in. It is not on any app store: it is
installed from its GitHub release with [Obtainium](https://obtainium.imranr.dev/), like the other ERI
apps (the general recipe, with the filters of every app, is [docs/guide/obtainium.md](../guide/obtainium.md)).

## What you get

| Item | Value |
|---|---|
| Release tag | `archive-v<version>` (the first one is `archive-v0.1.0`) |
| Release title | `ERI Archive <version>` |
| APK | `eri-archive-<version>.apk`, signed with the same release key as the other ERI apps |
| Also attached | `mapping-eri-archive-<version>.txt` (R8 mapping, for stack traces) and `SHA256SUMS` |
| Package name | `io.github.enricof64.eri.archive` |

Releases start as **pre-releases** (channel `dev`). Obtainium skips pre-releases unless you ask for them.

## Steps

1. In Obtainium choose **Add app** and paste the repository address.
2. Open **Additional options** and set:
   - **Filter links by regex** (older builds: Filter APKs by regular expression): `^eri-archive-`
   - **Include prereleases**: ON (needed until a stable release exists; turn it OFF afterwards)
   - **Fallback to older releases**: ON
   - **Version trim regex** (Extract version from the release): `\d+\.\d+\.\d+`
3. Add it and install. Obtainium then offers every new `archive-v...` release as an update.

Verify a download if you wish: `sha256sum -c --ignore-missing SHA256SUMS` next to the APK.

## Permissions, and why

- **All-files access** (`MANAGE_EXTERNAL_STORAGE`). A file manager has to list and open any folder of the
  phone. Android only grants this on a system settings page; the app first explains why, in plain words,
  and you choose. If you decline, the app still opens and lets you add folders one by one. It has no
  Google Play listing, so the store policy declaration does not apply.
- **Network** (`INTERNET`, `ACCESS_NETWORK_STATE`). Only to talk to the ERI Files server you point it at.
- **Background work** (`WAKE_LOCK`, `RECEIVE_BOOT_COMPLETED`, added by the Android WorkManager library). Used only so that a folder you paired can sync on its schedule; with no paired folder the job does nothing.
- **No notification permission.** The app does not post notifications.

## What leaves the phone

No automatic upload until you **pair a folder** with an ERI Files server (home screen, folder sync). Browsing
the phone is local; signing in and browsing the ERI Files place do contact the server you chose. Sync runs only for the folder you paired, under your rules (Wi-Fi only, charging only),
and stops when you remove it or sign out.
