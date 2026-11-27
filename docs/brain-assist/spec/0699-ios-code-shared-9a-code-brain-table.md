## 699. iOS ERI Code brain: CodeController against CodeViewModel, and a CodeSource over a CodeBackend (2026-11-28, branch `feat/ios-code-shared`)

Piece 9 of the merge of the two trees of `:core:chatui` (plan `_plans/ios-chat-shared-roadmap-20261126.md`; the chat brain went first, SPEC 667 to 679). iOS runs `CodeController` (`chatui/code`, 1,261 lines, over `CodeBackend`) and its own screens (`chatui/code/*Ui.kt`, about 2,700 lines); Android runs `CodeViewModel` (`chat/code`, 1,959 lines, over `CodeSource`) and `CodeScreens` / `CodeModesUi` / `CodeTerminalUi` / `CodeP3Ui` (about 2,900 lines). This section is the table, the decisions and the cut; the only code is the adapter and the scope parameter, which change no behaviour.

### 699.1 What is already one thing, and what is not
- The model and the reducers are shared: `CodeLive`, `CodeReducer`, `CodeApprovals`, `CodePlans`, `CodeMode`, `CodeModelChoice`, `DiffParser`, `NewProjectFormLogic`. `OpenCode` (iOS) is Android's `OpenSession` «trimmed», as its own comment says; `CodeListState` is the sessions, loading and access of `CodeUiState`.
- The server side is shared too: `ApiCodeSource(repository, sections)` (commonMain, Android's) wraps the same `repository.code()` that `RepositoryCodeBackend` calls, so no new network adapter is needed. `CodeSource` is a superset of `CodeBackend`.
- Not shared: the state shape (iOS keeps one `StateFlow` per concern: `list`, `view`, `open`, `newSession`, `newProject`, `cli`, `pending`; Android keeps ONE `CodeUiState` with a page), and the screens.

### 699.2 Table: CodeController (iOS) against CodeViewModel (Android)
Legend as in SPEC 667: SAME = the Android view model has it; GAP-A = Android has it and iOS does not (iOS gains it); GAP-I = iOS has it and the shared view model does not; HOST = stays in the iOS host.

| CodeController | CodeViewModel | Class |
|---|---|---|
| `list` (`CodeListState`: sessions, loading, loaded, error, offline, access), `refresh`, `ensureLoaded` | `state.sessions/loading/error/access`, `probe`, `refresh` | SAME; `loaded` and `offline` are derived (first read done; a read that failed for want of a connection) |
| `view: OpenCode?`, `open`, `openSession`, `retry`, `closeSession`, `attach`, `detach`, the event stream and its reconnect | `state.open: OpenSession?`, `openSession`, `closeSession`, `home`, the stream, poll and approvals jobs, `OPEN_TIMEOUT_MS` | SAME (the iOS code was written from Android's) |
| `selectTab`, `loadDiff`, `browse`, `up`, `open(entry)`, `closePreview` (diff and files tabs) | `state.open.tab/diff`, `browseFiles`, `previewFile`, `downloadFileTo`, `filesSource()` | SAME for the data; files state is the screen's on Android, the controller's on iOS (`FilesState`): HOST until the screens are shared |
| `pick(kind)`, `removeAttachment`, `pending`, `attachNotices` (`ComposerTools`, `PendingAttachment`) | `pendingFiles`, `addPendingFile`, `removePendingFile`, `pickAttachmentWith` | different file types: iOS keeps a handle and reads at send, Android reads at pick time; adapt in the host |
| `changeModel`, `confirmPaidSwitch`, `cancelPaidSwitch`, `changeReasoning` | `state.open.models/paidSwitch/paidAdvisor`, the model chip functions | SAME; the advisor (SPEC 193) is GAP-A |
| `send(text)`, `abort`, `resume`, `decide(key, approve, remember, reason)` | `send` with the `!` direct command (`directExec`, SPEC 27.10), `abort`, `resume`, `decide` | SAME + GAP-A (direct commands, `compact`, `check`, `keep` / `discard`, merge, extend, visibility) |
| `loadPlanDocs`, `revokeNet`, `finish(action, connectionId)`, `changeMode`, `reviewPlan`, `confirmModeConsent`, `cancelModeConsent` | same names on `CodeViewModel` | SAME |
| `newSession` (`NewCode`), `openNew`, `closeNew`, `setPrivate`, `startOn(project)`, `openClone`, `editClone`, `startClone` | `state.form: NewSessionForm`, `newSession`, `editForm`, `pickProject`, `pickClone`, `pickWorkClone`, `pickSource`, forks (`toggleForks`, `cleanForks`) | SAME in intent, other shape; forks and drafts from an artifact are GAP-A |
| `newProject` (`NewProjectUi`), `openNewProject`, `selectNewProjectSpace`, `editNewProject`, `submitNewProject`, `decideNewProjectApproval`, `openCreatedSession`, `closeNewProject` | same names, same `NewProjectUi` | SAME (the type is shared) |
| `cli` (`CliView`), `openCli`, `retryCli`, `closeCli`, `attachCli`, `detachCli`, `deleteCli` | `state.cli`, `openCli(session)`, same | SAME |
| `notices` (`CodeNotice`) | `notices` (the same `CodeNotice` type) | SAME |
| `session(id)`, `notFound` | `NotFound` notice, `session` read inline | HOST |

### 699.3 Decisions
1. **The host derives its states from `CodeViewModel`**, as `ChatHost` does from the chat view models (SPEC 679): `list`, `view`, `newSession`, `newProject`, `cli` are derived from `CodeUiState`; the iOS screens keep their types for now, so every `CodeControllerTest` case stays and runs unchanged.
2. **`CodeBackend` stays** for the fixture and the tests; the real iOS app passes `ApiCodeSource(repository)` and a `CodeBackend` is only a way to feed a fake: `BackendCodeSource` (this section) makes the shared view model run over one.
3. **Android's screens are the end state** (SPEC plan, piece 9): once the host drives the shared view model, `CodeScreens` and its three companions replace `chatui/code/*Ui.kt`, iOS gaining the direct command, the advisor, forks and the terminal mirror. That is a UI change to be seen screen by screen on the simulator; it is not done here.
4. **Cut:** 9a (this section: table, adapter, scope parameter); 9b the host drives the view model, the iOS screens unchanged and the 57 `Code*Test` cases green; 9c the screens (one commit each: sessions list, open session, new session, new project, terminal), with screenshots; 9d deletion of `CodeController` and the iOS screens.

### 699.3b Finding that changes the order (read after the cut above)
Reading how Android draws an open session: `CodePage(vm: CodeViewModel)` draws only the sessions list, the new-session and new-project pages and the terminal mirror; **an open Code session is drawn by the chat's own conversation screen** (`vm.open(s.id, s)` on the conversation view model, SPEC 91: `ConversationPane` with the Code extras: `CodeChat`, `CodeAboveComposer`, `CodeHeader`, `CodeModesUi`, `CodeContextRing`). So the iOS Code session screens (`CodeSessionUi`, `CodeLiveUi`, `CodeChangesUi`, `CodeFilesUi`, `CodePlanUi`, `CodeApprovalUi`, about 1,900 lines) can only be replaced by Android's once iOS draws `ConversationPane` (piece 8 of the plan). Consequences, decided here:
- **9c and 9d wait for 8.** Doing 9b alone would need a mapping layer from `CodeUiState` / `OpenSession` to the iOS types (`OpenCode`, `NewCode`, `DiffState`, `FilesState`, `PlanDocsState`: same names, other packages, other fields) that 9c would throw away: it is not done.
- What can go now without that wait is the list, new-session, new-project and terminal-mirror part (`CodePage`): small and independent of 8 (a later step 9b').
- The order becomes 8, then 9 (9b' / 9c / 9d together), then 10; the plan's table said 9 depended on 7 only, which was wrong.

### 699.4 Tests and what is verified
`BackendCodeSourceTest`: the shared `CodeViewModel` lists and opens a session of the iOS fixture backend through the adapter, and what a backend does not offer throws. `CodeViewModel` takes an optional `scope` (null = the usual one), as the chat view models do (SPEC 679.2). JVM suite of `:core:chatui` and the klib iOS / Android compile of the apps.

### 699.5 Not verified
Nothing runs on a device or the simulator: the adapter is not used by any screen yet.
