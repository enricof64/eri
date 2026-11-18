## 391. ERI Chat iOS: question cards, «Not right», export as Markdown, second opinion (2026-11-18, branch `feat/ios-chat-ask-feedback`)

Rows 14, 16, 17 and 18 of the iOS parity gap table (`docs/design/2026-11-16-ios-parity-chat.md`, "Update 2026-11-18"). All four are ports of
ERI Chat for Android: `ui/AskCard.kt` + `conversation/AskCards.kt` (SPEC §22), `ui/FeedbackDialog.kt` (SPEC §152), «Share as Markdown» in
`ConversationPane.kt`, `second_opinion_header` in `Composer.kt` (SPEC §193.2). **No server change**: `ask_answer` on the `text` frame,
`GET|POST …/messages/{id}/feedback`, `GET …/export?format=markdown` and `POST …/second-opinion` already exist (`HistoryApi`).
**There are no thumbs up/down**: the server has one verdict, «Not right» (with an optional note and an automatic diagnosis), and so does
Android; iOS gets the same single thumb-down action, not a new rating.

### 391.1 Contract

- **Where.** Common Kotlin in `:core:chatui`. `AskCards` + its test moved from `:app-chat` to `:core:chatui` (same package, so Android is
  unchanged). New files in `chatui/extras/`: `AskCardUi.kt`, `FeedbackUi.kt`, `ExportUi.kt`; strings in `extras_strings.xml` (en + it, same
  wording as Android). Small additive edits: `ChatBackend` (`exportMarkdown`, `feedback`, `sendFeedback`, `secondOpinion`, real implementations only
  with `supportsMessageActions`), `ChatController` (`answerAsk`, `canReport`, `loadFeedback`, `sendFeedback`, `exportMarkdown`, `canExport`,
  `secondOpinionModels`, `askSecondOpinion`; `sendTurn` takes an optional `askAnswer`), `PaidAsk` (`askAnswer`, `secondOpinion`), `ChatScreens`
  (card under the answer, thumb-down in the answer actions, a header button), `ComposerControls` (the second-opinion section of the model menu).
- **Gated.** All of it needs `ChatBackend.supportsMessageActions` (ERI Chat on iOS and the filter fixture); ERI Brain's Chat tab and Android
  `app-chat` do not change.
- **Ask card.** An answer that called `ask_user` shows its questions under the text as tappable chips. One single-choice question: a tap is
  the reply (the chosen chip turns filled, the others lock); «Other» opens a field with its own «Send». Several questions or multiple choice:
  chips toggle, «Next» / «Back», «Send» on the last page; «Cancel» collapses the card to an «Answer the questions» chip and frees the composer.
  Answerable only while the card is the **last** message of a chat the person can write in and no turn runs (also after reopening the chat: the
  questions are stored on the message); once anything follows it the card is read-only and shows what was picked, read back from the reply text.
  The reply is a normal turn: `text` = `Title: a, b` (exactly the server's wording) with `ask_answer` = `{ask_id, answers:[{title, selected, other}]}`;
  no attachments, no quote. With a paid model that still needs confirming the same dialog comes first and the answer is kept.
- **«Not right».** A thumb-down under a finished, stored answer of a chat the person owns (not a shared or read-only chat). A dialog loads
  the existing report (`GET`); with none: a one-line note (300 characters, spaces collapsed) and «Send» (`POST`); then «Analysing…» (polled every
  4 s, 90 times at most), then the verdict (what went wrong, likely cause, evidence, suggested fix, category, severity, confidence) and the
  ticket line (opened / no project chosen in the web settings / not created). A failed diagnosis can be sent again. Errors show above the
  note in the dialog (the shared sentences of §312, never the exception text). Work-space chats (iOS has no spaces yet) are not reported from here.
- **Export.** A share icon in the conversation header (a stored chat with messages): `GET …/export?format=markdown`, then the system share
  sheet that answers already use (`ShareText.ios.kt`). A failure shows the one-line notice above the composer.
- **Second opinion.** The model menu of the composer gets a section «Ask for a second opinion from» listing the paid, available API models
  (only in a stored chat with messages, nothing running). A tap asks the paid confirmation (same dialog as a paid turn), then
  `POST …/second-opinion`; the answer joins the chat labelled with its model and the page reloads. The chat's own model is not changed and
  the chat is **not** marked as «paid model confirmed». No spending-cap or model-access control is added: the server enforces budgets
  (`models.budget_exceeded` arrives as the usual sentence).
- **Debug seam.** `-eriDevFixture YES -eriDevOpenChat fx-ask` (one question, three chips), `fx-ask-multi` (two questions: described
  single choice + multiple choice with «Other»), `fx-long` (a stored answer: «Not right», export and second opinion all work in memory;
  the model menu of the fixture has one paid model, «Large API model»).

### 391.2 Tests and what is verified

- `ChatExtrasControllerTest` (`:core:chatui:testDebugUnitTest`): a chip sends the structured answer and `Title: a` text, two questions in one
  page, a card that is no longer last cannot be answered, feedback/export/second opinion are off without message actions, the note is cleaned
  and the report read back, export gives Markdown or a notice, a second opinion asks first and joins the chat without marking the chat's model
  as confirmed, cancel asks nothing and an unavailable model is never offered. `AskCardsTest` (moved) keeps the rules.
- Linux: JVM tests of `:core:chatui` and `:app-chat`, `compileKotlinIosSimulatorArm64` and `compileIosMainKotlinMetadata` of
  `:core:chatui` and `:app-ios-chat`, `:app-chat:compileDebugKotlin`, and the spec / i18n / ui lint scripts.
- **On the phone, look at (Mac):** launch with `-eriDevFixture YES -eriDevOpenChat fx-ask`: three chips under the text; tap «Relaxed»: it fills,
  the others dim, a reply bubble «Pace: Relaxed» appears and the fixture answers. `fx-ask-multi`: the numbered list with descriptions,
  the «1/2» pager, «Next», pick two interests and «Other», «Send»; «Cancel» collapses to a chip you can reopen. `fx-long`: the thumb-down under the
  answer opens the dialog (type a note, Send, see the verdict), the share icon in the header opens the iOS share sheet with Markdown text,
  the model chip menu ends with «Ask for a second opinion from» and one model; tapping it shows the paid dialog, then a second answer joins the
  chat. Check dark mode, Italian, large text, that the dialog keyboard does not cover the note field, and that the chips wrap on a narrow phone.
- **Not verified (needs the simulator or the phone, and a real server):** all of the above on screen; the share sheet content; a real
  diagnosis (the fixture's is invented) and its ticket; a real second opinion and its cost line.

### 391.3 Known gaps

- Work-space chats cannot be reported from iOS (the author check needs the person's id, which the chat controller does not hold).
- The offline copy has no flag on iOS yet (agent F's offline cache): when it lands, the card and the actions must also check it, as Android's
  `model.online` / `offlineCopy` do.
- The «Not right» result is polled while the dialog is open only; Android also gets a push when the diagnosis is ready (iOS has no push yet).
