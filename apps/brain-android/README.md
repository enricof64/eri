# apps/brain-android: ERI Brain (with the Assist), ERI Chat, ERI Note, ERI Task, ERI Message, ERI Telefono

One Gradle build, **several apps on a common core** (Kotlin Multiplatform
libraries under `core/`, the apps do not depend on one another). Contract with the
server: [`docs/brain-assist/SPEC.md`](../../docs/brain-assist/SPEC.md).

## Apps

| App | Module | In one line |
|---|---|---|
| **ERI Brain** | `androidApp` | The hub: the complete app (launcher, Today view), the **Assist** (the panel that rises over the current app with the side key, SPEC §0) and the profile the other apps can reuse |
| **ERI Chat** | `app-chat` | Chat by projects on the server's history (SPEC §16), agents, ERI Code sessions; the only ERI in Android Auto (SPEC §179) |
| **ERI Note** | `app-notes` | Offline-first notes on the user's Nextcloud Notes or ERI's own notes store (SPEC §24) |
| **ERI Task** | `app-tasks` | Offline-first tasks behind brain-assist's `TaskBackend`: CalDAV on your Nextcloud by default (SPEC §36) |
| **ERI Telefono** | `app-phone` | Released as `phone-v1.1.N`: secondary dialer with T9, recents, contacts, WhatsApp "Call with", experimental recording (SPEC §189) |
| **ERI Message** | `app-messaggi` | Client for your own Matrix server (SPEC 530+) |
| **ERI Auto** | `app-auto` | ERI in Android Auto only, a small companion app meant for Google Play (not in the GitHub releases): microphone, calls and contacts, no SMS (SPEC §901) |
| iOS entry points | `app-ios-{brain,chat,note,task}` | iOS shells over the same KMP modules (internal TestFlight only; they are not built on Linux, only compiled to klib) |

Shared libraries live in `core/` (`model`, `network`, `assist`, `designsystem`,
`onboarding`, `push`, `sync`, `today`, `phone`, `brainshell`, `messaggi`, plus `chatui`, `finance`, `kanban`, `notes`, `store`, `tasks`, `wiki`): see
[docs/architecture.md](docs/architecture.md) for the dependency graph and the module table.

## How to build

```bash
cd apps/brain-android
./gradlew :core:model:testDebugUnitTest :core:network:testDebugUnitTest :core:assist:testDebugUnitTest
./gradlew :androidApp:lintDebug :app-chat:lintDebug :app-notes:lintDebug
./gradlew :androidApp:assembleDebug :app-chat:assembleDebug :app-notes:assembleDebug
```

CI, the server-side Docker recipe, emulator tips, signing keys and third-party
libraries: [docs/build-and-ci.md](docs/build-and-ci.md).

## How to install

- Signed APKs are published in the **GitHub releases** of `enricof64/eri`: one release per app, tag `<app>-vX.Y.Z` (for example `chat-v1.1.24`, apps `brain`, `chat`, `note`, `task`, `phone`, `messaggi`).
- Point **Obtainium** at the repository to install and update the apps in place
  (they share one signing key; per-app settings in [docs/guide/obtainium.md](../../docs/guide/obtainium.md)). You get **stable** releases by default; to try **dev** builds
  (GitHub pre-releases, same app and key) turn on *Include prereleases* in that app's Obtainium entry.
  Debug APKs from CI come from the workflow artifacts.
- Assist role on the phone: Settings, Apps, Default apps, **Digital assistant**, ERI Brain.
- Android Auto needs a Play-origin install: see [docs/android-auto.md](docs/android-auto.md).

## Status, honestly

"Compiles" (CI green), "tested" (automated tests green) and "run" (actually run, with
evidence) are three different things. Most of the core, the Assist, the voice session,
ERI Chat, ERI Note and ERI Task compile, have unit tests and were run on an Android 35
emulator against a fake server. ERI Chat and ERI Brain are also used daily on a real
Android phone against a real server; the satellite apps (Note, Task, Message, Telefono)
and other hardware are less proven. Not yet shown by a recorded run: the P2 "Hands" device
tools and the P3 "Eyes" paths; Gemma 4 on the phone was never run (only a
small test model); Android Auto needs trying in a real car or the DHU. The full table
and what running found that compiling did not see: [docs/testing-status.md](docs/testing-status.md).

## Details

- [docs/testing-status.md](docs/testing-status.md): the honest compiles / tested / run table and the bugs found by running.
- [docs/architecture.md](docs/architecture.md): module graph and table, rules, profile sharing between apps, layout, design choices.
- [docs/build-and-ci.md](docs/build-and-ci.md): CI workflows, building on the server, emulator, signing and release keys, third-party libraries.
- [docs/eri-chat.md](docs/eri-chat.md): ERI Chat internals, share sheet and widgets, offline mode (SPEC §16.9).
- [docs/eri-note-and-task.md](docs/eri-note-and-task.md): ERI Note and ERI Task: stores, sync, conflict rules, UI, settings.
- [docs/assist-features.md](docs/assist-features.md): Eyes (P3), Voice (P1), Local (P4), ERI Agenda, offline wake word.
- [docs/android-auto.md](docs/android-auto.md): ERI Chat in the car, the call with the orb, phone tools, shortcuts, installation origin.
