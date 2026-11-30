## 678. iOS Chat brain: an optional offline queue port in ConversationViewModel (2026-11-27, branch `feat/ios-chat-7c`)

Piece 7c of the merge of the two trees of `:core:chatui` (table and cut: SPEC 667.4, device stores: SPEC 671). SPEC 667 found that the only real divergence left between iOS' `ChatController` and Android's `ConversationViewModel` is the offline queue: iOS keeps the messages written without a connection on the device, shows them as «waiting to send» and delivers them one at a time when the server answers (SPEC 392); Android hands such a message back to the composer (or answers it on the phone with the borrowed model). The owner's decision: iOS keeps its visible queue, so the shared view model gets an optional port for it. Spaces and the approval gate need no change in the view models (the host enters a space around `open`/`newChat`, and the unlock is done by the screen before `decideApproval`, as on Android).

### 678.1 Contract
- `OfflineQueue` (`chat/conversation/OfflineQueue.kt`): `pending`, `reachable`, `accepts()`, `noteReachable`, `live`, `settled`, `adopt`, `reconcile`, `hasWaiting`, `queue` (before trying, and after a failed try with «maybe sent»), `cancel`, `retry`, `flushNow`. iOS' `OfflineModel` implements it (the methods were already there; only `override` was added).
- `ConversationViewModel(offlineQueue: OfflineQueue? = null)`. **Null (Android) = nothing changes**: every new line is guarded by it. With a queue:
  - a message that can wait (no files, not an edit, not a card answer, `accepts()`) is made a `PendingMessage` and kept as «live» from the moment it is sent; when the server is known to be unreachable, the chat on screen is the offline copy, or earlier messages of the chat still wait, it goes to the back of the queue with no attempt and no bubble (the queue draws it);
  - if the send fails for a network reason the message is queued (`sent = true` when the text frame had left, so it is looked up before it is sent again), the bubble is taken back and nothing is handed back to the composer; the outbox is not used at all;
  - `settled` on a `Done` or a refused turn, `adopt` once the chat exists, `reconcile` + `noteReachable(true)` on every page loaded from the server, `noteReachable(false)` when a chat opens from the disk copy;
  - the offline copy of a chat accepts new messages (`canQueueHere`) as `ChatController.canQueue` does; a new chat queues under a `draftKey` renewed by `newChat()`, with the project, agent and folders as its create request.
- Not in this piece: `cancelPending`, `retryPending`, `pendingHere` and the sync of a queued message into an open chat (`offlineSettled`) stay in `ChatController` until 7e wires the host.

### 678.2 Tests and what is verified
`OfflineQueueViewModelTest` (queued without trying and without a bubble; queued after a failed try with the bubble taken back; a new chat under its draft key; live then adopt then settled on the normal path; the offline copy takes messages; no queue = the offline copy still refuses). The whole `:core:chatui:testDebugUnitTest` (including the Android view model tests) is green, and the klib iOS and Android apps compile. Android: no composable or string changed, every new branch is behind `offlineQueue != null`, so the parity screenshots were not re-recorded.

### 678.3 Not verified
Nothing runs it on a simulator or phone: no host passes a queue before 7e.
