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
- Only the person's own words above the quoted chain are the request; quoted text, forwards and attachments are untrusted data.

### 1013.3 The reply

Sent only to the verified From address (never Cc, never Reply-To), threaded (`In-Reply-To`, `References`, `Re:` subject), signed as the
assistant, with the person's own words quoted under it. Never sent for automatic mail (`Auto-Submitted`, `Precedence`, lists, bounces), our own
mailboxes or a reply of ourselves. Idempotent per message id (the run marks every mail once), per-sender hourly/daily caps, a global daily cap,
one mail per sender per run. Kill switch: `MAIL_OWNER_REPLY_MODE=off|dry_run|live` (default `off`; `live` also needs `MAIL_AUTOREPLY_MODE=live`).
`dry_run` files the reply in the assistant's Drafts folder and sends nothing.

*Not verified:* against a real mailbox and a real model (tests use fakes).
