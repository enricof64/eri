# apps/brain-android: the "ERI Brain" app (formerly Second Brain) + Brain Assist, "ERI Chat", "ERI Note", "ERI Task"

One Gradle build, **several apps on a common core** (see "Architecture" below):

- **ERI Brain** (`androidApp`): the complete app (launcher) and the **Assist**, the
  panel that rises over the current app with the side key (SPEC §0);
- **ERI Chat** (`app-chat`): chat by projects on the server's history
  (SPEC §16), see "ERI Chat" below;
- **ERI Note** (`app-notes`): offline-first notes on the user's Nextcloud Notes
  (SPEC §24), see "ERI Note" below;
- **ERI Task** (`app-tasks`): offline-first tasks, see "ERI Task" below.
- **ERI Telefono** (`app-phone`, prototype P1, not published): secondary dialer with T9, recents, contacts, per-contact WhatsApp "Call with", Brain card, experimental recording via Shizuku, SPEC brain-assist §189.

Android Auto: **ERI Chat** only (SPEC §179); ERI Brain does not appear in the car.
Contract with the server: [`docs/brain-assist/SPEC.md`](../../docs/brain-assist/SPEC.md).

## Actual status: read this before the rest

Three words, three different things: **compiles** (CI green), **tested** (automated
tests green), **run** (actually run, with evidence).

| Part | Compiles | Tested | Run |
|---|---|---|---|
| `core:model`: REST (§1.2) and WS (§1.3) models | ✅ | ✅ 57 unit tests | — |
| `core:network`: `BrainApi` (Ktor/OkHttp) | ✅ | ✅ with `MockEngine` | ✅ emulator → fake server |
| `core:network`: profiles + token in `SecretStorage` | ✅ | ✅ | ✅ emulator |
| `core:assist`: `AssistTextSession` (device_action loop) | ✅ | ✅ | ✅ emulator: `set_timer` → `action_result` → reply |
| `core:network`: `AssistSocket` (WebSocket, P1) | ✅ | ✅ encoding + `AssistVoiceSession` with fake transport | ✅ emulator → development `brain-assist` |
| Onboarding / token login | ✅ | — | ✅ emulator |
| Profile switch (sheet) | ✅ | — | ⚠️ not tried by hand |
| **Today** screen (`/v1/app/today`) | ✅ | parser ✅ | ✅ emulator, phone and 2448×1848 |
| **ERI** chat (`/v1/assist`, with timings) | ✅ | — | ✅ emulator |
| Encrypted tokens (AES-GCM, Android Keystore) | ✅ | — | ✅ emulator (saves and reads back) |
| `set_timer` / `set_alarm` / `open_app` | ✅ | common logic ✅ | `set_timer` ✅ (real timer in the Clock); the other two no |
| **Digital assistant** role + overlay panel | ✅ | — | ✅ emulator: role accepted, panel opened with the ASSIST key, text turn succeeded |
| Token QR scan (ZXing) + `brain://add-profile` deep link | ✅ | parser ✅ (11 tests) | ✅ emulator: deep link → verified profile; scanner opened with the CAMERA permission asked on tap. Reading a real QR: only on the phone |
| UnifiedPush notifications (ntfy distributor) | ✅ | payload/channels/API ✅ (4 tests) | ✅ emulator + ntfy 1.25.2: endpoint registered, encrypted notification received and decrypted, tap → ERI, profile removal → DELETE on the server |
| `brain://` deep link (Today, ERI, profiles; the rest → Today) | ✅ | ✅ | ✅ emulator |
| Profiles: rename, removal that turns notifications off | ✅ | — | removal ✅ emulator; rename not tried by hand |
| ERI Chat + ERI Note: "Account / Profile" (name, server, token prefix, status), "Change token" (paste/QR/ERI Brain, verified with `/v1/me`, the old one stays if it fails or belongs to another user), "Sign out" (token deleted from the Keystore; Note: unsynced changes → sync first / keep them on the phone / delete them explicitly; Chat: offline queue shown before clearing the cache), "Invalid or revoked token" banner on any 401 (`SessionWatch` in the HTTP client) | ✅ | ✅ `AccountTest` (20), `KeptNotesTest` | ✅ emulator with fake server: revocation → banner → token change; Note logout with an unsynced note kept and re-adopted; Chat logout |
| Real-time voice (WS, Silero VAD, AudioTrack, barge-in) | ✅ | ✅ 11 tests | ✅ emulator with a WAV in place of the microphone |
| Pill-shaped Assist, glass, edge glow | ✅ | — | ✅ emulator; test phone ❌ |
| P2 "Hands": `contacts_search`, `send_sms`, `call`, `calendar_events`, `calendar_create`, `navigate`, `media_control`, `set_volume`, `dnd`, `flashlight`, `read_notifications` (SPEC §1.6.1) | ✅ | common logic ✅ (`PhoneToolsTest` + 2 in `VoiceSessionTest`) | ❌ never run |
| P2: permissions at first use ("Allow" chip → `DevicePermissionActivity`), editable SMS text, "home"/"work" places | ✅ | — | ❌ |
| P3 "Eyes": screen text in the `context`, screenshot only with "Look" or a phrase ("what do you see here?", it/fr/en) | ✅ | ✅ `LookIntent`, `VisionPolicy`, voice session (turn redone) | ❌ |
| P3: excluded apps (banks, password managers, FLAG_SECURE), Profiles → Screen privacy | ✅ | ✅ filter and store | ❌ |
| P3: photos from the gallery (Photo Picker) and shooting, in the pill and in the chat, with thumbnails | ✅ | ✅ multipart REST, JPEG sizes | ❌ |
| P3: turn-based video call (CameraX, frame at end of speech) | ✅ | ✅ `screenshot` → `audio_end` order | ❌ |
| P4 "Local": level-0 rules (timer, alarm, torch, volume, music, apps, home/work, DND; it/fr/en) | ✅ | ✅ `LocalRulesTest` (100+ phrases, negatives included) | emulator via `LocalTestReceiver` |
| P4: `TierRouter` 0-3, offline queue, hooks in voice/chat, `timings.tier` + L0-L3 pill | ✅ | ✅ `TierRouterTest`, `LocalVoiceSessionTest` | ❌ UI not tried by hand |
| P4: LiteRT-LM local model (Gemma 4 E2B/E4B), "Model on the phone" card, download with resume + SHA-256 | ✅ | ✅ `ModelFilesTest` (fakes) | partial: LiteRT-LM on emulator with a small test model; Gemma 4 never run |
| P4b offline voice: Parakeet STT, Piper TTS it/fr/en + system, automatic/private mode, mid-turn server fallback | ✅ | ✅ 3 test files (phrases, language, rule, unloading, local transport) | ✅ emulator with WAV; test phone ❌ |
| P4b wake word ("Hey ERI" or "Ehi ERI", KWS, `microphone` service, off by default) | ✅ | — | ✅ emulator with WAV; real microphone and battery ❌ |
| P4b model downloads (Profiles → Offline voice) | ✅ | ✅ resume/SHA/space/Wi-Fi with fakes | ✅ emulator: 2 packages from GitHub |
| ERI Chat: panel (categories, projects, pinned, search, archive, mine/shared), WS streaming with `client: "chat"`, Markdown (code/tables/links), branches ‹ 2/3 ›, edit, regenerate, "Reason", attachments, voice, read-only offline, `brain://chat/<id>` | ✅ | ✅ 29 tests (view model, reducer, paging) + `HistoryApiTest`, `HistoryModelsTest` | ✅ emulator, phone and 2176×1812, against the development `brain-assist` (main + `model` on the WS) with fake data |
| "Continue in ERI Chat" from the pill (and action on reply notifications): Assist turns promoted into a real chat, validated `brain://chat/<id>` link, unlock if locked, download page from the server if ERI Chat is missing | ✅ | ✅ `ChatLinkTest`, `ChatContinuationTest`, `VoiceSessionTest`, `ConversationViewModelTest` | ✅ emulator against development `brain-assist`: warm and cold start, phone locked with PIN, missing app; notification action not tried |
| ERI Chat **Deep Search** (SPEC §29.1): on/off chip in the composer, applies to the next message (`mode: "deep_research"` on the WS), turns off after sending; message marked "Deep Search" | ✅ | ✅ `ConversationViewModelTest`, `ConversationReducerTest`, server `test_deep_research.py` | ❌ not tried by hand |
| ERI Chat **live** (SPEC §153): results of background jobs and the continuation turn shown in the open chat (`conversation_updated` + check of `…/turn` while `bg_pending > 0`), "Background work finished" as a chip, "what ERI is doing" row with a running timer, collapsed steps "N steps · 2m 10s", Brain source opened from the step/citation | ✅ | ✅ `ChatLiveTest`, server `test_chat_live.py` | ❌ not tried by hand |
| ERI Chat "Code": new Claude Code-style session (SPEC §28.5): project from the catalogue (GitHub/Forgejo/graph badge) → source (local, updated from the forge, clone, new) → empty session with "Environment ready", first message written inside; collapsed settings | ✅ | ✅ `CodeViewModelTest`, server `test_code.py`, runner `test_sessions.py` | ❌ not tried by hand |
| ERI Chat **offline** (SPEC §16.9): local model and brain cache lent by ERI Brain (`LocalBrainService`, `signature` permission), offline turn queue synced on return online (`POST …/offline-turns`) | ✅ | ✅ `OfflineChatTest`, `LocalBrainTest`, `ServerReachabilityTest`, `LocalBrainManifestTest`, server `test_history_offline.py` | ✅ emulator with a small test model (Qwen3 0.6B `.litertlm`) and a fake cache; Gemma 4 E2B never run |
| P6 "ERI in the car" in ERI Brain: **removed on 2026-11-08** (SPEC §179), Android Auto only in ERI Chat; the common pieces stay in `core:assist` (car microphone, voice confirmation, navigation on the car) | — | ✅ pure parts (`CarModeTest`) | — |
| §170 ERI Chat in the car: voice call with orb v2 (PaneTemplate, car microphone and speakers, turn-based, "stop" closes, voice approvals) | ✅ | ✅ pure parts (`CarCallTest`: orb states, turns, greeting, fake microphone) | ❌ no DHU here; to be tried in the car |
| §183 ERI Chat in the car: secondary shortcuts "Take me home"/"Music"/"Read my messages", installation origin check | ✅ | ✅ `CarExtrasTest` | ❌ to be tried in the car |
| §172 ERI Chat in the car does things on the phone: hands-free calls (ERI paused during the call), SMS, "read me my messages", navigation on the car screen, music, volume, timer, contacts, calendar; voice confirmation; "ERI in the car" page for permissions | ✅ | ✅ `CarPhoneToolsTest` (order, confirmations, permissions, pause during call) + 3 in `VoiceSessionTest` | ❌ no DHU here; to be tried in the car (steps below) |

**"Run" means Android 35 emulator + fake server** (fixed replies,
same shape as the real server read from its code), on 2026-10-06. It has **not**
yet been run on the test phone nor against the real `brain-assist`:
a test `sbmcp_*` token is needed.

### What running found, that compiling did not see

1. **Lint**: `queryIntentActivities(…, ResolveInfoFlags)` exists only from API 33,
   minSdk is 31 → crash on Android 12. Lint now runs in CI and blocks.
2. **Cleartext http blocked**: with targetSdk ≥ 28 Android refuses `http://`;
   the development server on the LAN (`http://192.0.2.10:8790`) would never have
   answered. Allowed **only in the debug build** (`src/debug/AndroidManifest.xml`).
3. **Debug signature different at every build**: each container/runner generated
   its own key → `INSTALL_FAILED_UPDATE_INCOMPATIBLE` on update (Obtainium
   could not have updated). Now the key is fixed: it lives in the CI secret `BRAIN_DEBUG_KEYSTORE_B64` (see "Signing"), no longer in the repo.
4. Send from a physical keyboard that inserted a newline instead of sending; "events
   today" count that included tomorrow's whole day; status-bar icons
   invisible on a phone with a light theme; Assist panel doubled
   by the keyboard (`imePadding` counted twice).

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
  #384 applicationId and package are `io.github.enricof64.eri[.chat|.notes|.tasks]`: from here on they must not be changed again.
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

ERI Chat, ERI Note and ERI Task can use ERI Brain's active profile without
pasting the token again: tap "Use ERI Brain's profile" → explicit intent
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

### Signing

All the apps are signed with **the same key** (in-place updates +
profile sharing). Search order (build-logic):
`BRAIN_KEYSTORE_PATH` (+ `BRAIN_KEYSTORE_PASSWORD`, `BRAIN_KEY_ALIAS`,
`BRAIN_KEY_PASSWORD`; in CI from the secret `BRAIN_DEBUG_KEYSTORE_B64`) →
AGP's per-machine debug key (there is NO keystore in the repo any more: the old one was public, see `SECURITY.md` "Key history") (forks, contributors: those APKs do not update
the published ones). **Never rotate the key**: Android would refuse
updates of installed apps.

The **release** (R8, no `.debug`) has **its own** key, separate from the debug one
and never in the repo: `BRAIN_RELEASE_KEYSTORE_PATH` +
`BRAIN_RELEASE_KEYSTORE_PASSWORD` + `BRAIN_RELEASE_KEY_ALIAS`
(+ `BRAIN_RELEASE_KEY_PASSWORD`). Without them, the release APK comes out unsigned.
With `-Pbrain.release.signWithDebugKey=true` it comes out signed with the debug
key: only to try it on a phone, never to publish. Commands and signature
verification: `docs/dev/android.md`, "Release build (signed)".

## ERI Chat

Contract: SPEC §16 (history) + §13.1 (files in the turn). Pure logic, tested
without Android: `ConversationReducer` / `ConversationViewModel`
(WS turns always with `hello.client = "chat"` and `conversation_id`; the new chat
is created at the first message, also inside a project; edit =
`parent_id` of the message, `root` for the first), `HistoryViewModel` /
`HistoryPaging` (`next_before` pagination, filter by category also on servers
that ignore `category=`). Models and API in `core:model/history` and
`core:network/HistoryApi`; the chat's Markdown in `core:designsystem/ChatMarkdown`.
Assistant name from `/v1/me` (`assistant_name`) or `brain.assistantName`;
"Reason" model from `brain.chat.reasoningModel` (default `eri-high`,
it must be in the server's `models_allowed`). Under 600 dp the panel is a
drawer, from 600 dp two side-by-side panes. Without a network: latest lists and
opened conversations from a local copy, read-only.

### Share with ERI and widgets (ERI Chat)

- **Share sheet** (`share/ShareActivity`): target of
  `ACTION_SEND` / `SEND_MULTIPLE` (text, link, images, PDF, audio, files).
  Intent reading with `ShareParser` from `core:model` (the same as Second
  Brain), pure choices in `share/ShareRouting.kt` (tested in
  `ShareRoutingTest`): "Ask ERI" or an agent (first those the
  content suggests: recipe/reel → chef, receipt → finance, report →
  health, then the recent ones) open a new chat with the files attached (copied to
  `cache/shared/`, the URI permission ends with the sheet) and the phrase: with a
  phrase it starts at once, without one it stays in the composer. "Save to ERI Brain" /
  "Add as a task": text and links go to `/v1/app/memories` and
  `/v1/app/tasks`; with files they become a multipart Assist turn. Several profiles:
  you choose in the sheet.
- **Direct Share and shortcuts**: the active profile's recent agents
  (`share/AgentShortcuts`, at most 4) are dynamic shortcuts
  (long press on the icon) and targets in the system sheet
  (`res/xml/shortcuts.xml`); the id carries profile and agent.
- **Widgets** (Jetpack Glance, Material You colours, 2x1 → 4x2):
  "ERI quick": microphone (the Assist pill of ERI Brain via
  `assist.AssistLaunchActivity`, signature permission; without ERI Brain ERI Chat's
  voice), "Ask ERI…" (new chat with the keyboard open: a widget
  cannot host text fields) and three recent agents. "Today": next appointments,
  overdue or today's tasks (`/v1/app/today`) and tonight's dinner
  (`/v1/agenda/tonight`), from the cache immediately and refreshed every 30 minutes or with the
  button; data in `widget/WidgetData.kt` (tested in `WidgetDataTest`).

## ERI Note

Offline-first notes (SPEC §24). The notes live in the user's **Nextcloud Notes**
(the `Notes/` folder, already in the ERI RAG via mem0-ingest) **or, without Nextcloud, in ERI's own
notes store** (SPEC §243/§246, `notes_backend` internal/nextcloud); the app
talks only to `brain-assist` (`/v1/notes`), never to Nextcloud.

- **Local database = source of truth for the UI**: framework SQLite + FTS4
  (`data/SqliteNoteStore.kt`). No Room/SQLDelight: the repo had no persistence
  library, this is one table + an FTS index, and the sync logic only sees the
  `NoteStore` interface (JVM-tested with `InMemoryNoteStore`).
- **Autosave**: every keystroke is on screen at once and on disk 600 ms later
  (`dirty`, `rev`+1). Indicator: «Salvataggio…» → «Salvata · in attesa di sync»
  → «Sincronizzata».
- **Sync** (`sync/SyncEngine.kt`): push dirty notes (`POST`; `PUT` with
  `If-Match`), then pull incrementally (`prune_before` + `If-None-Match`, 304 =
  nothing). Triggers: an edit (2 s debounce), app foreground, network back (the
  shared `ServerReachability` rule of `core:network`), WorkManager (one-shot
  with a network constraint after an edit, plus hourly).
- **Never lose text**: 412 → the server version wins in place, the phone's text
  becomes «<title> (conflitto <date>)» with a badge, pushed too. Deleted offline
  = tombstone sent later, unless the note changed elsewhere (then it comes back).
  Edited here but deleted there = created again.
- UI (redesign v1, `core/designsystem`): list grouped by period with local
  search, folders (categories, «Nuova cartella») and favorites in the drawer;
  editor with a title field and a block body (paragraphs with light Markdown
  styling, real checklist rows, inline images — `ui/NoteDoc.kt`, pure and
  JVM-tested), a format pill (bold, bullet list, checkbox, image, dictation with
  the server's STT, online only) and the 44 dp orb: «Chiedi a ERI» reads the
  note and offers Riassumi / Crea task / Salva in memoria (`eri/NoteEri.kt`,
  SPEC §24.5); images stored next to the note on Nextcloud (SPEC §24.6);
  Markdown preview in the menu; share and share-in (`text/plain` → new note);
  two panes from 600 dp (unfolded foldable); Settings: Sincronizzazione, Tema,
  Dimensione testo, ERI (may it read notes). «Chiedi in ERI Chat» (menu) →
  `brain://chat` + `EXTRA_TEXT`: a new chat with the note in the composer,
  nothing sent for the user; ERI Chat missing → `<server>/app/eri-chat/`.
- Debug build: `NotesGalleryActivity` draws every screen with mock data for
  emulator screenshots (`--es theme dark|light --es screen list|drawer|note|eri|eri-tasks|settings`).
- Settings via Gradle properties: `brain.notes.applicationId`
  (`io.github.enricof64.eri.notes`), `brain.notes.appName` (`ERI Note`),
  `brain.chat.applicationId` / `brain.chat.appName`, `brain.defaultServerUrl`,
  `brain.assistantName`.

## ERI Task

Offline-first tasks (SPEC §36, ADR `docs/adr/0001-eri-task-backbone.md`). The tasks live
in the person's own task store behind brain-assist's `TaskBackend` — **CalDAV VTODO on
their Nextcloud** (the same lists work in Tasks.org/DAVx5 and Apple Reminders) or, as an
optional integration, the person's own Vikunja; the app talks only to `/v1/tasks`.

- **Local database = source of truth for the UI** (`data/SqliteTaskStore.kt`, framework
  SQLite, one JSON row per task, in `no_backup/`); the logic sees `TaskStore`
  (JVM-tested with `InMemoryTaskStore`).
- **Sync** (`sync/SyncEngine.kt`): push (new → POST with the phone's UID, so a retried
  create is the same task and offline subtasks can point at it; moved → `move`; edited →
  PATCH of the changed fields with `If-Match`; deleted → DELETE with `If-Match`), then pull
  `/v1/tasks/sync?known=<list>:<ctag>` (only lists whose ctag moved come back). Triggers:
  an edit (1.5 s), app foreground and every 30 s while visible (tasks made by ERI's agents
  appear), network back, WorkManager (after an edit, and every 30 min).
- **Conflict rules** (`sync/TaskMerge.kt`): three-way merge per field against the last
  server version; completed wins; labels merge as sets; notes never lose text; otherwise
  the phone wins. A delete meeting a change elsewhere gives way; edited here but deleted
  there → created again.
- **Quick add in natural language** (`domain/QuickAddParser.kt`, Italian/English, offline):
  «pagare bolletta venerdì alle 18 #casa !alta ogni mese» → title, due, list, labels,
  priority, repeat, reminder; leftovers that look like a date go to `/v1/tasks/parse`
  (the server's model) when online.
- **Redesign v1** (handoff «ERI Task», `core/designsystem`: monochrome, Geist, EriOrb v2;
  `ui/TaskScreens.kt`, `TaskRows.kt`, `QuickAdd.kt`, `TaskSheet.kt`, `TaskKit.kt`): title +
  subtitle («Martedì 14 ottobre · 2 di 6 fatti» and the amber→lilac→aqua progress bar on
  Oggi), groups as cards with Mono overlines (IN RITARDO, OGGI, DOMANI…), rows with a round
  checkbox (rose border = high priority) and a Mono meta line (list dot, time, «ieri» / «N gg
  fa», sub-steps «1/3», «nuova»). List dots are data colours: a known name (Famiglia aqua,
  Lavoro/Task lilac, Personali amber, Promemoria neutral), else the list's own calendar
  colour folded onto the accents (`domain/ListAccent.kt`).
- Views: Inbox, Today (with overdue, and what was ticked off today struck through), Upcoming
  (by day + later), Overdue, Completed, each list (subtasks indented), labels, search. Swipe
  right = done, left = tomorrow; long-press a row and drag to reorder (X-APPLE-SORT-ORDER)
  or, in Upcoming, drop on another day (empty days appear while dragging). Recurring tasks
  move to their next date when completed (`domain/Recurrence.kt`, twin of the server's
  `recur.py`).
- **Detail sheet** (tap a task): checkbox + title, chips (date — rose when late —, time,
  list, priority, repeat, assignee), sub-steps (tick, add one), «Domani» (snooze, same
  time) and the full editor (pencil / «Modifica»: notes, reminders, labels, repeat, delete,
  «Chiedi a ERI»). On a wide screen the editor stays side by side.
- **Reminders** (`reminders/`): local alarms (exact when «Alarms & reminders» is allowed,
  else inexact), notification with «Fatto» / «Rimanda 1 h», rescheduled on boot and time
  changes; the notification permission is asked when the first reminder is set.
- Lists: show/hide (calendars that also hold events), new, rename, **share with another
  person of the install** (Nextcloud calendar sharing, read-only or editing).
- **«Chiedi a ERI»** on a task: plan it / break it into subtasks / schedule it → ERI Chat with
  a draft naming the task's ref («[a1b2c3]»), which ERI's `task_*` tools understand.
  **Voice**: the 44 dp orb of the quick-add bar is dictation — the phone's speech recogniser
  fills the line (the orb listens; the parse chips show what was understood); without a
  recogniser it opens ERI Brain's Assist pill (ERI's `task_add`), which a long press on
  the orb always does.
- **Quick-add bar** (sticky): live chips above the field (date, time, the target list with
  its dot, priority — `!` or «urgente» = high —, labels, repeat, reminder); the recognised
  words are already out of the title. In Spesa the same bar adds a product.
- **Spesa**: products by aisle (Mealie labels, list order; unlabelled under «Altro»),
  two-column tiles with a square checkbox — picked ones fade and are struck through in
  place —, «Svuota presi» (with confirmation), long press = delete / open the recipe.
- Screenshots: the debug build has `debug/TasksGalleryActivity` (fictional data, Italian,
  light/dark: `am start -n io.github.enricof64.eri.tasks.debug/io.github.enricof64.eri.tasks.debug.TasksGalleryActivity
  --es theme dark --es screen today|upcoming|inbox|list|spesa|sheet|drawer|quick|empty`).
- **Widget** «Oggi» (Glance): overdue + today, tick to complete, «+» for quick add.
- Icon: the family launcher icon (ERI orb + check), generated from `design/icons/`
- Settings via Gradle properties: `brain.tasks.applicationId` (`io.github.enricof64.eri.tasks`),
  `brain.tasks.appName` (`ERI Task`), `brain.chat.applicationId` / `brain.chat.appName`,
  `brain.defaultServerUrl`, `brain.assistantName`. CI: `android-apk.yml` (manuale: `android-tasks-apk.yml`), artifact
  `eri-task-debug`, file `eri-task-<ver>-debug.apk`, published under `<server>/app/eri-task/`
  (Obtainium regex `eri-task-([0-9.]+)`).
- **Run** (2026-10-13): emulator Android 35 against a fake `/v1/tasks`: onboarding, Today
  with overdue, quick add «chiamare Anna domani alle 18 #casa !alta» (chips, POST to the
  right list), editor, completing a monthly task moved its due date on the server. Not yet
  run on the test phone nor against the real brain-assist.

## Layout

Three shapes (see `ui/HomeScreen.kt`): **< 600 dp** (outer screen, phone) bottom
bar; **600–900 dp** (inner, portrait) side rail; **≥ 900 dp** (inner,
landscape, 2448×1848) Today and ERI **side by side**. "Today" is a grid of
adaptive columns (340 dp).

## How to build

iOS only, on Linux and optional: `.github/workflows/ios-compile-linux.yml` compiles all the modules and the app-ios-* to klib on every PR that touches them (it does not verify iOS linking or tests; see `docs/dev/ios-build-ci.md`).

In CI: `.github/workflows/_android-app.yml` (apps and tasks in
`.github/android-apps.json`; on PRs all the touched apps in a single job, from
`pr.yml`), called on main by `android-apk.yml` (all the apps touched by the merge in a
single job; ERI Brain → artifact `brain-android-debug`, file
`second-brain-<ver>-debug.apk`; ERI Chat → `eri-chat-debug`, `eri-chat-<ver>-debug.apk`;
ERI Note → `eri-note-debug`, `eri-note-<ver>-debug.apk`). The per-app workflows
`android-{chat,notes,tasks,phone}-apk.yml` are manual only. Test → lint → `assembleDebug`
(ERI Chat and ERI Note also the R8 release). A change in `core/`, `build-logic/` or
`gradle/` rebuilds both; a change in one app only that one; `.md` files
none. On the server, without touching `docker.img` (serialised with the lock):

```bash
# persistent SDK (without emulator) in /srv/appdata/android-dev/sdk-brain
flock /srv/appdata/brain-assist/gradle.lock \
docker run --rm -e ANDROID_HOME=/sdk -e ANDROID_SDK_ROOT=/sdk -e LANG=C.UTF-8 \
  -v /srv/appdata/android-dev/sdk-brain:/sdk \
  -v /srv/projects/<worktree>/apps/brain-android:/src \
  -v /srv/appdata/android-dev/gradle-cache:/root/.gradle \
  -w /src android-dev:local ./gradlew --no-daemon \
  :core:model:testDebugUnitTest :core:network:testDebugUnitTest \
  :core:assist:testDebugUnitTest :core:onboarding:testDebugUnitTest \
  :core:push:testDebugUnitTest :core:sync:testDebugUnitTest :app-chat:testDebugUnitTest :app-notes:testDebugUnitTest :androidApp:lintDebug \
  :app-chat:lintDebug :app-notes:lintDebug \
  :androidApp:assembleDebug :app-chat:assembleDebug :app-notes:assembleDebug
```

Emulator: see `apps/care-android/README.md` of acme-care (same image).
For the Assist on the emulator: `adb shell cmd role add-role-holder
android.app.role.ASSISTANT io.github.enricof64.eri.debug 0` and then
`adb shell input keyevent KEYCODE_ASSIST`.

On the phone: Settings → Apps → Default apps → **Digital assistant** →
ERI Brain; on One UI then Advanced features → Side key → Press and hold →
Digital assistant.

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

## Eyes (P3)

Logic in `core/assist/…/assist/vision/` (attachments in `core/model/…/assist/vision/Images.kt`) ("look" phrases, excluded apps, text
filter, sizes, single rule `VisionPolicy`); Android in
`androidApp/…/assist/vision/` (AssistStructure, JPEG, CameraX) and
`AssistMediaActivity` (gallery/shooting/permission on behalf of the pill).
For the screen to arrive, on the phone: Settings → Default apps →
Digital assistant → **Use text from screen** and **Use screenshot**.
Contract: SPEC §5.

## Voice (P1)

Logic in `core/assist/…/assist/voice/` (common, tested with a fake microphone and
server); Android in `androidApp/…/assist/voice/`. **Trying it on the emulator without a
microphone** (debug build only): `adb push question.wav
/sdcard/Android/data/io.github.enricof64.eri.debug/files/voice-test.wav` → the Assist uses
the WAV in place of the microphone, at real speed; `adb logcat -s BrainVoice`
shows the `MISURA` lines with the timings. Remove the file to go back to the microphone.

## Local (P4)

4-level routing (SPEC §4.B): common logic in `core/assist/…/assist/local/`
(`LocalRules`, `TierRouter`, `LocalAssistant`, `LocalFirst`, offline queue) and
`core/assist/…/assist/offline/ModelFiles.kt` (generic download with resume and
SHA-256); Android in `androidApp/…/assist/local/` (LiteRT-LM, files, network, system
TTS, queue) and the **Profiles → Model on the phone** card.
**Trying it from adb without UI or server** (debug only):
`adb shell am broadcast -n io.github.enricof64.eri.debug/io.github.enricof64.eri.debug.LocalTestReceiver --es text "'timer di 3 minuti'" [--ez offline true] [--ez raw true]`
and `adb logcat -s BrainLocalTest BrainLocal` (`MISURA_P4` lines). Any `.litertlm`
in `/sdcard/Android/data/io.github.enricof64.eri.debug/files/local-model-test.litertlm`
replaces the downloaded model.

## ERI Chat offline (SPEC §16.9)

Without a server ERI Chat **borrows** from ERI Brain the model on the
phone and the **brain cache**, with no copy of the model in the other app:

- **ERI Brain** exposes `localbrain/LocalBrainService` (Messenger, protocol in
  `core:model/…/localbrain/LocalBrainProtocol.kt`): `status`, `search` on the cache,
  `generate` streaming and cancellable. Exported only behind the
  `signature` permission `…permission.LOCAL_BRAIN` (defined in `core:onboarding`, name from
  `BrainBuild.localBrainPermission`), and every message re-checks the sender's
  signature. Generation uses **the same** `LiteRtLocalModel` as the Assist: a
  single engine in memory, one turn at a time (same mutex), same unloading
  policy (inactivity, `onTrimMemory`).
- **Brain cache** (`localbrain/BrainCacheStore`): one JSON per profile in
  `noBackupFilesDir/brain-cache/` with Today (events, due tasks,
  birthdays, reminders), 150 recent memories, open tasks, 300 contacts,
  30 notifications. It is refreshed in the background when the server answers and the copy
  is more than 6 hours old (at most every 10 minutes); each type fails on its own.
  Word search (accent-insensitive, prefixes, boost for "today/tomorrow").
- **ERI Chat**: "server reachable?" is the common rule
  `core:network/ServerReachability` (validated network + server failed less than
  60 s ago), the same as the Assist router. Offline the composer says
  "Offline · local model"; the turn takes up to ~1,500 tokens of fragments from the
  cache, puts them in the prompt (short, without tools) and cites "From the cache
  of …". If the server drops mid-send, the same turn passes to the phone (never
  on both). Offline turns go into a per-profile queue and, on return
  online, to the server as they are (`offline: true`), never re-run.
- **Trying it on the emulator** (debug only): a `.litertlm` in
  `/sdcard/Android/data/io.github.enricof64.eri.debug/files/local-model-test.litertlm` and
  a fake cache in `…/files/brain-cache-test.json` (same format as
  `BrainCacheSnapshot`) replace the real ones.

## ERI Agenda (SPEC brain-assist §35)

Profiles → "ERI Agenda" (`agenda/AgendaSettingsCard.kt`): morning briefing
on/off, time (06:00–11:00 band of the job), days, sections, and the
**phone's work calendar**. READ_CALENDAR is asked only when it is
turned on, after a line of explanation; you tick the calendars to read (e.g.
only "Work", Exchange/Outlook/work Google synced by Android) and the
choice stays on the phone (`AgendaSettings`). Those calendars are also the
only ones the `calendar_events` tool reads.

`AgendaWork` (WorkManager, daily, 30 min before the briefing on the chosen
days) reads today and tomorrow of the ticked calendars and sends to
`POST /v1/agenda/phone-events` only title, start, end, all-day,
place and calendar name, with a TTL that expires one hour after the briefing. The
server keeps them in memory and deletes them as soon as the briefing is composed. A
late run (Doze) beyond the briefing + 1 h sends nothing. Pure logic
in `core:model` (`AgendaPlan`, JVM tests), client in `core:network` (`AgendaApi`).

## Third parties

- [`gkonovalov/android-vad`](https://github.com/gkonovalov/android-vad) (MIT),
  `silero` module: contains the Silero VAD model (MIT) and brings
  `onnxruntime-android` (MIT). From JitPack, limited to its group in
  `settings.gradle.kts`. Debug APK: +~17 MB (compressed native libraries, only
  arm64-v8a and x86_64).
- [LiteRT-LM](https://github.com/google-ai-edge/LiteRT-LM) 0.18.0
  (`com.google.ai.edge.litertlm:litertlm-android`, Apache-2.0, Google Maven):
  the model on the phone (P4). It brings `liblitertlm_jni.so` (+~22 MB compressed
  in the APK for arm64-v8a + x86_64), Gson and kotlin-reflect. The **model is not
  in the APK**: Gemma 4 E2B (2.59 GB) / E4B (3.66 GB) from
  `huggingface.co/litert-community`, Apache-2.0 licence, downloaded on request.
- [CameraX](https://developer.android.com/jetpack/androidx/releases/camera)
  1.4.2 (`camera-camera2`, `camera-lifecycle`, `camera-view`, Apache-2.0):
  preview and last frame of the turn-based video call (P3). No ML Kit.
- [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) 1.13.8 (Apache-2.0),
  `static-link-onnxruntime` AAR downloaded and verified by the build
  (`androidApp/build.gradle.kts`, `third_party/` folder ignored by git):
  STT/TTS/KWS of the offline voice (P4b). APK: +~21 MB (two ABIs).
- [Apache Commons Compress](https://commons.apache.org/proper/commons-compress/)
  1.28.0 (Apache-2.0): extraction of the models' `.tar.bz2` packages.
- Models (downloaded by the user, never in the APK): Parakeet TDT 0.6B v3 (CC-BY-4.0),
  Piper voices paola (CC0 data), siwis (CC-BY-4.0), cori (public domain), KWS
  zipformer gigaspeech (Apache-2.0).
- The Home Assistant Android app (Apache-2.0) was only a **reference** for
  the assistant/audio-streaming scheme: no code copied.

## Car: ERI Chat only (SPEC §170, §172, §179)

Since 2026-11-08 (SPEC §179) there is **a single ERI in Android Auto: ERI Chat**.
ERI Brain no longer has its own car app (`EriCarAppService`, P6) nor the chat
in car notifications (`CarChat`): two ERIs in the car launcher
caused confusion. In ERI Brain's Profiles sheet one row remains: "Android Auto:
use ERI Chat". Shortcuts and the installation check have been ported
to ERI Chat (SPEC §183, below); the chat in car notifications has not (choice:
in the car you tap the orb and talk).

Common logic in `core/assist/…/assist/car/` (voice yes/no, navigation
intent, microphone frames, ERI Chat's call); common Android in
`core/assist/src/androidMain/…/assist/car/` (`CarMicCapture`, audio focus,
voice confirmation), used by ERI Chat (`app-chat/…/chat/car/`, `ChatCarAppService`).
Log: `adb logcat -s BrainCar`.

**Why ERI Chat may not appear in Android Auto.** Android Auto shows the apps
of the Car App Library only if installed from a trusted source (Google Play,
also Internal App Sharing / Internal test track). Android Auto's developer option
**Unknown sources** applies only to media apps, messaging notifications and apps
from a stop, **not** to template apps like ERI Chat
([documentation](https://developer.android.com/training/cars/testing#unknown-sources)).
Android Auto looks at who *started* the installation: `pm install -i
com.android.vending` is not enough. An installation via Shizuku that opens
the session on behalf of Play works:

1. Shizuku active; in Obtainium → Settings turn on **"Use Shizuku or
   Sui to install"** and, in ERI Chat's app options, **"Set Google
   Play as the installation source (if using Shizuku or Root)"**
   (`shizukuPretendToBeGooglePlay`). Use Shizuku, not Root: the Root installer
   uses `pm install -i`, which is not enough.
2. Reinstall/update ERI Chat from Obtainium (same signature: no uninstall).
3. In Android Auto: developer options → *Unknown sources* on,
   then disconnect/reconnect the car (or stop Android Auto) and check
   *Customize launcher*.

Every update must go through the same installer, otherwise the origin
goes back to "not Play".

**Steering-wheel voice key / "Hey Google".** They stay with Gemini (formerly Google
Assistant): Android Auto does not allow replacing them with a third-party
VoiceInteractionService. ERI Chat opens from the car launcher and you talk by tapping
"Talk to ERI".

### ERI Chat in the car: the call with the orb (SPEC §170)

In Android Auto open **ERI Chat** and tap **"Talk to ERI"**: a continuous
voice conversation starts, the same as the phone's voice mode
(Assist WebSocket, `client: chat`, `mode: car`), with the car's microphone
(CarAudioRecord) and ERI's voice from the speakers on the "voice guidance" channel (music
stops while it listens, ducks while ERI talks). Turn-based: ERI talks, then listens again by itself; no barge-in (it is not
guaranteed the car removes the echo of ERI's voice), it is interrupted by tapping
"Talk to ERI" again. It ends with **"End"** or by saying "stop" / "bye ERI". The
conversation stays in ERI Chat's history.

Screen: a `PaneTemplate` with the large orb v2 (one image per state:
`res/drawable-nodpi/car_orb_*.png`, drawn by `app-chat/tools/render_car_orbs.py`
with the same recipe as `EriOrb`), two fixed-title rows ("ERI" with the state,
"Last exchange") and the "Talk to ERI" / "End" buttons. Updates do not
consume the host's five steps (same title, same rows). Approvals
requested by ERI are read aloud and you answer "yes"/"no"
(or "Approve"/"Deny" on the screen). It needs a host with car API ≥ 5
(any recent Android Auto). To see it in the car launcher the
"from Play" installation procedure above applies.

### ERI Chat in the car does things on the phone (SPEC §172)

In the call with the orb ERI uses the phone tools of ERI Brain's pill
(same code, in `core/assist` `assist.device`): phoning
(on the car's hands-free, ERI stays paused while you phone and then listens again),
sending SMS, reading messages (recent notifications: sender and text, voice only),
navigating (on the car screen, Waze if you ask), music
(play/pause/next), volume, timer (announced in the car when it ends), the phone's contacts and
calendar. Calls, SMS and new events first ask
"Confirm?" by voice (with "Confirm"/"Cancel" on the screen); the rest starts
at once. Once only, on the phone: **ERI Chat → Settings → ERI in the car
→ "Enable ERI in the car"** (microphone, phone, SMS, contacts, calendar,
notification access; plus the home and work addresses). If something is missing
ERI says so in the car and the call continues.

Trying it in the car (or on the Desktop Head Unit):

1. On the phone, Settings → ERI in the car: everything "Active", home set.
2. In the car open ERI Chat → "Talk to ERI".
3. "What appointments do I have today?" → answers by voice, no confirmation.
4. "Read me my messages" → sender and text by voice, only a short line on the screen.
5. "Write to <contact> that I'll arrive in 10 minutes" → "Sending to …: I'll arrive in 10 minutes. Confirm?" → "yes" → SMS sent; repeat with "no" → nothing.
6. "Call <contact>" → "Calling …. Confirm?" → "yes" → the call starts on the hands-free, the "ERI" screen says "In call · I'll resume when it ends"; hang up → after ~2 s ERI listens again.
7. "Take me home" → navigation opens on the car. Return to ERI Chat from the car launcher: the call with ERI must still be alive (orb, "Last exchange"). If it is not, note it: it is the limit to verify (§172.5).
8. "Play music" / "lower the volume" / "1 minute timer" → starts at once; after a minute ERI says "The timer has finished".
9. Remove a permission (e.g. Contacts) and ask "call Anna" → ERI says to enable it in ERI in the car, without asking for confirmation.

(The phrases above are Italian voice commands in the original test; the app understands it/fr/en.)

### ERI Chat in the car: shortcuts and installation (SPEC §183)

In the car the main action remains one: **tap the orb / "Talk to ERI"** and
talk (the call above). The chat in ERI Brain's messaging notifications
has **not** been brought back, by choice.

**Shortcuts, secondary** (`app-chat/…/chat/car/CarQuickScreen.kt`). The call's
`PaneTemplate` stays identical (orb, rows, "Talk to ERI"
primary, "End"): its rows are not tappable and it already has the two permitted
buttons. In the top bar there is only **"Shortcuts"**, which opens a
`ListTemplate` (car API 1) with "Take me home" (navigation to "home"
on the car), "Music" (play/pause, run on the phone without a model) and "Read
my messages" (asked to ERI in the call, which opens if needed). A tap executes
and returns to the call.

**Will Android Auto show the app?** (`CarInstallSource.kt`). In Settings → ERI in the
car the "Android Auto" card says whether the installation was started by Google Play
(then ERI Chat is in the car launcher) or by whom else, and how to fix it:
Obtainium with Shizuku and "Set Google Play as the installation source".

Trying it in the car (or DHU): Shortcuts → Music → the music pauses/resumes and you
go back to the orb; Shortcuts → Read my messages → ERI says them by voice.

## Wake word (offline)

The word you SAY is one of those the included keyword-spotting model
can recognise (sherpa-onnx KWS, zipformer gigaspeech 3.3M, English,
open vocabulary). It is chosen in **Profile → Offline voice → Wake
word**: "Hey ERI" (default) or "Ehi ERI".
Changing it rebuilds the spotter on the fly, without downloading anything again. A stored
value that is no longer in the catalogue becomes the default (`VoicePacks.migrateWakeWordId`).
Catalogue and tuning in `VoicePacks.WAKE_WORDS` (`ERI`, `EHI_ERI`), choice in
`WakeWordConfig`; measurements in SPEC §178. The model package id is `kws-wake-word`;
on disk it lives in the model's own folder, so the id is only an in-memory key.

Measured on the server (2026-11-06): with synthetic Italian voices "Ehi ERI" is
recognised about a third of the time, against more than nine in ten for a common English
word, at equal false alarms. The settings say so. A configurable assistant name (user-chosen
phrase, tokenised on the device) is planned; a purpose-trained model (or a multilingual KWS)
would be needed for better recognition.

A build can impose its own word (and then the settings offer no
choice), without retraining:

1. Tokenise the phrase with the package's `bpe.model` (sentencepiece, or sherpa-onnx's
   `sherpa-onnx-cli text2token` tool), e.g. "HEY ERI".
2. Set at build time (Gradle property or environment variable):
   - `brain.wakeWord.keywords` / `BRAIN_WAKE_WORD_KEYWORDS`: one phrase per line,
     lines separated by `;`, in sherpa-onnx's format
     (`<token…> :<boost> #<threshold> @<name>`);
   - `brain.wakeWord.label` / `BRAIN_WAKE_WORD_LABEL`: what the UI shows. Alone
     (without keywords) it only renames the chosen word.
3. Try it and tune it: raise the threshold (`#`) and lower the boost (`:`)
   until the false alarms disappear without losing real calls.
