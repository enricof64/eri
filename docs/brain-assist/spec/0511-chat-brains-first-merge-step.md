## 511. The two chat brains: first merge step, and why the rest waits for a Mac (2026-11-25, branch `refactor/chat-controller-ios-merge`)

SPEC 507 left `ChatController` / `CodeController` (iOS) and `ConversationViewModel` / `CodeViewModel` / `HistoryViewModel` (Android) in the same module. This step merges what can be merged and verified without a Mac, and records why the rest cannot.

### 511.1 Merged (one implementation, both hosts)
- `ApprovalDecider` (`chatui/approval`): the decision of ONE approval card (sending, call, confirmed or failed, error label). `ConversationViewModel.decideApproval` and `ChatController.decideApproval` both call it, as they already did `ApprovalBatchRunner` for groups. The unlock before an approve stays the host's (iOS only).
- `ReattachPolicy` (`chat/conversation`): tries and pauses of the re-attach after a socket closed mid-turn (3 tries, 1 s, 2 s, 4 s). `ConversationViewModel.REATTACH_TRIES` is kept as an alias.
- Unit test `ApprovalDeciderTest`.

### 511.2 Not merged, and why
Folding `ChatController` into `ConversationViewModel` (or the other way round) is not a refactor of one class: the two have different seams.
- Transport and data: the controller talks to `ChatBackend` (spaces in the hello, `OfflineModel` queue of pending messages, `ComposerModel`, `MessageDrafts`, mail cards, device tools); the view model takes `HistorySource`, `ChatCache`, `ConversationBus`, `OfflineChat`, `OutboxStore`, `PhoneTimer`, each with an Android implementation and no iOS one.
- State: the controller owns the chat list, spaces, work chats, folders, focus and `ChatScreenState`, which every shared screen reads; the view model owns only the open conversation.
- Features only Android has (and iOS would gain): outbox re-send (SPEC 16.8.1), server restart back-off (SPEC 217), timers, voice bridge, MCP and Studio hooks.
- Features only iOS has (and Android would need to keep): spaces and work chats, `ComposerModel`, the offline pending-message queue as UI state.

The shape to aim for is `ChatController` = list + spaces + composer on top of one `ConversationViewModel` per open chat, with `ChatBackend` implementing `HistorySource` / the connect lambda. Each seam above is a step of its own; every step changes iOS behaviour and cannot be run here (Kotlin/Native for iOS needs macOS), so they are left for a session with the Mac.

### 511.3 Pre-existing problem found
`:core:chatui:testDebugUnitTest` does not compile on `main`: `CodeLiveTest.kt:154` (`CodeApprovalUi` unresolved) and `CodeNewProjectTest.kt:167` (local `object : CodeBackend by ... .apply {}` syntax). Not touched here.
