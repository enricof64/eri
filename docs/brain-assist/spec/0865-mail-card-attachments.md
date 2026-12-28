## 865. E-mail card attachments and a refined card (2026-12-10, branch `feat/mail-send-attachments`)

The e-mail composer card (§263) could carry only text. When the person asks ERI to send a mail WITH files, the card now
shows the mail AND its attachments (name, size, source, thumbnail), lets the person open each one full screen, untick
one before sending, and warns when something is wrong. The card itself was refined on web and in the apps, and two bugs
were fixed: the card kept showing Send while the message was leaving, and an address typed but not confirmed as a chip
was dropped on Send. Sending stays the person's click (§263): nothing below gives the model a way to send.

### 865.1 Contract

**The tool.** `mail_send` takes `attachments`: a list of references, each one something the person can already read.

| Reference | Source | Resolved with |
|---|---|---|
| `nextcloud:/path/file.pdf` | the person's Nextcloud | `tools/share.py` `_resolve_nextcloud` (a folder is refused, the `nobrain` tag is refused) |
| `chat:<id>` or `chat:all` | files attached to this conversation (10 minutes) | `_resolve_attachment` |
| `paperless:<id>` | a Paperless document | `_resolve_paperless` (the Brain's own access check) |
| `artifact:<id>` | a PDF, Word, Excel or PowerPoint document ERI made | the conversation's own read check (`artifacts.routes.visible`) |

Google Drive has no binary download in `drive_api` (it is read only, §862): it is NOT a source. Only the person's own
mailbox takes attachments (through the card); the assistant's own mailbox refuses them; a Gmail connected through Google
stays refused (read only). Without the attachment gate (`ATTACH_GATE_URL`) attachments are refused and plain mail works.

**What a card stores.** References and metadata (`{src, ref, name, size}`, plus `off` for an unticked file and `problem`
for the server's verdict) in `mail_cards.attach_json`, and the chat's session id in `session_id`. Never bytes. Migration
2 of `mail_cards.sqlite`. The view (`GET /v1/mail/cards/{id}`) adds `attachments: {files: [{i, name, size, source, kind,
include, problem}], count, total, over, limits}`. It is polled once a second during the window, so it is built from the
stored metadata only (a chat file that expired is flagged `gone` from memory; nothing remote is called).

**The click.** `POST …/send` takes `fields.attachments`: the positions that stay ticked (absent = unchanged). The server
keeps the intersection with the references it already holds: a client can untick, never add. The click checks the caps
on what is ticked (422 `mail.attach_count`, `mail.attach_size`), the gate (422 `mail.attach_gate`) and a vanished chat
file (409 `mail.attach_gone`).

**At dispatch** (after the undo window, BEFORE the idempotency claim and before leaving `sending`, so a crash falls back
to a draft): every ticked file is fetched again, its size compared with the card's (`changed`), the `nobrain` tag looked
at again, and the bytes go through the attachment gate with `channel="share"`: only `delivered` passes (`blocked` otherwise).
ONE bad file aborts the whole send: nothing leaves, the card becomes `failed` (editable) with a `problem` on each
offending file and the text «Problem with …. Nothing was sent». The person unticks it and sends again. A fetch or gate
error is a `failed` card, never `unknown` (nothing was sent). «Save to drafts» goes through the same fetch and scan.

**Caps.** `MAIL_ATTACH_MAX_MB` (default 20, raw files in all) and `MAIL_ATTACH_MAX_FILES` (default 10). Base64 makes the
message about a third larger, so 20 MB of files is about 27 MB on the wire: a provider with a 25 MB limit may still
refuse a mail that fills the cap; the refusal then arrives as `unknown` («check the Sent folder») like any SMTP error.
The SMTP/IMAP timeout grows with the size (40 s + 8 s per MB beyond the first, at most 300 s).

**The message.** `himalaya.build_message(files=[(name, bytes)])` keeps the text as the first part and adds each file
as an attachment: content type from the name (or `%PDF-`), `application/octet-stream` otherwise; the name is the last
path part with control characters, quotes, slashes and colons replaced, at most 120 characters, so no header can be
injected and no path leaks; a non-ASCII name is RFC 2231 encoded by the standard library; two files with the same name
both arrive.

**Previews.** `GET /v1/mail/cards/{id}/attachments/{i}/{thumb|preview|page}`: the person's own session only
(`require_person`), their own card only, rate limited like the share previews. It reuses the share card's renderer (§863):
`thumb` and `preview` as there (an image re-encoded, a PDF served inline in a sandboxed frame, the source's own first
page for HEIC and PDF thumbnails); `page` is new and is always a raster (an image, or the source's first page), for the
apps, which have no PDF viewer. An `artifact` source is read through its conversation. A preview or a Send refreshes the
chat's 10-minute attachment timer, so a file does not vanish while the person is still reading the card.

**The states.** `dispatching` (the window ended, the message is leaving; with attachments it includes the fetch and
scan) is now a state the clients know: not editable, polled, no Send. Both clients used to read it as `draft`, which is
why the card showed Send again after the click.

### 865.2 Clients

Web (`mem0-dashboard/js/chat/mail-card*.js`): the strip (thumbnail or type icon, name, size, source, a warning line per
file, remove and put back, a count and `total / limit`), a full-screen preview shared with the share card
(`openPreviewOverlay`), warnings in the existing style, the refined layout (From, To, Cc and Subject in one block, chips
and the address box on one line, a collapsible «Help me write»). The pending address: `MailDraft.flushPending` adds what
is typed in the To/Cc boxes when Send is pressed, or stops with a message. ERI Chat (Kotlin): the same state
(`MailCardState`: attachments, `DISPATCHING`, `flushPending`), the same list with thumbnails and a full-screen dialog
that shows the server's `page` raster (a chat PDF has none: the dialog says so), the same refinement; the Send request is
no longer cancelled when the card scrolls away. Strings: web `tab.chat.mail.attach.*` (en, it), apps `MailCardStrings`.

### 865.3 Tests and what is verified

`brain-assist/tests/test_mail_card_attachments.py` (types, RFC 2231 names, header injection, caps, a blocked file aborts
all and can be unticked, a changed or vanished file, undo keeps references, previews, the tool, an artifact source),
`mem0-dashboard/tests/mail-card.test.mjs`, `MailCardStateTest`, `MailCardsHttpTest`. Web screenshots of the card
(light and dark, desktop and phone, every state) were looked at. NOT verified: a real SMTP delivery of attachments, a
device, the Kotlin compile outside CI, Paperless/Nextcloud previews against the real servers. NOT done on purpose: Google
Drive files, attachments from the assistant's own mailbox, a PDF first page for a chat file in the apps.

### 865.3 Files from the person's device, hidden recipients, forwarded files

**Upload.** `POST /v1/mail/cards/{id}/attachments`: the raw bytes as the body, the name percent-encoded in `X-Filename`; the person's own
session and own card only, an editable card only (`draft`, `undone`, `failed`), 30 files a minute. The size is capped while the body streams
(`MAIL_ATTACH_MAX_MB` in all, `413 mail.attach_size`), the count by `MAIL_ATTACH_MAX_FILES` (`422 mail.attach_count`), and the attachment
gate scans the file BEFORE it is accepted (`422 mail.attach_blocked`, `503` when the gate is down, `422 mail.attach_gate` when it is not
configured): the person learns while composing, not after Send. The answer is the card. The item is `{src: "upload", ref, name, size, card}`;
the bytes live in `MAIL_UPLOAD_DIR` (default: next to the card store) under the card's own folder and are removed when the card is
discarded, sent or expired (a sweep when a card is made). At dispatch the file is read again, its size compared and the gate scans it again,
like every other source. `DELETE /v1/mail/cards/{id}/attachments/{i}` removes a file the person added (bytes included); the list closes up,
so a client re-reads the indexes from the answer. A file from another source is unticked with the send fields, never deleted.

**Forward with the original's files.** The compose answer of a forward lists the message's files (`original_attachments: [{name, size}]`,
nothing fetched). When the person chooses to add them, `POST /v1/mail/mailboxes/{m}/cards/{id}/carry-attachments {message_id}` fetches each
file, scans it and stores it on the card as an upload (so it can be removed); answer `{card, attachments_skipped: [{name, why}]}`: a file that
does not fit the caps, is refused by the gate or cannot be read is left out and named, the rest is there.

**Bcc.** `bcc` next to `cc` in the send fields, the check route and the card view; the same address validation, de-duplicated against To and
Cc, counted in the recipient cap. It never reaches a header the other recipients get: Gmail and Microsoft strip it themselves, and for
the SMTP path the sender sends the visible message WITHOUT it and then one private copy per hidden recipient (To is the empty group
«undisclosed-recipients:;», the only recipient header is that address, same Message-ID). The CLI takes the envelope from To, Cc and Bcc but
leaves the Bcc header in the message it transmits, which is why a single message with a Bcc header is not used. A draft keeps the Bcc for the
author. Known limit: on this path the Sent folder receives one copy per message sent.
