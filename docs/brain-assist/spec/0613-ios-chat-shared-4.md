## 613. ERI Chat for iOS draws the chat list of Android (2026-11-26, branch `feat/ios-chat-shared-4`)

Piece 4 of the merge of the two trees of `:core:chatui` (plan in `_plans/ios-chat-shared-roadmap-20261126.md`; pieces 1-3 are SPEC 610-612). The chat list was written twice: `HistoryPane` (Android, the drawer) over `HistoryState`, and `ChatListScreen` + `ChatListUi` + `ChatListFilterBar` + `AgentFilterUi` (iOS) over `ChatController`. iOS now draws `HistoryPane`; `ChatListScreen` is a thin host that maps `ChatListState` to `HistoryState` and the controller to `HistoryPaneActions`.

### 613.1 What moved
- `ChatListHost.kt` (iOS, replaces the old `ChatListScreen`): builds the `HistoryState` (pinned / recent split with `ChatListSections`, the space filter, the unread baseline), maps every action to `ChatController` (segments, agent chips, scope, search, pin, archive, rename, delete, move), keeps the rename / delete / move dialogs and the pages Archive, Trash and Settings.
- `HistoryPane` got four optional parameters whose defaults are what Android does today: `tiles` (replaces the six navigation tiles; iOS passes its panel tiles), `listHead` (first list item: offline banner, messages waiting, action error), `canMove` (when a row offers «Move to project»), `anonymousAvatar` (a person glyph instead of «?» when no name is known). `onOpenSchedules` and `onOpenTrash` of `HistoryPaneActions` may be null (no entry).
- `ChatController.unreadBaseline`.

### 613.2 Deleted from iOS
`ChatListUi.kt`, `ChatListFilterBar.kt`, `AgentFilterUi.kt`, the list screen, search field, empty state and row of `ChatScreens.kt` (about 700 lines), and 35 strings that only they read (en + it).

### 613.3 Deliberate differences
- iOS gains: the orb header, the five segments All / Chat / Voice / Code / Agents in one pill, row icons per kind, the highlighted search match, the lock for read-only chats, the project chip of work chats, long-press menu, counts of categories in the search filters, the avatar menu.
- iOS changes: search opens from the magnifier (was an always visible field); the header «+» and the ⋮ menu are the «New chat» button and the avatar menu at the bottom; the empty list is a line of text (no hero orb and button); the space marker under a row is the chip of the project row; no «load more» (the controller loads the whole list); the avatar shows a person glyph (iOS knows no name).
- Android: nothing visible; the 224 reference screenshots of `:app-chat` and `:androidApp` are byte-identical to the base commit except `brain/notifications-approvals-light-en` (prints the clock).

### 613.4 Verified
- Linux: iOS klib compile of `:core:chatui` (main and test), `:app-ios-chat`, `:app-ios-brain`; Android compile of `:app-chat` and `:androidApp`; `:core:chatui:testDebugUnitTest`; `recordParityShots` base vs branch; `i18n-check`, `spec-sections`.
- Mac (Xcode 26.6, iPhone 17 / iOS 26.3): `:core:chatui:iosSimulatorArm64Test`, link, `xcodebuild` of ERI Chat, screenshots of the fixture list (light, dark, en, it).

### 613.5 Not verified
- Anything that needs a touch: search, segments, agent chips, row menu, rename / delete / move, pull of Archive / Trash / Settings, avatar menu.
- Offline banner and waiting messages, needs-you card, the web request, a list with no panel (ERI Brain's Chat tab: compiled and linked, not run). The Italian shots were taken but not looked at one by one; no device, VoiceOver, Dynamic Type.
