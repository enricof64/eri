# iOS parity, ERI Brain: the gap against the Android app

- Status: audit (2026-11-16) plus the PRs that close it, in the order of the table. Owner: the ERI Brain iOS agent (`:core:today`, `:core:brainshell`, `:app-ios-brain`, shared `:core:designsystem`). SPEC §239 onwards.
- Source of truth for Android: `apps/brain-android/androidApp` (`HomeScreen.kt` shell and bars, `ui/sections/AppSections.kt` destinations, `ui/today/*`, `ui/profile/ProfileSheet.kt`, `ui/sections/*`, `assist/*`).
- iOS today: `core/brainshell` (`BrainShell.kt`, `ShellRouter.kt`), `core/today`, `app-ios-brain`, `apps/brain-ios/ERIBrain`.

## Riepilogo in italiano

L'orb v2 **c'è già** su iOS (motore di movimento comune dal §205, pittore iOS che replica quello Android livello per livello): quello che manca su Brain è che la
shell non lo mostra mai. Android ha una barra in basso a 5 posti (Oggi · Agenda · **orb ERI** · Memorie · Altro con il badge delle non lette), la griglia «Altro» con
una ventina di sezioni, la barra alta di Oggi (orb piccolo, campanella con badge, avatar) e le impostazioni sotto l'avatar. L'app iOS ha una `NavigationBar` Material con tre icone
(Oggi, ERI, Impostazioni), nessuna sezione, nessuna campanella. Ordine di lavoro: (1) barra a 5 posti con orb, (2) «Altro» e Impostazioni dentro, (3) barra alta di Oggi,
(4) Notifiche, (5) Memorie, Agenda, Diario, (6) il resto delle schede di Oggi. L'Assist da tasto laterale non è possibile su iOS: gli equivalenti (App Shortcuts, Controllo, Live Activity)
sono nel documento `2026-11-16-ios-brain-app.md`; l'App Shortcut c'è già.

## 1. The orb

| Item | Android | iOS | Verdict |
|---|---|---|---|
| Motion model: states idle, listening, thinking, speaking, error; look table; glide rate 6.5; level attack 2.2 / release 0.5; press, pull, tap ripples; on-the-phone cue | `VoiceOrbMotion`, `VoiceVisuals` (commonMain of `:core:designsystem`) | **the same code** | done since §205 |
| Painter: halo, rings, voice ripples, tap ripples, thinking comets, living core, conic fill, plasma, specular, light shadow, contour | `AndroidOrbPainter` (native paints) | `VoiceOrbPlatform.ios.kt` (Compose draw calls, same layers and constants) | done; one open point: Android uses a bitmap conic fill because Skia's sweep gradient shows a 1 px seam where the angle wraps; iOS uses `Brush.sweepGradient`. To be judged on a zoomed simulator screenshot (section 6) |
| Motion tests | `EriOrbMotionTest` (androidApp), `VoiceOrbMotionTest` (app-chat) | none | **PR 1 (old PR 353):** 18 of them as `commonTest` of `:core:designsystem`, also run on the simulator |
| Reduced motion, low power, haptic tick | `reducedMotion()`, battery saver, system clock tick | `UIAccessibilityIsReduceMotionEnabled`, low power mode, light impact | done |
| Nav orb button (tap = ERI, hold 450 ms = talk, press swells) | `HomeScreen.NavOrb` (internal) | none | **PR 1:** public common `NavOrb` |
| Orb in the shell (nav centre, Oggi top bar 28 dp, Assist screen empty state `EriHero`, status cards) | everywhere | nowhere on Brain | PR 2 (nav, top bar); hero in the chat tab is `:core:chatui`, not mine |

## 2. Gap table (priority order)

Effort S under a day, M a day or two, L more. «Common» = Compose Multiplatform in the shared modules; «Swift» = needs the SwiftUI shell; «No iOS» = not possible.

| # | Feature | Android (file) | iOS now | Effort | Where / verdict |
|---|---|---|---|---|---|
| 1 | Bottom bar: Oggi, Agenda, orb ERI (raised 30 dp, label «ERI»), Memorie, Altro; glass background, 1 px top line, selected = t1 plus filled icon, unselected t3, unread badge on Altro | `HomeScreen.kt` (`BrainNavBar`, `NavSlot`), `ShellNav.kt` | Material `NavigationBar`, 3 items (Today, ERI, Settings), no badge | S | common, **PR 2**. `BrainNavBar` is already common |
| 2 | «Altro» grid «Il tuo Brain»: search field, groups, tiles with badge | `AppSections.kt` `MoreScreen`, `ALTRO_ORDER` | none | M | common, PR 2: tiles only for destinations that exist on iOS, no placeholders |
| 3 | Settings reachable from Altro («Impostazioni» tile) and from the avatar; back arrow and system-back rules (`ShellNav.back`) | `ShellNav.kt`, `MoreScreen` | a tab | S | common, PR 2; `brain://profiles` still opens it |
| 4 | Oggi top bar: orb 28 dp (time-of-day bias), «ERI Brain», bell with badge, avatar with initials (profiles and settings) | `HomeScreen.TopBar` | none | S | common, PR 2 (`TodayScreen` gets an optional `topBar` slot, default empty) |
| 5 | Notifications: archive, unread badge, mark read, mark all, deep link of each item | `ui/sections/NotificationsScreen.kt`, `inbox/Inbox` | none | M | common (`SectionsApi.notifications` is in `:core:network`), **PR 3**. Push stays pull-first (APNs needs the paid account, see `2026-11-15-ios-push-and-background-sync.md`) |
| 6 | Memories: list, search | `MemoriesScreen.kt` | none | M | common (`SectionsApi.memories`), PR 3. Editing and review queue later |
| 7 | Agenda: days with events | `CalendarScreen.kt` (week and month) | Today shows only today | M | common (`SectionsApi.calendar`), PR 3: a day-grouped list of the next two weeks first |
| 8 | Diario: entries, mood | `JournalScreen.kt` | none | S | common (`BrainApi.journal`), PR 3. Voice diary needs the mic path of §211 |
| 9 | Today extras: weather card, notifications card, journal, finance and health snapshots, location | `ui/today/TodayCards.kt` | brief, agenda, tasks, people | M each | common; weather and notification cards first (data already on the widget endpoint / inbox) |
| 10 | Profiles: switch, rename, remove, token rejected banner, QR, one-time code, deep link, OIDC | `ProfileSheet.kt`, onboarding | done (`AccountSection`, `OnboardingScreen`, §209, §230) | - | parity except that Android shows it in a sheet; iOS in Settings |
| 11 | Theme picker (system, light, dark) | `BrainThemePicker` | system only | S | common: `ThemeMode` exists; needs persistence (UserDefaults) |
| 12 | Settings cards: notification channels, proactive ERI, «I miei modelli», memory access, linked apps | `ui/prefs/*` | none | M | common over `PersonPrefsApi`/`AppSettingsApi`, later; the owner's rule «settings are edited on the web» (memory 2026-10-27) argues for a link to the web page instead |
| 13 | Other sections: Task, News, Contatti, Chiamate, Mappa, Finanza, Salute, Documenti, Wiki, Grafo, Sistema, Spazi | `ui/sections/*` | none | L | later, each its own PR; Task is ERI Task's job, Wiki and Documenti open the web |
| 14 | Assist: side key, overlay pill, lock-screen activity, device actions | `assist/*` | **No iOS** (side key only in Japan with an Apple entitlement) | - | App Shortcuts exist (`AppShortcuts.swift`); Control and Live Activity are phases 2 and 3 of `2026-11-16-ios-brain-app.md` |
| 15 | Wake word, call screening, Android Auto, widgets (Glance), phone tools, screen reading | `assist/voice/offline/*`, `calls/*`, `news/NewsWidget.kt` | **No iOS** (or paid account, widgets with data) | - | skip |
| 16 | Work mode (Lavoro) and spaces | `ui/work/*`, `ui/spaces/*` | none | L | later |
| 17 | Push notifications and the off-banner | `push/*`, `PushOffBanner` | none | - | APNs needs the paid account; foreground refresh instead |
| 18 | Onboarding | `OnboardingScreen` | same module; Italian literals on an English device (known, Android too) | S | `:core:onboarding` is shared, not mine: report to its owner |

## 3. What this audit did not do

No Android screenshots were taken (no emulator on this server); the Android side is compared from the code, and Compose previews/`DesignGalleryActivity` are not run. iOS screenshots are in the PR comments.


## Update 2026-11-18: code-verified gap table (ERI Brain iOS against ERI Brain Android)

The two tables above are **historical** (2026-11-16): rows 1-9 and most of 11-13 have shipped since (SPEC §243, §266, §267, §270s). This section was produced by
reading the code on `main` (6a251c9f), not the PR titles. Paths are under `apps/brain-android/` unless they start with `apps/`.
Shorthand: **A** = Android (`androidApp/src/main/kotlin/io/github/enricof64/eri/...`), **S** = shared common Compose
(`core/brainshell/src/commonMain/kotlin/io/github/enricof64/eri/brainshell/...`, `core/today/...`), **I** = iOS-only (`app-ios-brain/src/iosMain/...`, Swift host `apps/brain-ios/ERIBrain/`, 105 lines in total).
State: **has** / **partial** / **missing** / **impossible** (not possible on iOS, or only with the paid Apple account: marked «paid»).
Effort S under a day, M a day or two, L more. «Common» = Compose/Kotlin in a shared module, «Swift» = needs a native piece (still often Kotlin `iosMain` against Apple APIs).
Priority is for a non-technical daily user: **P1** = she will miss it within days, **P2** = noticeable, **P3** = power user, rare, or covered elsewhere.
The owner's rule «settings are edited on the web» (memory 2026-10-27) decides every settings row: link to the web page, do not rebuild a big settings screen.

### Has it (verified in code)

| Feature | iOS (file) | Android (file) |
|---|---|---|
| Five-slot bar: Oggi, Agenda, orb ERI, Memorie, Altro with unread badge; tap = ERI, hold 450 ms = voice | S `BrainShell.kt` (`BrainNavBar`, `NavOrb`), `ShellRouter.kt` | A `ui/HomeScreen.kt`, `ui/ShellNav.kt` |
| Voice conversation from the orb (mic permission, overlay, end) | S `voice/VoiceHost.kt`, `VoiceOverlay.kt`; I `IosVoiceAudio` | A `assist/voice/*` |
| Oggi: header, brief, agenda, tasks (tick), weather, notifications, people, finance, health, journal cards; top bar with orb, bell, avatar | S `core/today/TodayScreen.kt`, `TodayExtraCards.kt`, `BrainShell.kt` `TodayTopBar` | A `ui/today/*` |
| Agenda Day / Week / Month, search, per-calendar filter, event detail, «open in Maps» | S `sections/AgendaScreen.kt`, `AgendaController.kt`, `AgendaMath.kt` | A `ui/sections/CalendarScreen.kt` |
| Notifiche: filter chips, day groups, read marks, mark all, deep link of each item, badge | S `sections/NotificationsScreen.kt`, `SectionLoaders.kt` | A `ui/sections/NotificationsScreen.kt`, `inbox/Inbox.kt` |
| Altro «Il tuo Brain»: filter field, three groups, tiles with badge; sections Notifiche, Salute, Finanza, Diario, Contatti, Wiki, Chiamate, Documenti, Sistema, Impostazioni | S `sections/MoreScreen.kt`, `LifeSections.kt`, `KnowledgeSections.kt` | A `ui/sections/AppSections.kt` |
| Contatti (list, search, detail), Documenti (search, detail), Wiki (notebooks, tree, search, page), Chiamate (list), Finanza, Salute, Sistema (read-only) | S `sections/KnowledgeSections.kt`, `LifeSections.kt` | A `ui/sections/*Screen.kt` |
| Profiles: switch, rename, remove, token rejected banner, QR, one-time code, `brain://add-profile`, OIDC; theme (system / light / dark) | S `BrainShell.kt` `Settings`, `ThemeCard`; shared `AccountSection`, `OnboardingScreen` | A `ui/profile/ProfileSheet.kt`, `BrainThemePicker` |
| Deep links `brain://` (eri, today, chat/<id>, memories, journal, contacts, calls, notes, notifications, profiles, add-profile); two App Shortcuts (Talk to ERI, Today) | S `ShellRouter.kt`; I `apps/brain-ios/ERIBrain/AppShortcuts.swift` (never compiled by an automated build, ERI_SHORTCUTS=0 leaves it out) | A `shared/nav/BrainRoute.kt`, `AndroidManifest.xml` |

### Gaps, in the order of work

| # | Feature | Android (file) | iOS now | Effort | Where | Verdict / priority |
|---|---|---|---|---|---|---|
| 1 | Embedded chat tab: edit a sent question, branch switcher, quoted reply, «Not right», export, second opinion, question cards, approvals in the chat (Face ID), archive and trash, «unread» dots, offline copy and queue, read aloud | A `app-chat` and Assist screen (`ui/assist/AssistScreen.kt`) | **missing in the tab** (plain bubbles); the code exists in `:core:chatui` behind `supportsMessageActions` / `supportsLibrary` / `supportsApprovals` (gated by `filters`) | S | common (+ a copy of two small Kotlin/Native files) | **P1, done in PR 1 (SPEC §403)**. Not enabled: ERI Chat's filter row, side panel (projects, agents, schedules, Code), artifacts, composer model picker, attachments: they are ERI Chat's job |
| 2 | Memorie: open one, fix its text, delete, add, confirm / «use the document» (review queue, provenance, contradictions), user and category filters | A `ui/sections/MemoriesScreen.kt` | **partial**: list and search only (`SectionScreens.kt` `MemoriesSection`) | M | common: every call is in `SectionsApi` (`memory`, `updateMemory`, `confirmMemory`, `useDocument`, `memoryReview`, `deleteMemory`, `addMemory`, `memoryFacets`) | **P1, PR 2 (SPEC §407)**: detail, edit, delete, add, review queue. Provenance in one line. Filters by category: later |
| 3 | Diario: write an entry, voice entry (`addJournalAudio`), day headers | A `ui/sections/JournalScreen.kt` | **partial**: read-only list | S text, M voice | common over `SectionsApi.addJournal`; voice needs a recorder (`VoiceAudioKit` records for the live voice path, a file recorder is new) | text entry **P2, PR 3 (SPEC §408)**; voice entry P2, later |
| 4 | Settings cards: notification channels, proactive ERI, «I miei modelli» (paid models on/off), memory access, linked apps, account pages | A `core/onboarding/.../ui/prefs/PersonPrefsCards.kt` (**androidMain**, so not reusable), `ui/profile/LinksCard.kt` | **missing** | S as a link | common: `PersonPrefsApi.webBase()` gives the https web address | **P2, PR 3**: one card «More settings on the web» that opens the web settings (no new settings screens, no model-access or spending controls: admin-only on the web) |
| 5 | Local reminders for today's events and tasks | A `agenda/AgendaWork.kt`, push | **missing** | M | Kotlin/Native `platform.UserNotifications` (no extension, no App Group) | **P2**, see «What the free account allows» below; not in this round |
| 6 | Notifiche: delete one (swipe), offline copy; «push is off» banner | A `NotificationsScreen.kt`, `ui/notifications/PushOffBanner.kt` | **partial** (no delete); no banner | S | common (`SectionsApi.deleteNotification`) | delete **P3**; push banner impossible (APNs = paid) |
| 7 | An «approval needed» notification opens the chat that holds the card | A `approvals/ApprovalActivity.kt` | `brain://approvals/…` falls back to Oggi | S | common (`ShellRouter`) | **P2**, after PR 1 (the card now exists in the tab); needs the conversation id in the link |
| 8 | Contatti: add a note; Chiamate: detail, undo, delete, turn into a task | A `ContactsScreen.kt`, `CallsScreen.kt` | **partial** (read) | S each | common (`addContactNote`, `callDetail`, `undoCall`, `deleteCall`) | P3 |
| 9 | News: the newsletter/news feed, feedback, sections | A `ui/sections/NewsScreen.kt` (856 lines), `news/*` | **missing** (tile absent, `brain://news` → Oggi) | L | common (`SectionsApi.news*` exist) | P2, own PR later |
| 10 | Oggi: location card | A `ui/today/TodayCards.kt` `LocationCard` | **missing** | S | common (`currentLocation`) | P3 (no location is sent from iOS today) |
| 11 | Mappa (track, photos of the day) | A `MapScreen.kt` | **missing** | L | needs a map view: MapKit through `UIKitView` | P3 |
| 12 | Grafo (entity search and neighbours) | A `GraphScreen.kt` | **missing** | M | common list view over `graphSearch` / `graphEntity`, or the web | P3 |
| 13 | Task (inside Altro) | A `TasksScreen.kt` | **separate app**: ERI Task | S as a link | `brain://tasks` and the Task tile could open ERI Task if installed (needs its URL scheme) | P3, ERI Task's owner |
| 14 | Spazi and Lavoro (work lens, work shell with projects, tickets, maps) | A `ui/spaces/*`, `ui/work/*` | **missing** | L | common | P3. Owner note 2026-10-29: spaces are becoming seamless, so do not build the explicit space switcher before that settles |
| 15 | Wiki and Documenti | A `WikiScreen.kt`, `FilesScreen.kt` | **has** native; the web is the fallback for editing | - | - | stays; «open on the web» only for what iOS cannot show |
| 16 | «Remember this» as an App Shortcut / Siri phrase | A none | **missing** | M | Swift `AppIntent` calling a Kotlin function that posts to `/v1/app/memories` with the Keychain token (same app, no App Group) | P3 |
| 17 | Edge-swipe back, state restore after the app is killed | A system Back, `rememberSaveable` | **partial** (back arrow only) | S | common | P3 |
| 18 | Per-section offline copy | A `cache` in each view model | **missing** (chat only, after PR 1) | M | common | P3 |
| 19 | Assist from the side key, overlay pill, lock-screen activity, device actions, screen reading, phone tools | A `assist/*`, `device/*` | **impossible** (no side-key assistant outside Japan; no screen reading, no phone tools) | - | App Shortcuts + Action button cover «open ERI» | skip |
| 20 | Wake word, offline voice and on-device model, call screening and recording, Android Auto, Glance widgets, share-to-ERI from any app | A `assist/voice/offline/*`, `calls/*`, `news/NewsWidget.kt`, `share/ShareActivity.kt` | **impossible or paid**: wake word and screening are not allowed in the background; widgets, share extension and Live Activity need App Groups or an extension target (paid account) | - | - | skip |
| 21 | Push notifications (agenda, briefing, approvals) | A `push/*` (UnifiedPush) | **impossible without the paid account** (APNs) | - | `docs/design/2026-11-15-ios-push-and-background-sync.md` | pull-first refresh stays |
| 22 | Universal links (`https://<web>/…` opens the app) | A app links | **paid** (Associated Domains) | - | - | `brain://` only |

### What the free Apple account allows (for rows 5, 16, 19-22)

Allowed without the paid account: local notifications (`UNUserNotificationCenter`, up to 64 pending, scheduled while the app runs; they do **not** need a server),
App Intents / App Shortcuts that live in the app target, Face ID, the microphone, Keychain, background fetch on a best-effort basis (iOS decides when).
Needs the paid account: APNs push, App Groups (so widgets, share extension, Live Activities, Control Center controls, Siri/AppIntent extensions that share the token),
Associated Domains (universal links), TestFlight, a signature that lasts more than 7 days.

### Order of the PRs of this round

1. **PR 1 (§403)**: this table, and the chat tab with ERI Chat's actions (row 1).
2. **PR 2 (§407)**: Memorie, detail, edit, delete, add, review queue (row 2).
3. **PR 3 (§408)**: Diario «write an entry» (row 3) and the «More settings on the web» card (row 4).
