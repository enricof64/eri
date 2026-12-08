## 849. `mail_show`: the message for the person's eyes, not the model's (2026-12-08)

**Why.** The owner notification chat (§845) and `mail_read` give the model the text of a mail. Often the person only wants to *see* a message
("show me that email", or after a search), and the text of an outside sender has no business in the model's context: it is the largest
prompt-injection surface the chat has, while the chat holds real tools. Decision of the owner, 2026-12-08: show the mail, do not include it in
the context. Reading it, summarising it or acting on it stays an explicit second step (`mail_read`, wrapped as outside data as before).

### 849.1 Contract

- **Tool `mail_show(account, id, folder?)`**, read only, offered with the other mail tools (same mailboxes, same `private_context` rule, same
  `mail` pack). It marks nothing as read (`--preview`, as `mail_read`).
- **The model gets the envelope only**: account, id, sender, subject, date, the number of attachments, wrapped with `wrap_untrusted`, and a
  sentence saying the text was NOT shown to it and `mail_read` is the way to read it.
- **The person gets one html artifact** (so every chat client already draws it, no client change): the headers and the text as plain text,
  every character escaped, a CSP allowing only inline style, a banner saying the mail comes from outside and the sender is not verified, no
  link, image or script active. Attachments are listed by name, never fetched. Text is cut at `SHOW_CHARS` (30 000) and the page says so.
- **The page never comes back to the model.** The page starts with `spec.MAIL_VIEW_MARK`; every path that could hand an artifact's content
  to the model checks it: `artifact` `read` refuses, `update` refuses, `replay` (the context rebuilt from the archive) skips it, and the
  artifact listings (`list`, the conversation's «Artifacts of this conversation» line) show «e-mail shown to the person», never its subject.
- **Only where there is a panel.** Clients that cannot show artifacts (voice, WhatsApp, API) get a plain refusal and nothing is stored.
- `mail_show` counts as a private read for the egress rule (§: after a private read the web tools are closed for the turn), like `mail_search`.

### 849.2 Not in scope

A viewer for attachments; HTML rendering of the original mail (remote content stays off); a composer-style reply from the card (the composer
card of §263 is separate). Tests: `tests/test_mail.py` (`mail_show_*`) prove the body is absent from the tool result, from the artifact
tool's answers and from the rebuilt context.
