## 700. ERI Chat for iOS draws Android's ConversationPane from the chat host (2026-11-28, branch `feat/ios-chat-pane`)

Piece 8a of the merge of the two trees of `:core:chatui` (SPEC 667 and 679 for the brain; plan `_plans/ios-chat-shared-roadmap-20261126.md`). Now that `ChatHost` hosts the shared `ConversationViewModel` (SPEC 679), Android's `ConversationPane` (header, messages, composer, the chat's menu) can be fed from it the way `ChatHome` feeds it on Android. `ChatPane(host)` (`chatui/ChatPaneHost.kt`) is that adapter. It is the screen of ERI Chat for iOS (`ChatPaneSeam.shared`, set by the app, true); `-eriDevPane NO` brings back the previous `ConversationScreen`, which stays in the code (and in ERI Brain's Chat tab, which keeps its plain bubbles) until 8b and the clean-up. First (8a) the pane was behind `-eriDevPane YES` and was compared state by state with the old screen; the slots below (8a-2) closed the gaps and the default was switched.

### 700.1 Contract
- `ChatPane` builds `ConversationPaneModel` from the host (`conv.state`, attachments, editing, reasoning, draft, `modelChoice`, approvals, Deep Search, thinking UI, the quote and its highlight) and `ConversationPaneActions` from the host's methods and the view model's (send, stop, load older, retry, reasoning option, Deep Search, model, second opinion, paid dialog, condense, show-thinking, attachments, edit and reply, reveal a quote, rename / pin / archive / move / export / delete of the chat, agent pick, answer card, approvals single and grouped, link folder). `MessageActions` is built from the platform's (copy, share, read aloud, sources, branch switcher, timers, reconnect). Rename, move and delete use the iOS dialogs.
- `ConversationPaneActions.onBack` (new, null by default: Android is unchanged) draws a back arrow before the title for a host with a list under the chat.
- `ChatRoot` reads `ChatPaneSeam.shared`; `-eriDevPane YES` sets it (`DevLaunchConfig`).

### 700.2 Slots: what the iOS screen had that the pane had no field for
`ConversationSlots` (new, in `ConversationPaneModel.slots`, null on Android) only adds things, unlike `ConversationExtras` (ERI Code's, which changes how the pane behaves): `banner` (under the top bar), `listTail` + `tailVisible` (the messages waiting to send; the list shows even with no message yet), `aboveComposer` (the error line a failure leaves, the unlock notice of an approval) and `focusMode` (the top bar and the chat's folders are left out; the iOS focus bar is the banner). What went through the slots or the existing fields:
- offline banner (`OfflineBanner`) and the queue (`PendingBubble` with «Send now» / «Cancel», in a list that is not reversed: `pendingTailItems`);
- focus mode; the linked folders (the pane's own `ChatFolderBar`, fed with the chat's or the new chat's folders, with the link and unlink actions);
- the error line and the approval notice; the artifact cards and the viewer (`LocalArtifactCards`), the thumbnails and the stored attachments of sent messages;
- the agent selector of the header (the roster, `pickAgent`), the starters of the empty chat, the voice chat button (the host's voice hook);
- mail cards and source chips draw as before (`LocalMailCards`, `LocalSourceOpener`).
Left on the old screen on purpose, for the clean-up: ERI Brain's Chat tab (no composer controls there: the pane would show a Deep Search chip it must not), and the iOS `ConversationScreen` itself.

### 700.3 Decisions
1. The default of ERI Chat for iOS is the shared pane; `-eriDevPane NO` is the way back for one more cycle, then `ConversationScreen`, `MessageList` and the screens' glue are deleted (piece 10).
2. `ChatHome` and the drawer are 8b: `ChatHomePlatform` (19 members) on iOS and a `ChatHome` for the drawer and the spaces. The pane alone does not need them: iOS keeps its list screen (`HistoryPane` over `ChatHost`) under it.
3. No behaviour of Android changes: `ConversationPaneActions.onBack` (null) and `ConversationPaneModel.slots` (null) are the only changes in the pane.

### 700.4 Tests and what is verified
The whole `:core:chatui` and `:core:brainshell` JVM suites, the klib iOS and the Android compile are green. On the simulator (fixture), the old screen and the pane side by side: an open chat, a branch chat, grouped approvals, a question card, the mail chat, a new chat, a chat sent from the launch arguments, the offline copy, the queue of a message written with no connection («Waiting to send», «Send now», «Cancel»), focus mode (screenshots in `/mnt/cache/appdata/brain-assist/shots-ios-chat-7e/pr8a-pane/` and `pr8a2-slots/`).

### 700.5 Not verified
No touch on the simulator (the pane's popup, the agent selector, the folder sheet, Send now, the back arrow); the source and artifact viewers opened from the pane; the voice chat button; a real server; Android parity screenshots were not re-recorded (`onBack` and `slots` are null there, the pane is unchanged).
