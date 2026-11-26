## 620. ERI Brain for Android: Lavoro (Work and the project's Code) moves to the shared code (2026-11-26, branch `refactor/brain-step5-work`)

Step 5 of the `androidApp` code-sharing plan (`_plans/audit-androidapp-20261125.md`), after 601-606: the Lavoro shell, its screens and its view model leave `androidApp/ui/work` (5,311 lines in 17 files) for `:core:brainshell` (`work/`, package `io.github.enricof64.eri.brainshell.work`). Android draws them from there; what only Android can do stays behind a host.

### 620.1 What moved
- **State and rules**: `WorkViewModel` (it already took `BrainServices`, no `Context`), `WorkUi`, `Part`, `PickedFile`, `WorkNav` / `WorkState` / `WorkTab` / `ProjectTab`, `WorkMerge`, and the three requests (`WorkTicketRequest`, `WorkProjectRequest`, `WorkSectionRequest`).
- **Screens**: `WorkShell` (bar, top bar, chips of the work spaces, the back rule), Oggi, Progetti, Ticket (list, board, editor, the «Nuovo ticket» draft), ERI, Altro, the project page with all its tabs (Panoramica, Ticket, **Codice** with forge, PRs, CI, forks and the fork graph, File, Architettura, Mappe, Note, Documenti, Chat, Membri), the ticket sheet, «Nuovo progetto», the budget, goals and routines dialogs.
- **Strings**: 120 `work_*` keys from `res/` to the shared resources (it + en), plus `work_ok` (the two `android.R.string.ok`) and `work_budget_alert_pct`.
- **Tests**: `WorkShellTest` (navigation, merge of work spaces) is now a `commonTest` of `:core:brainshell`; the launcher-icon test stays in `androidApp` (`WorkLauncherTest`).

### 620.2 The host
`WorkHost` (with `LocalWorkHost`) is what the platform gives: `openWeb`, the hand-offs to ERI Chat and ERI Code, the «Nuovo ticket» drafts, the file picker, opening an attachment in another app, decoding a picture, the project's «File» browser, the locked web view of the architecture diagram, the maps pane. Every default is «the platform has none» and the screen leaves that out: no «Aggiungi» without a picker, no Architettura or Mappe tab without a web view, no «Membri / Ricordi / Diario / Sezioni» row in Altro without their screens (`WorkScreens`, a slot per personal screen, as `SectionScreens` of SPEC 605). `AndroidWorkHost` (`androidApp/ui/work`) is the old code, moved: the Intents, the pickers and the camera, the Downloads, the WebView, `CodeMapsPane`. A platform without a host (iOS today) compiles and shows the screens with those pieces missing.
- Small platform hooks as `expect/actual` in `:core:brainshell`: the short date («3 Dec»), the weekday of the kicker, the full-screen dialog properties (Android: also behind the system bars).
- Errors in words: `describeWorkError(ctx, e)` became `WorkErrorTexts`, read once in composition (the view model has no composition); the same words.
- Not `java.*` any more: `LocalDate` is kotlinx-datetime, the picture cache is a small LRU under a `Mutex`, the nonce of a request and the «saved» marker are the wall clock in nanoseconds, the idempotency key is `Uuid.random()`, the amounts are `formatDecimal`.

### 620.3 Differences, on purpose
1. «Cancel» / «OK» of the fork dialogs read the app's words (`work_cancel`, `work_ok`), not the system's: they follow the app language, not the device's.
2. Leaving «Altro → Membri» by any way (not only its arrow) closes the space the controller had opened; before, only the arrow did.
3. A platform with no host offers fewer things (620.2); Android's offers all.

### 620.4 Not moved
- `AndroidWorkHost`, `ArchitectureWebView`, `WorkLauncher` (Intent parsing), `TicketDraftStore` (SharedPreferences) and `WorkFiles` (the file browser of the project's «File» is `designsystem` `androidMain`, Android only) stay in `androidApp`: `androidApp/ui/work` goes from 5,311 lines to 576, `:core:brainshell` `work/` is 4,928.
- No `viewModel(key)` in common code (the multiplatform one is not published for iOS): `WorkShell` takes `viewModelFor`; Android passes `viewModel(key = "work-<id>")`, the default is `remember`.
- Work is not wired into the iOS app: it needs a host for the pickers and the web view first, and a place in the iOS shell (step 5b, SPEC 622).

### 620.5 Checked
- Parity: `2e22f2ce` (the «before», test-only: `WorkViewModel.preview` and `WorkParityTest`: the shell on two work spaces, Oggi, Progetti, Ticket, ERI, Altro, the project page on Panoramica, Ticket, Codice, Chat, Membri, and the ticket sheet; phone height and tall; it/en, light/dark) against this branch: **96 PNG, all byte-identical**. The ticket sheet (a Dialog) is in the shots.
- Docker `eclipse-temurin:17`: `:core:brainshell:testDebugUnitTest` (with `WorkShellTest` moved), `:androidApp:testDebugUnitTest` (the i18n baseline lost its two `ui/work` lines), `:core:brainshell:lintDebug`, `:androidApp:lintDebug`.
- iOS klibs on Linux: `:core:brainshell:compileKotlinIosArm64`, `compileKotlinIosSimulatorArm64`, `compileTestKotlinIosSimulatorArm64`, `:app-ios-brain:compileKotlinIosArm64` and `SimulatorArm64`.
- `scripts/spec-sections.py`.

### 620.6 Not checked
- No emulator or device: the pickers and the camera, an attachment opened in another app, a file saved to Downloads, the architecture WebView and the maps, the hand-off to ERI Chat, a rotation with the ticket sheet open (the view models still come from `viewModel(key)`), Back inside the shell.
- iOS: the two `actual`s of the dates and the full-screen dialog compile but have never run (`NSDateFormatter` templates); Work is not wired into the iOS app.
- Not in the shots: the dialogs of goals, routines, budget and forks, the board, the editor of a ticket, the draft prompt, «Nuovo progetto».
