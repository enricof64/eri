# ERI apps

The client apps: Android, desktop and iOS. Moved out of the README.

## Apps

One Gradle build, Kotlin Multiplatform with an Android target and, for the
shared core and the first app, an iOS target, several apps on a shared core —
[`apps/brain-android/`](./brain-android/README.md):

| App | What it is |
|---|---|
| **ERI Brain** | The hub: the full app (Today view, profiles, QR pairing), able to share its profile with the other apps (*Use the ERI Brain profile*, protected by the signature), plus the **Assist**: a voice pill over the current app, opened with the side key as the device's digital assistant, with phone tools (timers, calls, messages, navigation…), screen and camera context on request, and an experimental fully offline mode (on-device model and voice) |
| **ERI Chat** | Chat by projects over the server history: agents gallery, streaming, branches, attachments, voice, Deep Search, artifacts, citations, ERI Code sessions, offline queue, and **Android Auto** (a voice call with ERI; the only ERI app in the car) |
| **ERI Note** | Offline-first notes on each person's Nextcloud Notes |
| **ERI Task** | Tasks on CalDAV through the server's task API |
| **ERI Message** | Messaging on your own Matrix server |
| **ERI Telefono** | A secondary dialer with a call plan, a Brain card for the contact and experimental call recording (released as `phone-v1.1.N`) |

Every app can pair with your server and run on its own: ERI Brain is not required (the *Use the ERI Brain profile* button only saves you pasting the token again). A seventh module, **ERI Auto** (`app-auto`), is a small Android Auto companion meant for Google Play: it is not part of the GitHub releases.

CI builds each app on every change that touches it and produces a versioned,
consistently signed **debug APK**. Each app version tag (`<app>-v*`, for example `chat-v1.1.24`) also builds the
app in **release** (R8, signed with the project's release key) and attaches
them to a [GitHub Release](https://github.com/enricof64/eri/releases). ERI Chat and ERI Brain
are used daily on a real Android phone; the satellite apps (Note, Task, Message, Telefono) and other hardware are less proven, and
many parts were run on an emulator only. The
[testing status](./brain-android/docs/testing-status.md) has an honest *compiles / tested / run* table.

### The `eri` command line

The terminal client (QuERI) lives in [`apps/eri-cli/`](./eri-cli/): a TypeScript workspace with the `eri` CLI (`cli/`) and the ERI layer on the Pi agent engine that ERI Code shares (`core/`). It is not part of the Gradle build; see [`apps/eri-cli/cli/README.md`](./eri-cli/cli/README.md) and [Publishing a release of the eri CLI](../docs/operate/publish-eri-cli.md).

### Install the apps

There is no store listing yet. Install and update the apps from GitHub
Releases with [Obtainium](https://github.com/ImranR98/Obtainium):

1. In Obtainium, *Add app* → URL `https://github.com/enricof64/eri`.
2. Open the app's additional options and set **three things** (exact labels and the reasons: [docs/guide/obtainium.md](../docs/guide/obtainium.md)):
   - *Filter links by regex*: `^eri-brain-` (ERI Brain), `^eri-chat-`,
     `^eri-note-`, `^eri-task-`, `^eri-messaggi-` or `^eri-phone-`.
   - *Fallback to older releases*: **on**. Each app has its own release, so the newest
     release of the repository is often another app's.
   - *Version regex*: `\d+\.\d+\.\d+`. The release tag is
     `chat-v1.1.21`, the installed version `1.1.21`: the regex makes them equal.
   Leave *Reconcile with installed app* on.
3. Repeat for each app. Obtainium then offers an update for an app only when that app
   has a new release.

Every app has its own Release (tag `chat-v1.1.21`, title *ERI Chat 1.1.21*); it lists the APK's SHA-256 in `SHA256SUMS`, and all the apps carry the
same release certificate. There are two channels, with the same apps and the same key: **stable** (a normal release, what Obtainium follows by default)
and **dev** (a GitHub pre-release: turn on *Include prereleases* in that app's Obtainium entry). The apps need your own ERI server: the first launch
asks for its address (or a QR code from the dashboard).
There is no F-Droid listing.

### Desktop: macOS and Windows

**ERI Chat**, **ERI Brain**, **ERI Note** and **ERI Task** are four native apps (Tauri, Rust, one codebase) around the web
clients your own server already serves — [`apps/eri-desktop/`](./eri-desktop/README.md):

- **ERI Chat**: the chat (ERI Chat and ERI Code, without the control panel) plus a **quick
  chat** window, always on top, opened from anywhere with a global shortcut
  (`Cmd/Ctrl+Shift+Space`), and a tray icon;
- **ERI Brain**: the **full dashboard** with all its tabs, Chat included;
- **ERI Note** and **ERI Task**: the same dashboard opened on the notes or the tasks section;
- they can be installed side by side, each with its own server address and session;
- **sign-in through the system browser**, so passkeys work (they do not inside an
  embedded web view); the app receives the session through a one-shot local
  hand-off.

There is no chat code in the app: it loads the pages the server serves, so a
server update is an app update, and the server address is asked at first run.
Installers (`.dmg`, `.msi`) are attached to the `desktop-v*` pre-releases on
[GitHub](https://github.com/enricof64/eri/releases); the builds are **not
signed yet** (macOS: System Settings → Privacy & Security → Open Anyway; Windows:
SmartScreen → Run anyway). The passkey sign-in has been exercised on the server
side but not yet end-to-end on every platform.

### iOS *(internal TestFlight only)*

Four iOS apps (**ERI Brain**, **ERI Chat**, **ERI Note**, **ERI Task**) on the same Kotlin Multiplatform core and Compose
Multiplatform UI as Android, to share as much code as possible. They are distributed only through an **internal TestFlight**
and are **not a daily driver**: there is no App Store release, and what has been run is mostly the simulator, with
internal testing on physical devices just started. ERI Message and ERI Telefono have no iOS app. Push notifications over APNs are written
(setup in [`docs/operate/apns-setup.md`](../docs/operate/apns-setup.md); design in
[`docs/design/2026-11-15-ios-push-and-background-sync.md`](../docs/design/2026-11-15-ios-push-and-background-sync.md))
but not proven end to end. Build and upload steps: [`docs/dev/testflight.md`](../docs/dev/testflight.md).
