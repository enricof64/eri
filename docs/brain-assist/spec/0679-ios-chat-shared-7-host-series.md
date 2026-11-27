## 679. iOS Chat brain: the host derives its state from the shared view models, in four steps (step 1: the scope of the view models) (2026-11-27, branch `feat/ios-chat-vm-scope`)

Pieces 7d and 7e of the merge of the two trees of `:core:chatui` (table: SPEC 667; stores and `BackendHistorySource`: SPEC 671; the offline queue port: SPEC 678). A single change that moves the list and the conversation of `ChatController` onto `HistoryViewModel` and `ConversationViewModel` would touch about 25 UI files and 11 test files at once, with two sources of truth during the move. It is done in four small steps instead, each one green on the controller's existing tests, with no bridge: the controller **hosts** the view models and **derives** its state from them.

### 679.1 The four steps
1. **The scope of the view models (this section).** Both take an optional `scope`; null is what they used (a supervisor job on the main dispatcher), so Android is unchanged. The iOS host passes the scope it owns, so the controller's tests keep driving a test scope and need no main dispatcher.
2. The list: `ChatController` builds a `HistoryViewModel` (Projects included) and derives `ChatListState` from it; the list logic of the controller (search, filters, scope, agents, seen, pin / rename / archive / delete, the offline copy, refresh) goes.
3. The conversation: `ConversationViewModel` with the `OfflineQueue` of SPEC 678, `ComposerModel` as a view of the view model's state.
4. What is left (needs-you, the web and panel requests, attachments, folders, spaces) is renamed `ChatHost`, `ChatController.kt` is deleted, tests move with an old-to-new map in the PR.

### 679.2 Step 1: contract
`ConversationViewModel(..., scope: CoroutineScope? = null)` and `HistoryViewModel(..., scope: CoroutineScope? = null)` pass `scope ?: defaultViewModelScope()` to `ViewModel(CoroutineScope)` (lifecycle 2.10). `defaultViewModelScope()` is a `SupervisorJob` on `Dispatchers.Main.immediate`, or no dispatcher where there is no main one, which is what `viewModelScope` is. The scope is cancelled with the view model (`onCleared`), whoever made it.

### 679.3 Tests and what is verified
`ViewModelScopeTest`: both view models run in a given test scope, with no `Dispatchers.setMain`. The whole `:core:chatui:testDebugUnitTest`, the klib iOS of `core:chatui`, `app-ios-chat` and `app-ios-brain`, and the Android compile of `app-chat` and `androidApp` are green. No composable or string changed: the parity screenshots were not re-recorded.

### 679.4 Not verified
No simulator or phone: nothing uses the parameter yet.
