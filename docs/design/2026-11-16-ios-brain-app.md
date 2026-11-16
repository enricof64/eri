# ERI Brain on iOS: first slice and the Assist question

- Status: **design** (this PR changes no code); the first slice is built in a following PR and, for iOS, will be written but not compiled (the Mac is off until 2026-11-17; see section 6); 2026-11-16
- Scope: the iOS version of the ERI Brain app (Android `androidApp`): pairing, profiles, the Today view, the chat entry, notifications and,
  above all, the Assist (Android: the side-key digital assistant, SPEC §0). Builds on SPEC §201-§217 and on
  `docs/design/2026-11-15-ios-push-and-background-sync.md`. Apple facts were read from Apple's documentation JSON on 2026-11-16
  (`developer.apple.com/tutorials/data/documentation/...`); anything not read there is marked **unverified**.

## Riepilogo in italiano

ERI Brain su iOS **non può** prendere il tasto laterale (in Giappone sì, con un permesso speciale di Apple; altrove no). Gli equivalenti reali, in ordine:
1. **App Intents + App Shortcuts** («Parla con ERI», «Oggi»): Siri, Spotlight, Comandi e **tasto Azione** (assegnando il comando). Funziona sull'account gratuito, niente estensioni. Apre l'app, non parla a schermo spento.
2. **Controllo** (Control Center / schermata di blocco / tasto Azione), iOS 18, in un'estensione widget: stessa cosa ma a un tocco dalla schermata di blocco. Solo «apri ERI»: l'estensione non vede il token (niente App Group sull'account gratuito).
3. **Live Activity + `AudioRecordingIntent`** per la sessione vocale: tiene il microfono aperto a schermo bloccato (senza Live Activity iOS ferma la registrazione) e mostra «ERI ti ascolta» nell'isola. Ha senso quando la voce sarà provata sul telefono.
4. **Widget in home con dati** e Live Activity aggiornata da push: serve l'account a pagamento (App Group, APNs).
Prima fetta di codice (PR successiva, **pianificata**): modulo comune `:core:today` (la vista Oggi, da provare in JVM), `:core:brainshell` (guscio: accesso, schede Oggi/ERI/Impostazioni, da provare in JVM) e l'app `:app-ios-brain` (solo iOS, che **non potrà essere compilata** finché il Mac è spento). L'elenco delle prove da fare sul Mac sta nella sezione 6. Nessuna riga di codice in questa PR.

## 1. What Android ERI Brain does, and its iOS counterpart

| Android (`androidApp`) | iOS mechanism | State in this slice |
|---|---|---|
| Add a profile: QR (ZXing), `brain://add-profile` deep link, typed server + token, one-time pairing code (`POST /v1/app/pair`) | `core:onboarding` `OnboardingScreen` (common). QR: AVFoundation (§209). Deep link: `CFBundleURLTypes` for `brain` + SwiftUI `.onOpenURL` forwarded to the Kotlin router (a custom URL scheme needs no entitlement, so it works on a free account; universal links need Associated Domains = paid). | planned, unverified |
| Sign in with Pocket ID | `ASWebAuthenticationSession`, callback scheme `eri` (§209). The session intercepts the redirect: no URL type needed for it. Pass `oidcApp = "brain"` | exists since §209; to be wired, unverified |
| Profiles: switch, rename, remove, token rejected banner | `AccountSection`/`AccountDialogs`/`TokenRejectedBanner` (common, §209) in the Settings tab | planned, unverified |
| Sharing a profile between ERI apps | **Not possible** on a free account (needs a Keychain access group). Each iOS app pairs itself once. | out of scope |
| Today (`TodayScreen`, five «extras») | `:core:today` (common): the day from `GET /v1/agenda/widget` (section 3) | planned; the Android-target build and JVM tests are its only checks |
| Chat entry (the «ERI» tab, ERI Chat opens `brain://chat/<id>`) | The `ChatRoot` of `:core:chatui` inside the same app (ERI Chat on iOS is a separate app, but the screen is shared code); a brief line opens its conversation | planned, unverified |
| Notifications (UnifiedPush) | **Pull-first**, per the push design doc: refresh on foreground (and pull-to-refresh); local notifications later; APNs once the paid account exists. Nothing in this slice registers for push. | not started |
| Assist: side key, overlay pill, voice, device actions | section 2 | planned: Swift stub only |
| Device Agent (timers, calls, SMS, notification reading) | Out of v1 (SPEC §201). iOS exposes no equivalent of most of it; Shortcuts actions are the only route | not started |
| Widget (Glance), wake word, Android Auto | Home widget: section 2, phase 4. Wake word and CarPlay are out of v1 | not started |

## 2. The Assist on iOS

**There is no side-key assistant slot for third-party apps in most of the world.** Facts: Apple's developer documentation and press (Nov 2025) describe an
option to start a third-party voice assistant from the side button **only in Japan**, requiring an entitlement requested from Apple; the EU was *not* included at the time of those reports
([MacRumors, 2025-11-17](https://www.macrumors.com/2025/11/17/ios-26-2-iphone-users-eu-siri-replacement/), [AppleInsider, 2025-11-17](https://appleinsider.com/articles/25/11/17/ios-262-side-button-virtual-assistant-settings-were-actually-meant-for-japan)).
Whether the EU or other markets have been added since is **unverified** (one search, 2026-11-16). Plan as if the side button is Siri's everywhere outside Japan.

What iOS offers instead, from least to most work, with what each can and cannot do:

| # | Mechanism | Can | Cannot | Account | Source / status |
|---|---|---|---|---|---|
| 1 | **App Intents + App Shortcuts** (`AppShortcutsProvider`): «Talk to ERI», «Today» | Be invoked by voice through Siri («… ERI»), found in Spotlight, run from the Shortcuts app, **and bound to the Action button** by choosing the shortcut; open the app on a screen (`openAppWhenRun` / `OpenIntent`). Lives in the main app target. | Run the voice session by itself from the lock screen: the microphone session belongs to the foreground app. Siri phrases need the app name (**unverified**: the `AppShortcut` page does not say it; general knowledge) | free | `appintents/appshortcut` read 2026-11-16 (types and initialisers only) |
| 2 | **Control** (`ControlWidget`, button) in Control Center, Lock Screen and Action button | One tap from the lock screen: an `OpenIntent` opens ERI on a target view. Author-defined; can require device authentication. `perform()` must finish and save state before returning. | Read the token or call the server: the extension is a separate process and a free account has no App Groups/shared Keychain (**unverified**, the push doc's list). So it can only open the app. Needs the intent in both targets. | free, but each extension is another App ID (limit 10) and the 3-apps-per-device limit applies to apps | `widgetkit/creating-controls-to-perform-actions-across-the-system` read 2026-11-16; minimum iOS (18) **not stated on that page**, recalled |
| 3 | **Live Activity + `AudioRecordingIntent`** for the voice session | Show «ERI is listening» in the Dynamic Island / lock screen; the intent can start or stop a recording; **on iOS a Live Activity must run for as long as the app records in the background, or the recording stops**; a `LiveActivityIntent` can start an activity from a background control. 8 h on the island, up to 12 h on the lock screen; 4 KB total payload. | Network or location from the activity (its sandbox has none: the app or an ActivityKit push updates it); start it from nothing: the app must be in the foreground, or a `LiveActivityIntent` must run | free for local start; push-updated activity needs APNs (paid) | `appintents/audiorecordingintent` (iOS 18.0) and `activitykit/displaying-live-data-with-live-activities`, read 2026-11-16 |
| 4 | **Home-screen widget with data** (today's agenda, next task) | Glanceable Today next to the icons, tap opens the right tab | Fetch with the token without an App Group; refresh on demand (the system budgets timeline reloads: **unverified** here) | **paid** (App Group) | not read; not planned before the paid account |
| - | Side button as the assistant (Japan entitlement) | - | Anywhere outside Japan | - | press, see above; **unverified** for 2026 |

**Recommended order.**
1. **Phase 1 (this slice + the next one):** the Today/chat/settings app and the two App Shortcuts. They need no extension and no shared storage, cost days, and give three of the five entry points (Siri, Spotlight/Shortcuts, Action button). A Swift stub is planned (`AppShortcuts.swift`, **never compiled** until the Mac session). Whether App Intents work on a Personal Team without an entitlement is **unverified**: Xcode's Signing & Capabilities tab is the check.
2. **Phase 2:** a Control in a widget extension for the lock screen. It adds one tap from the lock screen; do it after the app is installed and used a week, to see whether the Action button is already enough.
3. **Phase 3:** voice in the background with a Live Activity. It depends on a real voice conversation having been run on a phone (§211 never ran one) and on adding the `audio` background mode, which §211 left out. Not before.
4. **Phase 4 (paid account):** widget with data, ActivityKit push, APNs.

Honest limit of all four: none of them lets ERI answer «from nothing» with the screen off and no tap. That is what the side key gives on Android and what iOS reserves for Siri (outside Japan).

## 3. The Today data source

Android's Today reads `GET /v1/app/today` (the server proxy of mem0-api `/v1/today`) plus five «extras». For iOS we read **`GET /v1/agenda/widget`** (SPEC §177.2) instead:

- the times are **formatted by the server** (`time`, `end_time` as local «HH:mm») and the events carry `start_ts`/`end_ts`: the client needs no time-zone code (there is no `kotlinx-datetime` in the catalog and none is added);
- it carries today's **brief** (`summary` + `conversation_id`): tapping the line opens that conversation in the chat tab, as the Android widget does;
- tasks (overdue and due today, at most 6, `tasks_more`), birthdays, reminders due today, weather line, and `errors[]` (sections that failed, the rest still shown).

Cost: no journal card and no finance/health/location cards (the five extras are left out of the first slice), and the widget endpoint is person-only (a service token is 403), which is what a paired phone holds. Ticking a task uses `POST /v1/app/tasks/<id>` (`BrainApi.updateTask`), optimistic with revert, like Android. Read in the code: the widget's task `id` is `ref or id` of the same rows `/v1/today` returns, and the route resolves `find_by_ref`; that they match end to end is **unverified** (the iOS list is read-only for a task with an empty id). The iOS client does **not** pass `device_id` to `widget()`: that would register the phone for a «today changed» push it cannot receive.

**Android is not refactored.** `TodayScreen`/`TodayViewModel` use `Toast`, `java.time`, `Inbox`, `AppContainer` and the extras. Moving them to common code would change Android behaviour for no gain to this slice, so `:core:today` is built for iOS first and Android keeps its own. They can converge later (the screen state, not the cards).

## 4. Modules

```
:app-ios-brain  (iOS only)  ──► :core:brainshell, :core:network
:core:brainshell (KMP+CMP)  ──► :core:today, :core:onboarding, :core:chatui, :core:designsystem, :core:network
:core:today      (KMP+CMP)  ──► :core:network, :core:designsystem
```

`:core:today` and `:core:brainshell` have an Android target, so their common code can be **compiled and unit-tested on Linux** (`testDebugUnitTest`); that is the only verification this slice can have. `:app-ios-brain` is iOS-only (like `:app-ios-chat`): `MainViewController`, the Keychain/UserDefaults wiring and the debug launch seam. Its Xcode project is generated by `generate-xcodeproj.rb` (a separate block from ERI Chat's).

## 5. Out of this slice

Voice in ERI Brain (§211 is wired to no screen yet), journal/finance/health/location cards, notifications, the Control and the Live Activity (sections 2.2 and 2.3), the Shortcut intents' compilation, the Task/Note apps (another PR), Android changes (none).

## 6. Not verified: checklist for the next Mac session

Everything iOS-specific will be unverified when it is committed. Tomorrow, on the Mac: (1) the iOS Kotlin tests of the new modules, (2) generate and build the Xcode project, (3) pair, open Today, tick a task, open the brief, (4) the Shortcut, (5) the free-account limits below. The exact commands are in SPEC §230.3 (written with the build PR).

Limits to check on the phone, not on paper: the free account allows **3 apps per device** and ERI Chat, ERI Note, ERI Task and ERI Brain make four, so installing Brain may mean removing one; whether a widget extension counts toward that cap is **unverified** (it does need its own App ID, limit 10).
