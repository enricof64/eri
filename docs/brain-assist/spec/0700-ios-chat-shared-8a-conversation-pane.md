## 700. ERI Chat for iOS draws Android's ConversationPane from the chat host (behind a debug seam) (2026-11-28, branch `feat/ios-chat-pane`)

Piece 8a of the merge of the two trees of `:core:chatui` (SPEC 667 and 679 for the brain; plan `_plans/ios-chat-shared-roadmap-20261126.md`). Now that `ChatHost` hosts the shared `ConversationViewModel` (SPEC 679), Android's `ConversationPane` (header, messages, composer, the chat's menu) can be fed from it the way `ChatHome` feeds it on Android. `ChatPane(host)` (`chatui/ChatPaneHost.kt`) is that adapter. It is **not the default yet**: the iOS `ConversationScreen` stays, and `-eriDevPane YES` (`ChatPaneSeam.shared`) opens a chat in the shared pane, so the two can be compared state by state on the simulator before the switch.

### 700.1 Contract
- `ChatPane` builds `ConversationPaneModel` from the host (`conv.state`, attachments, editing, reasoning, draft, `modelChoice`, approvals, Deep Search, thinking UI, the quote and its highlight) and `ConversationPaneActions` from the host's methods and the view model's (send, stop, load older, retry, reasoning option, Deep Search, model, second opinion, paid dialog, condense, show-thinking, attachments, edit and reply, reveal a quote, rename / pin / archive / move / export / delete of the chat, agent pick, answer card, approvals single and grouped, link folder). `MessageActions` is built from the platform's (copy, share, read aloud, sources, branch switcher, timers, reconnect). Rename, move and delete use the iOS dialogs.
- `ConversationPaneActions.onBack` (new, null by default: Android is unchanged) draws a back arrow before the title for a host with a list under the chat.
- `ChatRoot` reads `ChatPaneSeam.shared`; `-eriDevPane YES` sets it (`DevLaunchConfig`).

### 700.2 What the shared pane has that the iOS screen lacks, and the reverse
- The pane gains over the iOS screen: the agent selector in the header, the chat popup (context ring window, pin, archive, move, rename, export, delete, show thinking), the starters of the empty chat, the greeting by name, the scroll-to-bottom button, the paid-model dialog inside the pane.
- The iOS screen has what the pane has no slot for, to be added through slots before the switch (the open items of 8a): the **offline banner** and the **queue of messages waiting to send** (`pendingItems`, `OfflineBanner`), **focus mode** (`FocusBar`), the **linked folders chips and the folder sheet**, the **error line** above the composer, the **mail card registry**, **artifact cards and the artifact viewer**, the **source viewer** and the **voice chat** hook. Each is a slot of `ConversationExtras` (`listTail`, `aboveComposer`, `header`) or a new optional parameter; none exists yet.

### 700.3 Decisions
1. The switch of the default is its own step (8a-2) after the slots exist, with screenshots of each state side by side; the seam stays until then.
2. Android's `ChatHome` and the drawer are 8b: `ChatHomePlatform` (19 members) on iOS and a `ChatHome` for the drawer and the spaces. The pane alone does not need them: iOS keeps its list screen (`HistoryPane` over `ChatHost`) under it.
3. No behaviour of Android changes: `onBack` is the only change in the pane.

### 700.4 Tests and what is verified
The whole `:core:chatui` JVM suite, the klib iOS and the Android compile are green. On the simulator (fixture, `-eriDevPane YES`): an open chat with tables and sources, the grouped approvals, a branch chat, a question card, the mail chat, a new chat and a chat sent from the launch arguments draw in the shared pane (screenshots in `/mnt/cache/appdata/brain-assist/shots-ios-chat-7e/pr8a-pane/`).

### 700.5 Not verified
The default screen is not switched; the open items of 700.2 are not drawn in the pane; no touch on the simulator (a tap on the pane's popup, the agent selector or the back arrow was not exercised); Android parity screenshots were not re-recorded (`onBack` is null on Android, the header is unchanged).
