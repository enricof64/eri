## 750. iOS ERI Code, step C1: the sessions list, the new session, the new project and the terminal mirror are Android's `CodePage` (2026-11-29, branch `feat/ios-c1-code-page`)

Step 9b' of SPEC 699 (called C1 in the plan after SPEC 710): the Code area of the side panel stops drawing its own list, new-session, new-project and terminal pages
and draws Android's `CodePage` over the shared `CodeViewModel`. Only an OPEN session is still iOS's `CodeController` and its pages (step C2 moves it into the chat pane).

### 750.1 What changes
- `CodeArea(controller, vm)`: with no session open it draws `CodePage(vm, onClose, onOpenSession)` inside `LocalCodeHost provides IosCodeHost(...)`; with one open, `CodeSessionPage(controller)` as
  before. A tap on a session calls `controller.openSession(id)`; a session just created by the new-session page (the view model's `open`) is handed to the controller
  and the view model lets go of it (`closeSession`). Back from a session shows the page again, which reads the list again.
- `ChatFull.codeArea`: the view model is `CodeViewModel(ApiCodeSource(repository) { repository.sections() }, …)` for the real app and `CodeViewModel(BackendCodeSource(FixtureCodeBackend()), …)` for the fixture (the same
  fixture backend as the controller's). A Code row of the chat list with a `cli:` id opens the terminal mirror through `vm.openCli`.
- `IosCodeHost` (what the shared screens ask of the platform): a notice line for a toast, the clipboard, links (`openHttps` only https), the Face ID / passcode gate in front of an approval (`ApprovalGate`: no lock or no gate = never
  approved), the chat pane's approval card for «New project»'s approval, no system back (every page has its «‹»), no approver app.
- The view model's notices (`codeNoticeTexts`) appear on the panel's notice line; the controller's «session not found» (404) too.
- Gone from iOS: `CodeNewUi`, `CodeNewProjectUi`, `CodeCliPage`, the list and its rows in `CodeArea`, and from `CodeController` the list (`list`, `refresh`, `ensureLoaded`), the new session and clone (`openNew`, `startOn`, `openClone`, …), the new project (`openNewProject`, …) and the
  terminal mirror (`openCli`, …), `NewCode`, `CloneForm`, `CodeListState` and the clone rules of `CodeRules`. `CliView` stays (the view model's own type), as do `CliSessionRow`, `CliTranscript` and `CliDeleteDialog` (Android's page uses them).
- iOS gains what Android's pages have: forks, drafts from an artifact, the source picker (local folder, clone, work project), the terminal's delete.

### 750.2 Tests
`IosCodeHostTest` (new): the gate (unlocked runs, refused or cancelled or no lock or no gate never runs), the notice, only https links, the clipboard. `CodeControllerTest`: the list, access and new-session tests are removed with their code (the shared view model has them:
`CodeViewModelTest.newSessionDefaultsAndCreate`, `newProject*`, `CodeForksTest`, `CodeArtifactSendTest`); the other 24 stay. `CodeNewProjectTest` (12) and `CodeCliControllerTest` (6) tested the controller's copies and go with them. `BackendCodeSourceTest` stays.

### 750.3 Not verified
On the simulator: see the PR description (the Mac was out of reach for part of this step). Touch on the pages; a real server.
