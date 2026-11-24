## 452. ERI Messaggi: Forward also sends photos, videos, voice notes, files and locations (2026-11-24, branch `feat/messaggi-forward-media`)

### Problem

Forward (SPEC 449) and the multi-selection (SPEC 451) sent text only: a photo or a voice note could not be forwarded at all.

### Decision

- Forward is now offered on every message that has text or a forwardable attachment, from the long-press menu and from the multi-selection. A mixed selection (text + attachments) is sent in chat order, one message after the other, from a single coroutine so a slow network cannot swap two of them.
- **Matrix chats (WhatsApp, SMS/RCS through the bridge):** the attachment is sent again as the **same `mxc://` file**: a new `m.room.message` with the same `url` and its `info` (mimetype, size, w/h, duration) and, for a voice note, the voice marker. Nothing is downloaded or uploaded again. A location is rebuilt from its `geo_uri`.
- **Per-chat limits are the composer's own:** a file and a location go only to WhatsApp chats (the Google Messages bridge advertises neither); photo, video and audio go to any Matrix chat.
- **Phone-only SMS chats (`local-sms:`):** this app has no MMS sender (it reads MMS, it only sends text through `SmsManager`), so attachments are not sent there. The picker shows such a chat dimmed with «Can't receive these attachments» when nothing of the batch can go; when text goes along, the confirmation says how many attachments were left out. Nothing is dropped silently.
- **No «Forwarded from» marker anywhere:** the new message has no forward label and no reference to the original; it looks like any other message.
- A message read from the phone's own SMS provider never has an `mxc://`, so it is not forwardable as an attachment.

### Tests

`ForwardPlanTest`: plan per target (WhatsApp, SMS/RCS, phone-only), order, same `mxc://` and info in the content, voice marker kept, no forward key, location parsing, menu row for attachments.

### Limits

Not verified on a device. Whether each bridge accepts a re-sent `mxc://` that was uploaded by another sender is the standard Matrix behaviour (media is server-wide); it was not exercised against the live bridges.
