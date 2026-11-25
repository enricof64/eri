## 510. Android Chat: history pane and ERI Code mode screens move to the shared module (2026-11-25, branch `refactor/chat-ui-shared-2`)

Step 4 of the code-sharing audit (Chat, UI), second slice, after 508. No visible change on Android: the screens below were Android's own copy; they now live in `:core:chatui` `commonMain` (same packages, so `:app-chat` imports are unchanged) and `:app-chat` uses them from there. iOS does NOT draw them yet: the iOS chat list keeps `ChatScreens`/`ChatListUi`. Replacing the lighter iOS screens with Android's richer ones is a visible iOS change that cannot be checked from this server, so it is left for a session with a Mac.

### 510.1 What moved
- `HistoryPane` (the drawer: segments, agent chips, pinned/recent rows, row menu), `DrawerRouting` (+ `DrawerAgentsTab`), `CodeModesUi` (modes, plans, new-session form, model and reasoning pickers), `CodeP3Ui` (error texts, budget, cost, `ModelTag`, `PaidBadge`), `Dialogs` (confirm / project dialogs).
- Pieces cut out of bigger Android files so the above could move: `ChatOrbLink.kt` (orb link helpers and `ErrorBox` from `ConversationPane`), `ModelRows.kt` (`ModelRow`, `ReasoningChip`, `reasoningOptionLabel` from `Composer`), `CodeKit.kt` (`Section`, `ChoiceRow`, `Radio`, `ErrorBox(text)` from `CodeScreens`). They are public now (they were `internal`/`private` in `:app-chat`).
- `relativeTime` delegates to the shared `relativeAge`. `decimalComma()` is `expect/actual`: Android keeps the device-locale rule; iOS reads the `codeui_live_decimal_comma` text as `CodeLiveUi` already does.
- 2,369 lines leave `:app-chat/src/main/kotlin` (about 2,300 are moves; 69 added for the adapters).

### 510.2 Strings
- About 80 keys used only by the moved screens go to `composeResources` (`chat_strings*.xml`, en + it). `app-chat/tools/move_strings_to_chatui.py --ported=<file>` now treats every `R.string.x` of a just-moved file as a Compose use (a `when` returning `R.string.x` becomes a `StringResource`) and, when the Android text differs from the shared one, the Android text wins.
- Texts that changed on iOS because Android wins: `focus_on` («Hide the list (focus)» / «Nascondi l'elenco (focus)») and `focus_off` («Show the list» / «Mostra l'elenco»). The other 16 keys of the audit list (`export_markdown`, `offline_failed`, `settings_loading`, `feedback_intro`, `feedback_pending`, `chat_ctx_*`, `second_opinion_header`, `artifacts_sub`, `trash_*`) belong to screens that did not move in this slice; they keep both texts and take the Android one when their screen moves.
- `code_err_*` stay in `res/` as well: `MainActivity` shows them in notifications, where Compose Resources (suspend) cannot be read. `codeErrorStringRes` maps the same kinds to `R.string`.

### 510.3 Verified
- `:app-chat:compileDebugKotlin`, `:app-chat:testDebugUnitTest` (595 tests; `FormatStringUsageTest` and `ChatGreetingTest` read the new places), in the `android-dev` container.
- `:app-chat:recordParityShots` before and after: the 48 Android reference screenshots (conversation, new chat, list, mail cards, approvals, timeline, progress; light/dark, en/it) are byte-identical.

### 510.4 Not verified, left open
- iOS: no Kotlin/Native compile of `iosMain` (the new `DecimalComma.ios.kt`) and nothing seen on a simulator; `ios-build.yml` on CI is the check. `:core:chatui:testDebugUnitTest` does not compile on `main` either (`CodeLiveTest`, `CodeNewProjectTest`), so it was not used.
- No screenshot covers `CodeModesUi`, `CodeP3Ui` or `Dialogs`; no emulator run (per-app language and Compose Resources on Android were not seen).

### 510.5 Not moved, and why (the cascade)
`ConversationPane`, `MessageItem` and `ChatHome` need `Composer`, `VoiceUi`, `InlineApprovalCard`, `GroupedApproval`, `ChatContextRingUi`, `ReplyUi` first; `Composer` and the voice bar hold Android permissions, the camera and photo pickers (expect/actual to design). `CodeScreens` (1,800 lines) is tied to biometrics, activity-result launchers and `Toast`. `SettingsUi` needs `ChatSettings`/`ChatSettingsViewModel` (integer string ids, tested by id) and the container. Each is its own step; bottom-up order: `ReplyUi`, `AskCard`, `InlineApprovalCard`, `GroupedApproval`, `ChatContextRingUi`, `StepTimelineView`, then `Composer` with its expect/actual, then `MessageItem`, `ConversationPane`, `ChatHome`.
