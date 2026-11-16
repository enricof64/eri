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
| Motion tests | `EriOrbMotionTest` (androidApp), `VoiceOrbMotionTest` (app-chat) | none | **PR 1 (#353):** 18 of them as `commonTest` of `:core:designsystem`, also run on the simulator |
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
