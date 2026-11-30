## 683. ERI Message design polish, step 2: «Letto» from real read receipts (2026-11-27, branch `feat/messaggi-design-2`)

Second of six steps (see §682). The mockup shows send/read ticks and «Letto». The rule from the owner: if the
data are not reliably there, do not invent them.

### 683.1 Feasibility, from the code (what the model carries today)

| Wanted | Data in the Matrix model | Verdict |
|---|---|---|
| «Letto» (other party read my message) | `m.receipt` ephemeral events in `/sync` (`rooms.join.*.ephemeral`), standard Matrix. The app already **sends** receipts (`m.read`) but never **read** them: the DTO dropped `ephemeral`. The sync filter does not exclude it. | **Doable**: parse and show, only when a real receipt exists |
| Sent / delivered ticks | Own messages are **not** inserted optimistically: the message shows up only when the echo comes back through `/sync`, so «sent» is true of every message on screen and carries no information. «Delivered» would need the bridge's `com.beeper.message_send_status` events (a bridge option), which the app does not read and nobody verified on the live homeserver. | **Skipped**, on purpose |
| «sta scrivendo» | `m.typing` ephemeral | step 3 |

Not verified: whether mautrix-whatsapp / mautrix-gmessages forward the remote party's read state to Matrix for
every chat (WhatsApp DMs normally yes; SMS has no read state, RCS only sometimes). That is why the UI shows
nothing when no receipt arrives; it never shows a «not read» state.

### 683.2 Contract

- `parseReadReceipts` reads `m.receipt` content (`{event: {"m.read": {user: {ts}}}}`), the latest `ts` per user
  wins; `m.read.private` is ignored. `RoomAccumulator` keeps the other members' receipts per room (not persisted).
- `ChatMessage.readByOther`: set by `messagesFor` only in a **1:1** (exactly one non-own, non-bot member; a group
  receipt says nothing about everyone) and only on the **newest own message** the other party's receipt covers.
  A receipt pointing outside the loaded window shows nothing. The list preview of a 1:1 whose last message is
  mine and read gets a double-check icon with the content description «Letto».
- UI: the word «Letto» (`read_label`, en «Read») next to the time of that bubble, in the bubble's own tone.
- Not done: no «not read» state, no per-message ticks, no group read counts.

### 683.3 Tests and what is verified

`ReadReceiptsTest` (parsing, latest-ts rule, receipt types, typing parse, newest own message covered, unknown
receipt shows nothing); `:core:messaggi` and `:app-messaggi` unit tests. NOT verified: a real bridge receipt on a
device (no live access used).
