## 393. The approval note is not shown twice (2026-11-18, branch `fix/approval-note-duplicate`)

Bug (ERI Chat, Android): after approving a tool request the chat showed the readable outcome card (§312.4) AND, above it, an
assistant message «Done: …» followed by the tool's raw JSON. That message is the history note of §47.3 (`kind: "mcp_approval"`,
`meta.approval_id`, `meta.ok`): the model reads it as context, so it stays in the history unchanged. **Not done, on purpose:** no
change to the note's text, to what the model sees, or to the outcome card.

### 393.1 Contract

- **Server (additive).** A history message of `kind: "mcp_approval"` now also carries `approval_id` (`public_message`). Old clients
  ignore it and keep showing the note.
- **Client rule (all surfaces).** For an assistant message with `kind == "mcp_approval"`:
  1. **hidden** when the conversation shows that approval's card: a card with this id in the cards the client holds, or an
     `approval_outcome` entry whose `event`/`approvals[]` names the same `approval_id` (a reopened chat has only the entry);
  2. otherwise **first line only** («Done: …» / «Failed: …»), never the raw result;
  3. every other message is drawn as before. The note is never removed from the list the model or the actions use, only from what is drawn.
- **Where.** Shared Kotlin `ApprovalNotes.visible` (`:core:chatui`, `chat/conversation/ApprovalNotes.kt`) used by the message list of
  ERI Chat on Android (`ConversationPane`) and of the shared Compose chat (`ChatScreens`: iOS and ERI Brain's Chat tab); the web chat and
  the desktop shell (same `mem0-dashboard/js/chat`) use `noteView` in `js/chat/approvals.js`. No new user-facing text.

### 393.2 Tests and what is verified

JVM tests `ApprovalNotesTest` (card present, outcome entry present, no card, other messages untouched, scroll index) and
`approvals.test.mjs`. Not verified: the screens on a device (iOS and Android were compiled, not run).
