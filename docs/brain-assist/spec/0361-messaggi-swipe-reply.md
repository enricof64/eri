## 361. Messaggi swipe reply (2026-11-18, branch `feat/messaggi-swipe-reply`)

ERI Messaggi replies to a specific message like WhatsApp: swipe the bubble to the right
(64 dp with resistance, one haptic tick at the threshold, snap back under reduced motion)
or pick «Rispondi» in the long-press menu (the accessible path). A chip above the composer
shows sender and two lines of the original with an X; the sent bubble shows the same quote,
and tapping a quote scrolls to the original and highlights it for 1.5 s.

### 361.1 Contract

- Wire: `m.relates_to: {"m.in_reply_to": {"event_id": <original>}}`, no `rel_type`, NO `> ` body
  fallback. Checked upstream: mautrix-whatsapp and mautrix-gmessages read only
  `in_reply_to.event_id` and fetch the quoted event themselves; mautrix-go does not strip a
  fallback from the outgoing body, so one would leak into the WhatsApp text. Real incoming
  bridged replies carry exactly this shape. The replied sender is added to `m.mentions.user_ids`
  (always a superset of any pill ids, because the bridge treats the list as an allow-list).
- Applies to text, photo, video, voice note, file and position sends: the pending reply lives in
  the conversation ViewModel and is consumed by the next send. A caption sent as a second
  message after a photo is not itself a reply.
- Incoming: `ChatMessage.replyToEventId`; a legacy fallback from other Matrix clients is stripped
  at parse time; an original not in the loaded timeline shows a placeholder and no jump.
- Gating: no reply UI in read-only rooms (power level below the send level), on bridge notices
  and on local-only native-SMS bubbles; starting a reply cancels an edit and vice versa; the chip
  is hidden and the reply dropped when the native-SMS channel is selected.
- gmessages: replies to an SMS target (not RCS) go out as plain text without the quote
  (bridge behaviour, `IsSMSOrMMS`).

### 361.2 Tests and what is verified

JVM unit tests (`MessageReplyTest`): content building, mentions superset, fallback stripping,
quote resolution (found/missing), gating, swipe geometry, edited reply keeps its quote.
Compose compiles and lint passes. NOT verified: a real swipe on a device, and the native quoted
reply showing up in the recipient's WhatsApp.
