## 1013. The owner's mail reaches the full assistant (2026-12-29, branch `vesper-owner-assistant`)

Extends §941.5F (`MAIL_OWNER_REPLY_MODE`) and §858 (mail intake). The owner's complaint: a plain mail to the assistant mailbox was answered with
"is it a document to file or a bank/broker order?". The assistant's mailbox is an all-round assistant, like WhatsApp; document and order intake
are a special case of it, not the default.

### 1013.1 Routing

An authenticated owner mail (the existing fail-closed provenance check, untouched) without attachments is routed by the code:

1. **Intake first** only when the mail clearly is intake material: a forwarded block with no instruction of the person's own, an instruction
   to file ("file this", "archive", ...) over a forward, or order markers (an ISIN together with a buy/sell/dividend word). Intake keeps its
   rules: filing is propose-only, an order is an approval card.
2. **Everything else is the general assistant**: the same orchestrator turn as WhatsApp (`start_turn`, prompt variant `assistant`), with
   `channel = {"channel": "mail", ...}`.
3. **Intake that cannot tell** (verdict `unclear`, `unreadable`, `nothing`) on a mail without attachments hands the mail to the general
   assistant instead of asking "document or order?". A mail with attachments keeps the intake question, but the question is specific (the
   model's own) and never the generic one.

### 1013.2 The turn

- `MAIL_OWNER_REPLY_TOOLS=read|full` (default `read`). `read`: the closed read tool set (as before). `full`: the owner's whole tool set as on
  WhatsApp (memory, tasks, calendar, web, projects, files, finance read tools, the owner's tool servers). Only in `live`: a trial (`dry_run`,
  drafts) always runs read-only so that no approval card is opened by a draft.
- A mail is never an interactive channel: anything that is not a read (payments, deletions, mail to third parties, finance writes) becomes an
  approval card on the phone, exactly as on WhatsApp; a "yes" written back by e-mail approves nothing.
- Only the person's own words above the quoted chain are the request; quoted text, forwards and attachments are untrusted data. The cut is the
  earliest of: a `>` line, a forward banner, a reply header that may wrap over several lines («wrote:» in it/fr/de/es/nl/pt/en), a header block
  (From plus another header line, in those languages), or an HTML quote container found before the markup is converted. When unsure, the doubtful
  part is not the request. The injection filter runs on the person's part as well as on the rest; a flagged request gets a canned answer and no
  model call.

### 1013.3 The reply

Sent only to the verified From address (never Cc, never Reply-To), threaded (`In-Reply-To`, `References`, `Re:` subject), signed as the
assistant, with the person's own words quoted under it. Never sent for automatic mail (`Auto-Submitted`, `Precedence`, lists, bounces), our own
mailboxes or a reply of ourselves. Idempotent per message id (the run marks every mail once), per-sender hourly/daily caps, a global daily cap,
one mail per sender per run. Kill switch: `MAIL_OWNER_REPLY_MODE=off|dry_run|live` (default `off`; `live` also needs `MAIL_AUTOREPLY_MODE=live`).
`dry_run` files the reply in the assistant's Drafts folder and sends nothing.

Sender state (counts, cooldowns) is keyed on the mailbox with the `+tag` dropped and case folded, never on a header the sender controls; the
conversation cooldown is keyed on sender plus subject, not on `References`. The idempotency mark and the count are written before the send; a
failure that happened before anything left takes them back, an uncertain outcome from the mail system keeps them (never two replies). State files
are written with mode 0600.

### 1013.3a Trust of the stamp (hardening, 2026-12-30)

`Authentication-Results` is parsed by its RFC 8601 grammar (authserv-id, `method=result`, `ptype.property=value`), not by searching text; a pass
counts only with a domain property aligned with the From domain. With the check on, `MAIL_AUTOREPLY_AUTHSERV_ID` is required: without it no
pass is believed (fail closed). The owner and partner levels also need `MAIL_AUTOREPLY_MX_HOSTS` (the host our own MX writes after `by` in its
`Received:` line): a stamp below a hop we do not control, or on mail that reached us without our stamp, never grants them (default: unset, so
they are never granted until the operator names the MX). The raw message is exported only for a sender that may still be answered and whose
message is not huge; if the export fails the read-output trace headers are dropped, never trusted.

### 1013.4 Third parties write to the same address

A sender who is not the owner (and not a listed partner), or whose authentication fails the owner check, is a stranger and stays with the
existing secretary, which is the SAME persona as WhatsApp for non-owners (`prompt.secretary_persona`): it introduces itself as the owner's AI
assistant, is helpful, takes a message, passes a meeting proposal on (it books nothing), reveals nothing private, and the owner is notified.
Guarantees in code, not in the prompt: the model gets no tools and no Brain data, the mail is a wrapped untrusted block, an injection-looking
mail never reaches the model, the reply goes only to the From address, is signed by the code, is never sent for automatic mail
(`Auto-Submitted`, `Precedence`, `noreply`, bounces, lists, our own addresses) or for a failed SPF/DKIM check, and per-sender and global caps hold.
The code defaults are unchanged and safe. Operator switch for an address whose profile is `notify_only` (nothing is answered): *off* = master
switch `MAIL_AUTOREPLY_MODE` not `live`; *notify_only* = keep the profile (reply_mode `notify_only`); *reply* = delete that address's profile so
the single-address secretary takes the mailbox (a disabled profile still holds it). See `docs/operate/mail-secretary-switch-on.md`.

*Not verified:* against a real mailbox and a real model (tests use fakes).
