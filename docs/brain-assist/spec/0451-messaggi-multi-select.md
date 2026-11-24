## 451. ERI Messaggi: select several messages, then Copy, Forward, Share or Delete (2026-11-24, branch `feat/messaggi-select`)

### Problem

Long-press acted on one message at a time. Copying a stretch of conversation, forwarding three messages or deleting a few of your own meant repeating the gesture, and there was no delete at all.

### Decision

- The long-press menu gets a last row, **Select** (every message except a bridge notice). It selects that message and enters selection mode.
- In selection mode a tap anywhere on a row (also on a photo, a voice note or a link inside it) adds or removes the message; a long press does the same. The row is tinted and shows a check circle. Swipe-to-reply is off. The conversation bar becomes: X, «N selected», Copy, Forward, Share, Delete. System Back leaves the mode, as does X, and unselecting the last message.
- **Copy** and **Share** use one text: the selected messages with text, in chat order (not tap order), joined by a new line. When they come from more than one person (counting «me» as one) each line starts with «Name, HH:mm: ». Photos, voice notes, files and locations contribute nothing; with no text at all both buttons are disabled.
- **Forward** opens the existing chat picker and sends the texts there one after the other in chat order, through each target chat's normal path (SPEC 449). Attachments are not forwarded yet (next change).
- **Delete** is shown only where the chat allows it: WhatsApp rooms, where the bridge turns a Matrix redaction into «delete for everyone» (`MatrixApi.redactEvent`, the call that already retracts a reaction). It is enabled only when every selected message is the account's own real event (not a phone-only SMS, not a pending bubble). A confirmation dialog states that WhatsApp may refuse after its time limit. The message disappears when the redaction echoes back on sync. SMS/RCS rooms show no Delete: the Google Messages bridge's redaction support was not verified.

### Tests

`MessageSelectionTest`: toggle, chat order, single/multi-sender text, media-only, notices, delete rules, the Select row being opt-in and last.

### Limits

Not verified on a device. A bridge may reject a redaction (time limit); the error line of the conversation then shows the server's message and the message stays.
