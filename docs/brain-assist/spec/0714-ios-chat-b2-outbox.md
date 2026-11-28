## 714. iOS chat step B2: the outbox covers what the queue cannot keep, persistent outbox and chat preferences (2026-11-28, branch `feat/ios-chat-b2`)

With the offline queue on (ERI Chat on iOS), a message the queue cannot keep (one with a file, an edit, the answer to a question card,
a picture request) was in neither the queue nor the outbox: if the socket died after the send and the app was killed, the text was lost.
Now it goes in the outbox, and the outbox and the «show thinking» preference are persistent on iOS. Android is unchanged.

Not done, on purpose: `KvSeenStore` is NOT adopted (its keys differ from `KeyValueChatSeenStore`: switching would reset every «unread» mark;
a migration is a separate step); no change to the queue itself, to `PendingStore` or to the temporary chat (713).

### 714.1 Contract

- `ConversationVmSend`: `outboxPut` runs when `record == null || queue == null`. `record` is the queue's own copy of a message (no file, no
  edit, no card answer, no picture request): when it exists the queue keeps it and the outbox does not (no double send). Without a queue
  (Android) `record` is always null, so the behaviour is the same as before.
- After a restart the existing `settleOutbox` decides, as for Android: stored = forget; text only and young = send again with the SAME turn id;
  with files or too old = text handed back in the composer.
- `ChatHost` takes `outboxStore` and `chatPrefsStore` (memory by default). `rememberChatHost` builds `KvOutboxStore` and `KvChatPrefsStore`
  over the device storage and profile id of `OfflineStores` (ERI Chat); without them (ERI Brain's Chat tab) they stay in memory.
- Keys: `chat-outbox-<profile>` and `chat-prefs-show-thinking-<profile>`; apart from `eri.chat.pending.v1.<profile>` (queue) and
  `eri.chat.seen.*` (seen marks).
- The temporary chat (713) gets none of these stores: `newTemporaryChat` takes only the connection. Covered by test.

### 714.2 Tests and what is verified

`OfflineOutboxViewModelTest` (file, edit, card answer, picture request: outbox and not queue; plain text: queue and not outbox; no queue:
outbox as before; unreachable at send: no outbox, files back; app killed: edit sent again with the same turn id, file text handed back; keys).
`TemporaryChatIsolationTest` (persistent stores untouched). JVM `:core:chatui:testDebugUnitTest` green; klibs of `:core:chatui` (sim, device,
test), `:app-ios-chat`, `:app-ios-brain` compile on Linux. NOT verified: the iOS app on screen (UserDefaults, kill and reopen) and the link.
