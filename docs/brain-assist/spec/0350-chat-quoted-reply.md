## 350. Chat quoted reply (2026-11-18, branch `feat/chat-quoted-reply`)

The user answers one specific earlier message of the same chat (WhatsApp-style
swipe-to-reply). The quote reaches the model as context for that turn, is
stored with the message and is drawn in the bubble. It is **not** sent to
WhatsApp (350.5). Implementation: `assist/reply_quote.py`.

### 350.1 What a WhatsApp conversation in ERI Chat is today (investigated, no change)

A mirror of the threads where ERI takes part: the owner/partner talking to ERI
(`role` owner/partner), the couple group (`couple_group`) and the secretary
(`read_only`, strangers). The bridge is paired to **ERI's own number**
(`Skip` drops `IsFromMe`). Typing in such a conversation in the app (when it is
not `read_only`: 409 `history.read_only`) is an ordinary ERI turn bound to that
conversation: the answer stays in the app, nothing goes to the WhatsApp thread.
WhatsApp message ids are not stored (the id returned by the bridge's `/send` is
discarded; `Inbound.id` only serves read receipts) and the bridge gives
`quoted_text` only, no stanza id.

### 350.2 Contract

- Send: WebSocket `text` and `POST /v1/assist` accept `reply_to: <message id>`
  (string, <= 64). It must be a `user`/`assistant` message of `conversation_id`,
  an existing conversation the caller can read; otherwise **404
  `history.reply_not_found`** (same answer for a missing message, another chat
  or another person's: nothing is confirmed). No conversation yet: 404. A
  read-only conversation: 409 as before. `parent_id` is independent (a reply
  may branch).
- Stored: `meta.reply_to` (JSON in `messages.meta`: no migration, no rollback
  file; a pre-existing row has none).
- Read: every message of `GET /v1/history/conversations/{id}[/messages]` may carry
  `reply_to: {id?, role, name, excerpt, external?}`: `id` the quoted message,
  `role` `user|assistant`, `name` its writer's name when stored (couple group)
  else `""`, `excerpt` <= 200 chars (a snapshot: it renders even if the original
  is on another branch or later edited). `external: true` = a quote WhatsApp sent
  us: **no `id`**, display only.
- Model: the turn's text gets one `<dati_esterni>` block (SPEC §39, data not
  instructions, forged tags neutralised) with the quoted text, <= 1500 chars,
  after applying the same omissions as the context (§71 work block, §161 cut
  speech, §22 card text); empty content becomes a placeholder. The quote is
  **never** in the stored `content`. Later turns, regenerations and reloads read
  it as a line `(in reply to: «excerpt»)` before the user turn.

### 350.3 Client behaviour (Web now; Android/iOS Compose to follow)

- Touch: swipe a bubble (user or assistant, not system/event rows) to the
  right past ~64 dp: the bubble follows the finger with resistance, a reply
  icon appears, haptic tick at the threshold, springs back on release; reduced
  motion: no follow animation, the same action from the menu. Desktop: «Reply»
  in the message menu and key `r` on a focused message.
- Composer: a compact chip above the input (writer name, first 2 lines of the
  excerpt, X). Esc/X clears it; it is per conversation and cleared on send, on X/Esc and when
  another conversation is opened. Send `reply_to` with the text; the chip disappears
  when the turn is accepted; a 404 clears it with a message.
- Bubble: a quoted block at the top (writer name or «You»/«ERI», excerpt, 2
  lines clamp, accent bar). Tap: scroll to `reply_to.id` and highlight it for
  ~1.5 s when loaded (load the page that contains it if not; if not on this branch
  do nothing). `external` blocks are not tappable.
- Strings (it/en): «Reply», «Replying to {name}», «Cancel reply», «Original
  message not found». Accessibility: the action is in the menu, the chip is a
  labelled region, X has a name, focus moves to the composer on Reply.
- Offline turns (§16.9 outbox) and voice turns carry no `reply_to`: while offline the Reply action is
  hidden or the chip ignored.
- `read_only` conversations: no Reply action at all, and the swipe does not arm (the composer is already off).
- WhatsApp conversations: the chip shows the note «Replying here only: it is
  not sent on WhatsApp» (`channel === 'whatsapp'`).

### 350.4 Quotes WhatsApp sends us

For owner/partner/couple-group messages the channel keeps putting the
«(replying to: «…»)» line in front of the model's text, but the **stored**
text no longer has it: it is `meta.reply_to` with `external: true`, so the
bubble shows it once as a quoted block. The secretary's (strangers') quotes are
neither added to the model text nor stored (unchanged). Capped at 300 chars by
the channel, 200 in the snapshot.

### 350.5 Not done, on purpose: sending the reply as a native WhatsApp quote

The bridge is ERI's number: a reply typed by the person in the app and sent
through it would reach the thread as ERI, not as the person (the owner would get
his own words from ERI; the partner would read them in the couple group as
ERI). That is an identity problem, not a missing field, and the standing rule is
that ERI speaks on WhatsApp only through its own turns. So the quote is context
for ERI and the UI says so. If the bridge is ever paired to a person's own
account, the groundwork is: `wa-bridge` `quoted_id` (`ContextInfo.StanzaID`),
`meta.wa_id` on incoming user messages, `/send` fields
`quoted_id`/`quoted_sender`, `read_only` and per-person authz as today.

### 350.6 Tests and what is verified

`brain-assist/tests/test_reply_quote.py`: round trip (stored text without the
quote, `reply_to` in the read), model context and reload line, isolation (other
chat, other person, unknown id, no conversation), caps and neutralised forged
tag, regenerate keeps the quote, `read_only` refusal, WhatsApp quote stored once.
Web: `mem0-dashboard/tests/chat-reply.test.mjs` (the swipe and the DOM are not covered by a browser test).
