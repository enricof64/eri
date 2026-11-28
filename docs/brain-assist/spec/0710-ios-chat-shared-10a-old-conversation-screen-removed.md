## 710. iOS chat: the previous conversation screen is removed, the shared pane serves ERI Chat and ERI Brain's chat tab; ChatHome stays Android's (2026-11-28, branch `feat/ios-chat-home`)

Piece 10 (clean-up) of the merge of the two trees of `:core:chatui`, done before 8b because it is the part that follows from SPEC 700: the shared `ConversationPane` (through `ChatPane`) is the open-chat screen of ERI Chat for iOS, so the iOS conversation screen has no reason left to exist. It is also the screen of ERI Brain's chat tab now.

### 710.1 What went
`ConversationScreen`, `ConversationHeader`, `MessageList` (`ChatScreens.kt`, about 330 lines); `ComposerHost` (170); `ChatConversationExtras.kt` (207: the subtitle with the agent sheet, the read-only bar, the older-messages row); `extras/ExportUi.kt` (the export button); and the helpers only they used: `ReadAloudStopOnLeave`, `FocusToggleButton`, `LinkedFolderChips`, the composer's `ContextRing`, `pendingItems`, `approvalItems`. About 800 lines. The seam `-eriDevPane` and `ChatPaneSeam` are gone (the pane is the only screen).

### 710.2 What had to move into `ChatPane` first (found by reading what the deleted screens did, not by the tests)
- The unlock in front of an «Approve»: the old rows provided `LocalUnlockThen` over the host's unlock and offered no «Approve» (nor «Deny») when the host has no lock. `ChatPane` provides the same and passes null actions when `!canApprove`; without it the shared card would have decided without Face ID.
- The platform of the composer (`LocalComposerPlatform`: pickers, camera, dictation), the folder picker sheet, the one line for a pick that failed or a condense that failed, and the approval notice.
- A host with no composer controls (ERI Brain's chat tab): the pane offers no «Deep Search» chip (`ConversationPaneModel.deepSearchOffered`, true by default: Android is unchanged).

### 710.3 ChatHome on iOS is not done, on purpose (the decision the plan left open)
`ChatHome` takes every view model of Android's chat (history, conversation, artifacts, agents, studio, schedules, MCP, roster, needs-you, proposals, project folders, library, Code) and a `ChatHomePlatform` of 24 members (push, voice session, artifact viewer's web view, inline cards, Code extras, maps, PDF, work projects). iOS already draws each of those screens with the shared composables (the list is `HistoryPane`, the panels are Android's pages over the shared view models, the conversation is the pane); what `ChatHome` would add is the shell around them (the drawer routing and the dialogs), for the price of an iOS implementation of the 24 members. The shell is not where the two apps differ, so it is left as it is: `ChatRoot` and the side panel stay the iOS shell. Revisit if the drawer of Android is wanted on iOS (a product decision).

### 710.4 Tests and what is verified
The whole `:core:chatui` and `:core:brainshell` JVM suites, the klib iOS and the Android compile are green; the same suite on the iOS simulator. On the simulator (ERI Chat, fixture): the chat screens as in SPEC 700 (open chat, approvals, branches, streaming, queue, focus).

### 710.5 Not verified
ERI Brain's chat tab on the simulator (compiled and covered by the unit tests only: its Xcode project is generated on the Mac and was not run here); touch on the pane; the approval unlock with a real Face ID; Android parity screenshots were not re-recorded (the pane changes only by a default-true parameter).
