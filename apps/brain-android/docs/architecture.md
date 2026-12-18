# Architecture, layout and design choices

Back to the [README](../README.md).

## Architecture

Build dependency graph (one arrow = "uses"; no cycles; the apps
do not depend on one another, at runtime they talk only via intents):

```
androidApp (ERI Brain)    ──► core:assist, core:onboarding, core:designsystem, core:push
app-chat   (ERI Chat)     ──► core:assist, core:onboarding, core:designsystem, core:network, core:push
app-notes  (ERI Note)     ──► core:assist, core:onboarding, core:designsystem, core:network, core:push, core:sync
app-tasks  (ERI Task)     ──► core:onboarding, core:designsystem, core:network, core:push, core:sync
app-phone  (ERI Telefono) ──► core:onboarding, core:designsystem, core:network, core:phone
app-messaggi (ERI Message) ──► core:messaggi, core:onboarding, core:designsystem, core:network, core:store, core:push

app-ios-brain  (iOS)     ──► core:brainshell (ERI Brain on iOS, SPEC §230; nothing of it is built on Linux)
core:brainshell   (KMP)     ──► core:today, core:onboarding, core:chatui, core:designsystem, core:network
core:today        (KMP)     ──► core:network, core:designsystem
core:phone        (KMP)     ──► core:model, core:designsystem   (+ kotlinx-datetime)
core:onboarding   (Android) ──► core:network, core:designsystem
core:push         (Android) ──► core:network          (+ UnifiedPush connector)
core:sync         (Android) ──► core:network          (+ WorkManager)
core:designsystem (Android) ──► core:model            (Markdown parser)
core:assist       (KMP)     ──► core:network, core:model
core:network      (KMP)     ──► core:model
core:model        (KMP)     ──► kotlinx.serialization only
```

| Module | Type | Content |
|---|---|---|
| `core:model` | KMP | REST/WS models (SPEC §1.2/§1.3), `BrainJson`, pure parsers (Today, Markdown, sharing), `KeyValueStorage`/`SecretStorage` interfaces |
| `core:network` | KMP | `BrainApi`, `SectionsApi`, `AssistSocket` (Ktor/OkHttp), `ProfileStore` + on Android `KeystoreSecretStorage`/`PrefsKeyValueStorage`, `brain://` links, `BrainRepository` |
| `core:assist` | KMP | Assist logic: text turn + device_action, voice (P1, P4b), Eyes (P3), local routing (P4), car (ERI Chat, §170/§172), calls (P7), downloads |
| `core:designsystem` | Android | `BrainTheme`, colours/spacing/shapes, components (orb, cards, charts), `MarkdownText` |
| `core:onboarding` | Android | `OnboardingScreen` + `OnboardingViewModel`, QR scan, `humanMessage()`, **profile sharing** (`profileshare/`), "Ask ERI" towards ERI Chat from Note and Task (`family/ChatHandoff`) |
| `core:today` | KMP + Compose | «Oggi» for ERI Brain on iOS (SPEC §230): the day from `GET /v1/agenda/widget`, `TodayController` (load, five-minute staleness, optimistic task tick), the screen, pure rules (`TodayRules`) tested on the JVM. Android's own Today does not use it |
| `core:phone` | KMP + Compose | the platform-free part of ERI Telefono (SPEC §540): the strings (Compose Resources, en + it) and the domain of the dialer (SPEC §541): call model and states, dial plan, T9 search, recents grouping, contact draft/view/diff, in-call motion rules, VoIP rules, brief texts; tested in `commonTest`. No iOS app uses it (iOS has no dialer role / InCallService / call log); the telephony stays in `:app-phone` |
| `core:brainshell` | KMP + Compose | the frame of ERI Brain on iOS: pairing gate (`core:onboarding`), tabs Oggi / ERI (`core:chatui`) / Impostazioni, `ShellRouter` for `brain://` links (pure, tested) |
| `core:messaggi` | KMP + Compose | what ERI Message shares across platforms (SPEC 530+): the 318 strings of its screens in `composeResources` (en, it) (SPEC 530) and the pure part (SPEC 531): chat models, `RoomAccumulator`, the SMS rules, the Matrix DTOs and session; the Matrix client `MatrixApi` / `MatrixSyncEngine` and the cache store (SPEC 532), with a few `expect`s (lock, log, IO dispatcher, Unicode normalisation). All tested in `commonTest`. The view models and the screens move in step by step. No iOS app uses it, and none is planned |
| `core:push` | Android | notifications of all the apps: UnifiedPush registration per profile (`PushRegistrar`, tested on the JVM with fake store/distributor/server; `PushController` = `object …PushManager` of each app), service base (`AppPushService`), channels/permission/`post` (`AppNotifications`), base of "Deny" (`BaseApprovalDenyReceiver`). The apps keep their own subclasses (the manifests name them), the channels and the content of the notifications; preference files and keys stay as before |
| `core:sync` | Android | the common frame of the offline-first sync engines (ERI Note, ERI Task): `SyncLoop` (one sync at a time, debounce that does not interrupt a running sync, shared reachability, `SyncStatus`), the WorkManager worker base and the two unique jobs (`SyncSchedule`, job names unchanged). The engines (what is pushed/pulled, the merges) stay in the apps |
| `androidApp` | app | ERI Brain: UI, Assist (`VoiceInteractionService`), Device Agent, notifications, calls |
| `app-chat` | app | ERI Chat: onboarding (also "Use ERI Brain's profile") + history (`history/`), conversation (`conversation/`), data and offline cache (`data/`), UI (`ui/`) |
| `app-tasks` | app | ERI Task: local SQLite (`data/`), sync + merge (`sync/`), parsers and views (`domain/`), reminders (`reminders/`), Glance widget (`widget/`), UI (`ui/`) |
| `app-phone` | app | ERI Telefono: T9, dial plan, waves, recording (`domain/`, pure and tested), contacts/log/Telecom (`data/`), Shizuku recorder (`recording/`, `src/main/aidl`), UI (`ui/`) |
| `app-notes` | app | ERI Note: local SQLite + FTS (`data/`), sync engine + WorkManager (`sync/`), list/editor/settings (`ui/`), "Ask ERI" (`eri/`) |

Rules:

- **commonMain without platform**: no `android.*`/`java.*` in the KMP modules
  (`PureCommonMainTest` in every module). iOS: targets in
  `build-logic/…/KmpLibraryConventionPlugin.kt`, then the `actual`s of the HTTP
  engine and the Keychain.
- **Packages are `io.github.enricof64.eri.shared.*`** (a name born before the
  split into modules): moving between modules did not change code. Since
  #384 applicationId and package are `io.github.enricof64.eri[.chat|.notes|.tasks|.phone|.messaggi|.auto]`: from here on they must not be changed again.
- **No personal values in the code of the new apps**: default server,
  app and assistant name come from Gradle properties / environment variables
  (`brain.defaultServerUrl`, `brain.chat.appName`,
  `brain.assistantName`, `brain.chat.applicationId`) and, for the assistant's
  name, from the server (`/v1/me` → `assistant_name`).
- **build-logic/**: convention plugins `brain.android.application`,
  `brain.android.library`, `brain.kmp.library`: compileSdk 36, minSdk 31,
  targetSdk 36, Java 17, version from CI, common signing, R8 for release.
  A new module applies one of the three and declares only namespace and dependencies.

### Profile sharing between the apps

ERI Chat, ERI Note, ERI Task, ERI Telefono and ERI Message can use ERI Brain's active profile without
pasting the token again (every app can also pair on its own, with a QR code or a token): tap "Use ERI Brain's profile" → explicit intent
to ERI Brain's package → `ShareProfileActivity`, exported
**only** behind a `signature` permission (only apps signed with our
key have it) → re-checks the caller's signature → **asks the user**
(the dialog names the requesting app; touches are filtered if there is a window
on top) → returns server + token as the *activity result* (only the
caller receives it). ERI Chat verifies the token with `/v1/me` and saves an encrypted
copy with **its own** Keystore key. Explicit consent remains
necessary as long as debug builds exist that trust a key whose file was
public: anyone could sign an APK with it, nobody can tap "Allow" in the
user's place. `LocalBrainService` (offline brain for ERI Chat) has no dialog,
so it is disabled in debug builds (`-Pbrain.debug.localBrain=true` to enable)
and answers only allowlisted packages with our certificate.

## Layout

Three shapes (see `ui/HomeScreen.kt`): **< 600 dp** (outer screen, phone) bottom
bar; **600–900 dp** (inner, portrait) side rail; **≥ 900 dp** (inner,
landscape, 2448×1848) Today and ERI **side by side**. "Today" is a grid of
adaptive columns (340 dp).

## Design choices

- **No EncryptedSharedPreferences**: deprecated; AES-GCM with a key in the
  Keystore is forty lines with no dependencies. Backup disabled (the key
  does not migrate).
- **No Firebase/GMS**, no downloadable fonts (they require GMS).
- Server replies read tolerantly (`ignoreUnknownKeys`, id as number
  or string, bare lists or `{results: […]}`, Today sections that fail
  on their own): the installed app must not break if the server adds a field.
- The risk of a tool declared by the app **wins** if it is higher than
  the one the server sends.
