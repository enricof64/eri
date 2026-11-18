## 381. ERI Chat iOS: edit a sent question, branch switcher, quoted reply (2026-11-18, branch `feat/ios-chat-messages`)

Rows 1, 2, 4 and 9 of the iOS parity gap table (`docs/design/2026-11-16-ios-parity-chat.md`, "Update 2026-11-18"): the message actions
that ERI Chat for Android has had for a while (`MessageItem.kt` `MessageActions` / `BranchSwitcher`, `ReplyUi.kt`, SPEC §350). **No server
change**: `parent_id` and `reply_to` on the `text` frame and `POST …/branch` already exist; iOS only did not call them.
Not done on purpose: read aloud (separate work), editing a question's attachments (as on Android, the new turn carries none),
paging older messages on iOS (see 381.3).

### 381.1 Contract

- **Where.** Common Kotlin in `:core:chatui`; Android's `app-chat` is untouched (it keeps its own copy of these rules). New files:
  `chat/conversation/MessageRules.kt` (pure rules: who can be edited, when the switcher works, `ERROR_REPLY_NOT_FOUND`),
  `chatui/MessageDrafts.kt` (the composer's two drafts, never both), `chatui/MessageActionsUi.kt` (`BranchSwitcher`, `ReplyQuoteBlock`,
  `ReplyChip`, `EditBanner`, `ReplySwipe`, `NoticeLine`, the action rows). Shared files get small additive edits: `ChatBackend`
  (`supportsMessageActions`, `switchBranch`), `ChatController` (`drafts`, `startEdit`, `startReply`, `switchBranch`, `dismissError`, a
  `replyNotFound` sentence), `ChatScreens`, strings (en + it, `chat_*`).
- **Gated like approvals.** `ChatBackend.supportsMessageActions` is false by default and true for `RepositoryChatBackend(filters = true)`
  (ERI Chat on iOS) and the filter fixture. ERI Brain's Chat tab keeps its plain bubbles (it still *shows* a stored quote under a message).
- **Edit.** «Edit» under a stored question of the person (not a card outcome, not a background report, not while a turn runs, not on a
  read-only chat, the offline copy or a phone-model turn). Its text goes into the field, a banner says «Editing: sending creates a new
  branch» with a close button (closing empties the field). Send cuts the shown branch before the question (`ConversationReducer.userTurn(editOf=)`)
  and sends `text` with `parent_id` = the question's parent, or `"root"` for the first question (`ConversationReducer.editParent`). The page
  reloaded after `done` brings the new branch with its `siblings`.
- **Branch switcher.** «‹ 2/3 ›» under a message that has `siblings` (a regenerated answer, an edited question), stored, with nothing
  running: `POST /v1/history/conversations/{id}/branch` (`HistoryApi.switchBranch`), the returned page replaces the shown one. An edit or
  quote draft whose message is no longer on the new branch is dropped. A failure shows a one-line dismissible notice above the composer
  (what failed, probable cause, one action, from `ChatErrorTexts`); before this the controller set `conversation.error` but iOS drew it
  only on an empty chat, so a failed regenerate or switch was silent: both now show the line.
- **Quoted reply** (SPEC §350.3): «Reply» next to Copy on stored messages, or a swipe to the right past ~64 dp (bubble follows with
  resistance, reply icon, haptic tick at the threshold; reduced motion = the OS setting or the app's `animations` = off: no movement,
  tick and action stay; a child that scrolls sideways, such as a wide table, wins). The composer shows a chip (who, two lines, close;
  in a WhatsApp chat the note that the reply stays in ERI). The next turn sends `reply_to` = the quoted id and the bubble shows the
  quote until the reload brings the stored one. A reply never combines with an edit; a quote taken in another chat is dropped; the
  drafts are cleared on open, back and new chat. `history.reply_not_found` (the quoted message is gone) shows «Reply not sent: the
  quoted message is no longer in this chat. Your text is back in the field; send it again without the quote.» and hands the text back.
- **Quote block.** At the top of a bubble (user or answer): writer («You» / name / «ERI»), two lines, an accent bar; a tap scrolls to the
  original (reversed list, approval cards first) and flashes it for 1.5 s. A quote WhatsApp sent (`external`) is display only.

### 381.2 Tests and what is verified

- `MessageActionsControllerTest` (12 cases, `:core:chatui:testDebugUnitTest`, green): the edit cuts the branch and sends the parent
  (and `root` for the first question), no edit on an answer or without the actions, a reply sends `reply_to` and shows the quote, a reply and an
  edit never meet, a quote of another chat is not sent, drafts are dropped on back / open / new chat, the switcher replaces the page
  and drops a stale draft, is refused while a turn runs, a failed switch says why and keeps the chat, `history.reply_not_found` hands the
  text back with the precise sentence, the edit rules.
- Linux compile: `:core:chatui` and `:app-ios-chat` `compileKotlinIosSimulatorArm64` and `compileIosMainKotlinMetadata`,
  `:core:brainshell` and `:app-ios-brain` `compileKotlinIosSimulatorArm64`; `:app-chat:testDebugUnitTest` stays green.
- Fixture: `-eriDevFixture YES -eriDevOpenChat fx-branches` (not in the list): a question with two versions, an answer with two, a quoted
  reply; the switcher flips between the versions in memory.
- **Not verified (needs the simulator or the phone):** how the swipe feels against the list scroll, the panel gesture and the `fx-long`
  table's sideways scroll; the haptic tick; the look of the actions row at large text sizes; the scroll-to-quote.

### 381.3 Known gaps

- iOS Chat shows the newest page of a chat only (no «load older»), so a tap on a quote of an older message says so
  («not on this screen: older than the part loaded here, or on another branch») instead of loading pages as Android does. Paging needs a
  `ChatBackend.older(id, beforeSeq)` over `HistoryApi.messages` and a trigger at the top of the list.
- The drafts do not survive leaving the chat (Android neither).
