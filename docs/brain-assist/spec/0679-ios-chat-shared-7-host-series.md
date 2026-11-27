## 679. iOS Chat brain: the host derives its state from the shared view models, in four steps (step 1: the scope of the view models) (2026-11-27, branch `feat/ios-chat-vm-scope`)

Pieces 7d and 7e of the merge of the two trees of `:core:chatui` (table: SPEC 667; stores and `BackendHistorySource`: SPEC 671; the offline queue port: SPEC 678). A single change that moves the list and the conversation of `ChatController` onto `HistoryViewModel` and `ConversationViewModel` would touch about 25 UI files and 11 test files at once, with two sources of truth during the move. It is done in four small steps instead, each one green on the controller's existing tests, with no bridge: the controller **hosts** the view models and **derives** its state from them.

### 679.1 The four steps
1. **The scope of the view models (this section).** Both take an optional `scope`; null is what they used (a supervisor job on the main dispatcher), so Android is unchanged. The iOS host passes the scope it owns, so the controller's tests keep driving a test scope and need no main dispatcher.
2. The list: `ChatController` builds a `HistoryViewModel` (Projects included) and derives `ChatListState` from it; the list logic of the controller (search, filters, scope, agents, seen, pin / rename / archive / delete, the offline copy, refresh) goes.
3. The conversation: `ConversationViewModel` with the `OfflineQueue` of SPEC 678, `ComposerModel` as a view of the view model's state.
4. What is left (needs-you, the web and panel requests, attachments, folders, spaces) is renamed `ChatHost`, `ChatController.kt` is deleted, tests move with an old-to-new map in the PR.

### 679.2 Step 1: contract
`ConversationViewModel(..., scope: CoroutineScope? = null)` and `HistoryViewModel(..., scope: CoroutineScope? = null)` pass `scope ?: defaultViewModelScope()` to `ViewModel(CoroutineScope)` (lifecycle 2.10). `defaultViewModelScope()` is a `SupervisorJob` on `Dispatchers.Main.immediate`, or no dispatcher where there is no main one, which is what `viewModelScope` is. The scope is cancelled with the view model (`onCleared`), whoever made it.

### 679.5 Step 2: the list
`ChatController` builds a `HistoryViewModel` over `BackendHistorySource` (a subclass that enters a chat's own work space around the calls that act on it, and lists no projects) and **derives** `ChatListState` from it: `state` is a `DerivedStateFlow` (its `value` is computed on read, no collector has to run for it) of the controller's own conversation state, the view model's `HistoryState` and a small `ListExtra` (the failed-edit message, whether the last read failed for want of a connection, whether the list was ever read). What went from the controller (about 250 lines): the search debounce and job, `reloadList`, `byAgents`, the list read and its offline copy (`cachedList`, `listKey`), `markSeen`'s own flow, the optimistic edit, its rollback and the list jobs.
- `HistoryViewModel` gets four optional parameters, all with the old behaviour as default (Android passes none): `scope` (step 1), `describeLoad` (the host's «could not load» sentence for the first page), `loadOnInit` (the host decides when the list is read: `refreshList()`, as before) and `searchOffline` (a search with no connection reads the offline copy, cut by title and preview; the iOS controller did, Android's list did not).
- `BackendHistorySource` is open and has `acting(id, block)`, which the controller overrides to enter the chat's space (SPEC §404).
- Edits: pin, rename, archive, move and delete put the change on the controller's `ConversationBus` first (shown at once, as before) and then call the view model; a refusal comes back as a notice and does what `failedAction` did (the list is read again, the message stays under «action error»).
- What the last read says about the connection reaches the offline queue as before (`noteReachable`, `flushNow`), through a collector on the view model's state.
- Not changed on purpose: projects are not listed (the pane's project rows stay as they were on iOS: none); the view model asks for the pinned rows and for the first page together, and the controller's list source answers both with ONE call to the backend (the pinned rows are cut from it), so a refresh is one request as before.

### 679.3 Tests and what is verified
`ViewModelScopeTest`: both view models run in a given test scope, with no `Dispatchers.setMain`. The whole `:core:chatui:testDebugUnitTest`, the klib iOS of `core:chatui`, `app-ios-chat` and `app-ios-brain`, and the Android compile of `app-chat` and `androidApp` are green. No composable or string changed: the parity screenshots were not re-recorded.

### 679.4 Not verified
No simulator or phone: nothing uses the parameter yet.
