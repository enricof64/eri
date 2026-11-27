## 671. iOS Chat brain: device stores on the key-value storage and a HistorySource over a ChatBackend (2026-11-27, branch `feat/ios-chat-7b`)

Piece 7b of the merge of the two trees of `:core:chatui` (table and cut in SPEC 667). The shared view models (`ConversationViewModel`, `HistoryViewModel`) need a `HistorySource` and four device stores; on Android they come from `app-chat` (SharedPreferences), on iOS nothing built them. This piece adds what iOS needs to build them, in commonMain. **Nothing uses it yet**: no screen, no controller and no Android code changes (7d and 7e wire it).

### 671.1 Contract
- `KvOutboxStore`, `KvSeenStore`, `KvReasoningStore`, `KvChatPrefsStore` (`chat/data/KvChatStores.kt`): the interfaces `OutboxStore`, `SeenStore`, `ReasoningStore`, `ChatPrefsStore` over `KeyValueStorage` (UserDefaults on iOS), one JSON value per store, a prefix (the profile id) keeps profiles apart. A damaged value reads as empty. `KvSeenStore` keeps the 500 newest times and the baseline of the first opening, as `KeyValueChatSeenStore` does for the controller.
- `BackendHistorySource(backend: ChatBackend)` (`chatui/BackendHistorySource.kt`): `HistorySource` answered by a `ChatBackend`, for the development fixture (the simulator without a server) and the fakes of the tests. The real app uses `ApiHistorySource(repository)`, which already exists. One page of the list (no paging cursor), no category counts, project and offline-turn writes throw `UnsupportedOperationException`, the rest maps one to one. The query goes back to the segment and extra category it came from (the inverse of `ChatListView.query`); pinned and project filters are applied to the rows here.
- `ChatBrain` (the factory that builds both view models) is **not** in this piece: it needs the answers to the open decisions of SPEC 667.4 (offline, spaces, approval gate), so it comes with 7c.

### 671.2 Tests and what is verified
`KvChatStoresTest` (survives a new store over the same storage, profiles apart, empty outbox leaves no key, damaged value, seen bounded and newest-wins, reasoning per conversation, show-thinking tri-state) and `BackendHistorySourceTest` (list, segment, pinned/unfiled, get and patch, unsupported). Linux: `:core:chatui:testDebugUnitTest` (whole module), Android and iOS klib compile of the apps that depend on it.

### 671.3 Not verified
Nothing runs it on a device: it is unused code until 7d.
