## 562. ERI Brain for Android: Spazi and the shell move to `:core:brainshell` (2026-11-26, branch `refactor/brain-step3-spazi`)

Step 3 of the `androidApp` code-sharing plan (`_plans/audit-androidapp-20261125.md`), after 520 (strings, `BrainServices`) and 550-552 (Agenda, Oggi, Memorie). Method as before: the shared side grows to the superset of what Android does, Android draws the shared code, the Android copy goes. «Spazi» is Sistema → Spazi plus the «Modalità Lavoro» lens; «shell» is the frame of Brain (nav bar, rail, top bar, back row, transitions, the wide Oggi + ERI split) and its navigation model. No function removed on Android; iOS is not changed in what it shows (562.5).

### 562.1 What moved
- **`:core:network`** (`shared/spaces/WorkLens.kt`): `WorkLens` (the rules), `ShellKind`, `WorkLensStore`. `BrainServices` gets `workLens` (Android's `AppContainer` already had it). The three tests of the lens left `WorkShellTest` for `WorkLensTest` in `commonTest`.
- **`:core:brainshell` `nav/`**: `AppSection` + `SectionGroup` + `ALTRO_ORDER` (labels and blurbs are now `StringResource`), `ShellTab` / `ShellState` / `ShellNav` (Android's navigation model, pure), `SectionNav` (the deep-link bus), and `ShellFrame` with `ShellSlots`, `ShellOrb`, `ShellTopBar`, `ShellBackRow` and the private rail. `ShellNavTest` and `SecondBrainSpacesTest` moved to `commonTest` with them.
- **`:core:brainshell` `spaces/`**: `SpacesController` (was `SpacesViewModel`: scope and the error line come from the host), `SpacesScreen` (verbatim), `rememberSpaces`, `rememberWorkLens`, `WorkLensToggle`, `SecondBrainSpaces`.
- **`:core:brainshell` `sections/SectionKit.kt`**: `SectionCard`, `Pill`, `LeadingTile`, `DirectoryRow` (they were `androidApp/ui/sections/SectionKit.kt`) plus `SectionHeader` and `SnackMessage` (the toast, through the existing `rememberToaster`). Spazi needs them; every other Android section imports them from here now.
- **`androidApp`**: `HomeScreen` goes from 448 to 140 lines: it keeps the Lavoro-shell branch, the push banner, the deep-link requests, the Assist in the ERI tab and what each destination shows (`ShellSlots`). `ui/spaces/SpacesHost.kt` (26 lines) is the view model that keeps the controller for the life of the activity. Deleted: `ShellNav.kt`, `SectionNav.kt`, `SectionKit.kt`, `SpacesScreen.kt`, `SpacesViewModel.kt`, `SpaceShell.kt`, the local `NavOrb` (the shared one is its twin), and three unused helpers of `AppSections.kt` (`MoreIcon`, `SectionIcon`, `UnreadBadge`).
- **Strings**: 49 keys to the brainshell Compose resources, English and Italian (`section_*`, `group_*`, `spaces_*`); `androidApp/tools/move_strings_to_shared.py` has a new `--also REGEX` option for keys that are now named only by common code, and a fix: a second run truncated the target file it was appending to. Two keys the frame needs (`nav_today`, `nav_back`) stay in Android's `res/` for their non-Compose uses; the frame reads the iOS twins `shell_tab_today` / `shell_back` (same words).
- **`:core:designsystem`**: `NavOrb` ticks with `rememberLongPressTick` (Android: `LONG_PRESS`, what Android's own orb did; iOS: the same light impact as before), so Android's copy of the orb could go.
- **iOS** (`BrainShell`): its private `BackRow` and `TodayTopBar` and the 78 dp constant are the shared `ShellBackRow`, `ShellTopBar(start = 4.dp, end = 0.dp)` and `SHELL_NAV_BAR_HEIGHT`; two now-unused strings (`shell_bell`, `shell_profiles_and_settings`) are gone.

Lines in `androidApp/src/main/kotlin`: 1512 removed, 222 added (net -1290); 98 lines of Android strings removed; 150 lines of Android tests moved or removed. `:core:brainshell` and `:core:network` grow by about 1700.

### 562.2 Choices
- **The shell is a frame with slots, not Android's `HomeScreen` moved.** What differs per platform is what the destinations show (Android: Assist in the ERI tab, `SectionContent`, the Lavoro shell, push banner; iOS: the chat). `ShellSlots` takes those four lambdas; the layout, transitions, bar, rail and top bar are common.
- **`SpacesController` is not given a `ViewModel`.** Android keeps one in `SpacesViewModel` (same lifetime as before, and `WorkMore` still reads the same instance); iOS can own a controller with `remember`.
- **Names that look the same are not the same.** `brainshell.nav.ShellTab` / `ShellState` (Android's model, five tabs plus a sub-section of `AppSection`) live beside iOS's `brainshell.ShellTab` / `ShellState` / `MoreSection` (router with chat requests and invitations). See 562.5.
- `SectionNav`'s `nonce` is a counter, not `System.nanoTime()` (it only has to tell two equal requests apart; the bus lives on the main thread).
- The Back key is registered by the frame (`PlatformBackHandler`, composed only while Back has somewhere to go) instead of `BackHandler(enabled = ...)` in `HomeScreen`. It is declared before the content, as it was, but it is now added again each time the user leaves Oggi's root, so it sits above handlers registered earlier. The only one in that position is `MainActivity`'s (`adding`, the onboarding), which was already below `HomeScreen`'s and is enabled only while `HomeScreen` is not shown; the sections' own handlers (Agenda, `ListDetail`, Wiki) are composed inside the frame, after it. Not tried on a device.
- Android's `Throwable.short()` still gives the error line (`SpacesController` takes it as `describe`); `SectionViewModel` is untouched.

### 562.3 Differences, on purpose
1. Nothing visible on Android is intended to change. The parity shots (562.6) are the proof for the phone layout.
2. Dead code removed: `MoreIcon`, `SectionIcon`, `UnreadBadge`.
3. iOS: `BrainShell` shows Oggi's top bar and the back arrow through the shared composables; same pixels by construction (same modifiers, same words in both languages), not looked at on a device.

### 562.4 Not moved, and why
- **`MoreScreen` («Altro» grid) and `SectionContent`** stay in `androidApp/ui/sections/AppSections.kt`: the grid is the Android twin of iOS's `MoreScreen` (different order, different strings, the lens toggle, Task / Mappa / Grafo / Spazi tiles) and `SectionContent` maps an `AppSection` to Android screens that are not shared yet. Both belong to step 4 (sections).
- **The ERI tab** is `AssistScreen` (permissions, camera, voice service): platform, behind the `eri` slot.
- **The Lavoro shell** (`WorkShell`, `WorkShellTest` bar) keeps its own bar and top bar; it is step 5.
- **`BackHandler`-style system pieces, `PushManager`, `Inbox`, `TabRequest`** stay: they need Android or the Android container.

### 562.5 iOS
- iOS `BrainShell` does not use `ShellFrame` yet: its router (`ShellRouter`, `MoreSection`, `SETTINGS`, chat requests, pairing) and its chat tab are not on `AppSection` / `ShellSlots`. Joining them is a step of its own (map `MoreSection` to `AppSection`, put `ChatFull` in the `eri` slot, give Settings a slot), best done with the sections of step 4. Until then the shared shell has two navigation models, named alike.
- Compiled for iOS on this host with the Kotlin/Native klib tasks (562.6); not linked, not run.

### 562.6 Checked
- Docker `eclipse-temurin:17`: `:core:network:testDebugUnitTest`, `:core:brainshell:testDebugUnitTest`, `:core:designsystem:testDebugUnitTest`, `:androidApp:testDebugUnitTest`, `:androidApp:lintDebug`, `:core:brainshell:lintDebug`.
- `:androidApp:recordParityShots` on `origin/main` and on this branch, same day and one after the other (the shots print the date, so a run that crosses midnight differs): 68 PNG (today, agenda, agenda-week / month / detail, memories, memory-conflict, memory-chat, more, notifications, and the Today shots of 522; light / dark, en / it); 64 byte-identical, the 4 `notifications` differ only in the clock column (x 515-557), as in 520.
- iOS klibs, on Linux, no errors: `compileKotlinIosSimulatorArm64`, `compileKotlinIosArm64`, `compileTestKotlinIosSimulatorArm64` and `compileCommonMainKotlinMetadata` for model, network, store, sync, designsystem, assist, brainshell, today, chatui, notes, tasks, onboarding, phone, messaggi, and `:app-ios-{brain,chat,note,task}` (the two warnings in `BrainShell.kt` were there before).
- No other class implements `BrainServices` (only `AppContainer`), so `workLens` needed no fake. The new public `SectionCard` / `Pill` do not shadow the designsystem ones: no file of `brainshell.sections` used them, and every Android file that uses them imports the shared one by name.
- `scripts/spec-sections.py`.

### 562.7 Not checked
- No emulator: Back key, deep links into a section, the rail and the wide Oggi + ERI split (≥ 600 / ≥ 900 dp), the long-press haptic of the orb, the Lavoro shell opening from a link, Spazi against a real server (member dialog, rename, create). The parity shots cover the phone layout with the bar, not the rail.
- iOS: no link, no simulator; `ShellTopBar` and `ShellBackRow` on a device.
