# ERI Mail AI: API contract (M6)

The AI layer of ERI Mail stays in Python and reaches the mail core through two calls only (`brain-assist/assist/mailclient/ai/port.py`):
`load_thread(box, thread_id)` and `put_annotation(box, target_id, kind, payload)`. Everything below PROPOSES; nothing sends, moves,
deletes or marks mail. All routes are person-only under `/v1/mail`; another person's mailbox is a 404 `mail.mailbox`.

## Principles

- **Local first, on by default** on every folder. Models are roles, not names: `MAIL_AI_FAST_MODEL` (classification, summaries,
  extraction) and `MAIL_AI_QUALITY_MODEL` (drafting), which the operator maps to local router aliases. A role that is not provably local is
  a cloud model and is refused (`403 mail.ai_cloud_off`) unless the mailbox's `audience.ai_cloud` is on (the person's own key).
- **Mail is untrusted data.** One delimited block per message, the model has no tools, answers are validated field by field in code,
  and the code, not the model, has the last word on what headers can prove.
- **Privacy.** Cached results are sealed (AES-256-GCM, key derived from the mail store key file). Without that key nothing mail-derived
  is kept and answers say `kept: false`. Logs carry the feature, duration and token counts, never mail text, subjects or addresses.
- **Budget.** Automatic and batch work runs in the router's background lane, one call at a time per process, capped per request and by
  `MAIL_AI_BG_TOKENS_PER_HOUR` (default 300000). No retries, no loops. A spent budget answers `state: skipped, reason: budget`.

## Routes

| Method and path | Purpose |
|---|---|
| `GET /mailboxes/{m}/ai` | settings, model `{name, local, allowed}`, `kept`, background budget |
| `PUT /mailboxes/{m}/ai` | `enabled`, `summaries` (auto, manual, off), `triage` (on, off), `extraction`, `style_learning` |
| `DELETE /mailboxes/{m}/ai/cache` | forget everything the AI layer kept for this mailbox |
| `GET /mailboxes/{m}/threads/{tid}/ai/summary` | the cached summary of this thread version, or `state: none`; never calls a model |
| `POST /mailboxes/{m}/threads/{tid}/ai/summary` | `{mode: on_demand or auto, lang: auto, thread, or a code, force}` |
| `POST /mailboxes/{m}/ai/triage` | `{message_ids: [up to 25]}`, verdicts |
| `POST /mailboxes/{m}/threads/{tid}/ai/reply` | `{instruction, tone, length, lang, variants 1-3, use_context}`, draft variants |
| `POST /mailboxes/{m}/ai/rewrite` | `{action: improve|shorten|translate|tone, text, param}` |
| `POST /mailboxes/{m}/ai/style/learn`, `DELETE /mailboxes/{m}/ai/style` | opt-in style profile from sent mail |

### Summary

`state: ready` with `summary: {bullets (max 5), open_questions (max 5), actions [{text, owner: me|other|both|unknown, due: YYYY-MM-DD or ""}], cut}`,
plus `cached`, `kept`, `lang`, `model`, `usage`. `auto` runs only for long threads (5 messages or 5000 characters: `MAIL_AI_LONG_MSGS`,
`MAIL_AI_LONG_CHARS`) when `summaries` is `auto`; otherwise `state: skipped` with `reason` `short`, `off` or `budget`. The cache key hashes
message ids and dates, the model alias, the prompt version and the language, so a new message makes a new summary. Thread text budget:
`MAIL_AI_SUMMARY_TOKENS` (default 3000), newest messages first, the first message kept in short form.

### Triage

Labels: `needs_reply`, `important`, `newsletter`, `updates`, `promotions`, `fyi`, `phishing_suspected`. Each verdict carries `label`,
`confidence` (0 to 1), `reason` (one short phrase), `layer` (1 decided by headers, 2 by the model) and `signals`. Enforced in code: failed
sender authentication or a mismatching reply address together with a credential or payment lure is `phishing_suspected` whatever the
model says; bulk-header mail from a stranger cannot be `needs_reply` or `important`; text from a stranger that tries to instruct an AI
assistant is held at `fyi` with low confidence and a reason saying so. Verdicts are annotated on the message in the core (`kind: triage`).
Today the relationship signals (contact, replied before) are not wired to the route and default to false: the core contract will provide them.

Screening suggestions (`triage.suggest_screens`): a sender with at least 3 messages, all bulk, never answered and not a contact yields a
suggestion with a ready `rule` (label `Screened`, then archive) that the client posts to the existing rules routes; rules are created
disabled and previewed before they run.

### Reply drafting

`ready` with `variants [{label, subject, body, warnings}]`, `used [{kind, id, label}]` (exactly the context items the model was given:
`crm`, `calendar`, `thread`, `memory`, `document`), `lang`, `tone` (neutral, warm, formal, brief, firm), `length` (short, medium, long),
`style_used`, `model`, `usage`, `never_sent: true`. A draft is never sent, saved or scheduled by this route. The server builds the context
strip before the model is called (`port.context`); the model has no tools. The thread and each context item are separate DATA blocks; only
the owner's instruction line is trusted. `warnings` carries `unverified:<token>` for every time, date, amount, number or address in a
variant that appears nowhere in the thread, the context or the instruction (the no-invented-commitment guard). Style learning
(`style_learning` setting, off by default) counts greetings, sign-offs and typical length from sent mail; no model reads it, it is sealed,
and it is added to the prompt for local models only. Rewrite actions use the fast role and return `{body, warnings}`.

## Evaluation

`brain-assist/tests/data/mail_ai_corpus.json`: 212 invented messages (English, Italian, French) with look-alikes and 40 injection pairs,
produced by the seeded `scripts/mail_ai_bench/gen_corpus.py`, and `scripts/mail_ai_bench/bench.py`. Runbook: `docs/dev/eri-mail-ai-bench.md`.

## Not yet in this document

Extraction proposals and the agents' mailbox routes land in their own PRs and extend this file.
