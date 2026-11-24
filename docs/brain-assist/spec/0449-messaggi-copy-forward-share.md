## 449. ERI Messaggi: long-press Copy, Forward and Share on every text message (2026-11-24, branch `feat/messaggi-copy-forward`)

### Problem

In a conversation, long-pressing a message opened a menu only when the message could be edited, reacted to or replied to. A received SMS has none of those, so nothing happened; and the menu never had Copy or Forward.

### Decision

- The long press now opens a menu on every message that has text, SMS and received ones included, with no permission needed. Rows, in order: quick reactions, Reply, **Copy**, **Forward**, **Share…**, Edit; the existing ones keep their exact conditions.
- Copy puts the plain text on the clipboard; on Android 12 and older it shows a short «Copied» toast, on Android 13+ it shows nothing of its own (the system already confirms).
- Forward opens a searchable picker over the same chats the chat list shows (archived ones left out) and sends the plain text there through that chat's normal path: a phone-only SMS conversation as a native SMS (same SIM rule and SEND_SMS check as the composer), anything else through the Matrix engine. There is no «Forwarded from» preview, the code has none.
- Share… hands the text to other apps with `ACTION_SEND` (`text/plain`).
- A message with only an attachment (photo, video, voice, file, location) or a bridge notice has no text: Copy, Forward and Share are hidden; reactions and Reply remain.

#### Text used

`messageActionText(msg)`: the message `body`, which is already the plain text the bubble shows. The Matrix reply fallback is stripped at parse time and the quoted message is a separate `ReplyQuote`, so neither the quote nor HTML formatting is copied.

### Tests

`MessageActionsTest`: menu rows per message type and permissions, text for replies and formatted text, forward target filtering.

### Limits

Attachments are not forwarded. Forwarding to a bridged SMS/RCS room goes through the bridge, not the SIM.
