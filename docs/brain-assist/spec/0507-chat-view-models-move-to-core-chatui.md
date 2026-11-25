## 507. The chat view models live in `:core:chatui` (2026-11-25, branch `refactor/chat-controller-merge`)

Audit step 5 (`audit-condivisione-codice-20261125`): the chat brain existed twice, and Android's copy was the superset. The first half is done: the Android view models and everything they need are now common Kotlin in `core/chatui/commonMain`, under the same package names, so `:app-chat` imports are unchanged and iOS can reach the superset.

### 507.1 What moved (no behaviour change)
- `HistoryViewModel`, `HistoryModel` (filter, state, trash, convert/merge), `HistorySource`, `ConversationBus`.
- `ConversationViewModel` with `ChatModels`, `Outbox`, `PhoneTimer`, `DeferredClockTimers`, `ChatPrefsStore`, `ReasoningToggle`, `MailCardsViewModel`, `ConversationOpen` (`OpenPhase`, `OpenTrace`), `OfflineChat`, `LocalBrain`, `PendingQueue` (interface, in-memory queue, `PendingSync`), `VoiceChatBridge`, `ChatFocus`.
- `CodeViewModel` with `CodeChat`, `CodeFold`, `ArtifactToCode`.
- New: `ReasoningMigration.levelToMigrate` (the pure rule `ChatSettings` used to hold; `ChatSettings.levelToMigrate` delegates).

### 507.2 What stays Android, hooked to the shared code
- `FilePendingQueue` (java.io) in `:app-chat`.
- `CodeAttachments.kt`: `pickAttachment` (content provider), `downloadShared`, `downloadFile` (OutputStream/Uri), `loadAttachmentImage` (Bitmap) are extension functions over the shared `CodeViewModel`, which now offers `pickAttachmentWith`, `downloadSharedTo`, `downloadFileTo` and `attachmentBytes`. `AttachmentTooLargeException`, `readCapped` and `decodeSampled` are there too.

### 507.3 Common-Kotlin replacements
`java.util.UUID` to `kotlin.uuid`, `System.currentTimeMillis` to `kotlin.time.Clock`, `LinkedHashMap(accessOrder)` to a small LRU, `MutableList.replaceAll` to an index loop, `String.format` of the two positional conversions to a regex replace, `System.nanoTime` to `TimeSource.Monotonic`. `:core:assist` is now a `commonMain` dependency of `:core:chatui` (it was `iosMain`) for the voice state types.

### 507.4 Not done
`ChatController` / `CodeController` (iOS) are not rewritten on top of these view models: that needs an iOS build to verify, so the two brains still coexist, now in the same module, which is the precondition for folding one into the other.
