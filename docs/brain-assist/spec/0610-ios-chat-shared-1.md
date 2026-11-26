## 610. ERI Chat for iOS draws the message rows of Android (2026-11-26, branch `feat/ios-chat-shared-1`)

`:core:chatui` holds two trees: the package `chat` (about 28,000 lines, born on Android: `ChatHome`, `ConversationPane`, `Composer`, `MessageItem`, the ViewModels) and the package `chatui` (about 18,700 lines, born on iOS: `ChatScreens`, `ChatController`, the panel areas). Both are `commonMain`; iOS draws only the second. This is piece 1 of the merge (the plan for the rest is in `_plans/ios-chat-shared-roadmap-20261126.md`): the row of one message. iOS keeps its own list, its approval cards and its composer; each row of the list is now Android's `MessageItem`. Android does not change: the reference screenshots of `:app-chat:recordParityShots` and `:androidApp:recordParityShots` are byte-identical before and after.

### 610.1 What moved
- `MessageList` in `ChatScreens` builds a `MessageActions` per row from the `ChatController` (copy, share, edit, reply, regenerate, read aloud, branch switch, feedback, cancel timer, open source, open artifact) and draws `MessageItem` inside `ReplySwipe`, like `ConversationPane`. The per-message rules stay the ones iOS had (`MessageRules.canEdit`, `showsSwitcher`, `ReplyQuote.canReply`, «Regenerate» only under the newest answer); a host without message actions (ERI Brain's Chat tab) still gets copy, share, regenerate and read aloud only.
- Artifacts: `ArtifactsHost` implements `InlineCardSlot` (`HostInlineCards`) over its sandboxed web views; `MessageActions.onOpenArtifact` opens its viewer. The other types are the shared `ArtifactCard` chip. `LocalArtifactCards` now carries the `ArtifactsHost`.
- `MessageActions.readingId` (new, default null) turns the read-aloud button into «Stop» while that answer is spoken (iOS only so far). `MessageItem` no longer crashes on an `ask` with no questions.

### 610.2 Deleted from iOS
`MessageRow`, `UserBubble`, `AssistantMessage`, `AnswerActions`, `waitingLabel`; `MessageActionsUi.kt` (branch switcher, quote block, reply chip, reply swipe and its maths, edit banner, row actions; `EditBanner`, `NoticeLine` and `HIGHLIGHT_MS` live on in `ChatNotices.kt`, the composer uses `ReplyChip` of `chat.ui`), `SourcesRow.kt`, `phone/TimerCard.kt`, `extras/AskCardUi.kt`, `extras/FeedbackUi.kt`, `approval/TurnTimelineView.kt`, `approval/TimelineStrings.kt`, `ArtifactCards`/`ArtifactChip`, `SentAttachmentChip`, and 29 strings (en + it) that nothing reads any more.

### 610.3 Deliberate differences
- iOS gains: the assistant's name and orb header with «reasoned» / «offline», the branch switcher on every message with siblings, «Tools used», the files and Code sessions the Code agent shared, the turn cost, tappable `[n]` citations inside the text, the live step line («Using X for 3 s»), background-task reports, copy under the person's own messages in ERI Brain's Chat tab, selectable text.
- iOS changes: the user's bubble is Android's (20/20/6/20 corners, 82% wide); the answer actions are Android's row (no «Copied» tick on the button: a line over the list says «Copied»); the «waiting» line is the shared one («Thinking…» without ERI's name); the step timeline is `StepTimelineView` of Android (the iOS `TurnTimelineView` is gone).
- Android: nothing visible. New optional parameter only.

### 610.4 Verified
- Linux (`eclipse-temurin:17`): `compileKotlinIosSimulatorArm64` and `compileTestKotlinIosSimulatorArm64` of `:core:chatui`, `compileKotlinIosSimulatorArm64` of `:core:brainshell`, `:app-ios-chat`, `:app-ios-brain`, `:app-chat:compileDebugKotlin`, `:androidApp:compileDebugKotlin`; `:core:chatui:testDebugUnitTest` and `:app-chat:testDebugUnitTest`.
- `recordParityShots` of `:app-chat` and `:androidApp` before (clean worktree of the base commit) and after: the 116 screenshots are byte-identical except the four `brain/notifications-*` ones, which print wall-clock times («00:46» then «01:25») and differ between any two runs.
- Mac (Xcode 26.6, simulator iPhone 17 / iOS 26.3): `:core:chatui:iosSimulatorArm64Test`, link of `ERIChatShared` and `ERIBrainShared`, `xcodebuild` of ERI Chat, and screenshots of the fixture chats `fx-long` (long Markdown, tables, sources, answer actions), `fx-branches` (switcher, quote, edit), `fx-ask` (question chips), `fx-artifacts` (inline card, chip); `fx-mail` only under the system notification alert (rendered, partly hidden).

### 610.5 Found on the way
`NSLog("ERIArtifact: %@", line)` in `IosArtifactWebView.log` crashed the debug build (`EXC_BAD_ACCESS` formatting a Kotlin string as `%@`) as soon as an inline card logged: now `NSLog` of the escaped line. Debug binaries only.

### 610.6 Not verified
- The live step line, the turn cost, shared-file and Code-session cards, background-task reports and the «Stop» read-aloud state are in no fixture and were not seen on iOS; the swipe-to-reply gesture, the feedback dialog and «Copied» were not exercised by touch (the simulator can be driven only by launch arguments here).
- ERI Brain's Chat tab: compiled and linked, not run.
- No real server, no device, VoiceOver and Dynamic Type not checked.
