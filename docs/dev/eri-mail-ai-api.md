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

## The agents page and Explain (two switches, both off by default)

`MAIL_AI_AGENTS_PAGE=1` and `MAIL_AI_EXPLAIN=1` (see `docs/operate/env/assist-tuning.md`). A route whose switch is off answers `404 mail.feature_off`;
`GET /v1/mail/ai/features` says which are on. The agents' own mailboxes (`GET /v1/mail/agents`, its `timeline` and `entries`) are NOT behind the switch: the web client shows them always (404 `mail.no_agents` is its empty state) and only the suggestions block below them waits for `agents_page`. Person-only; another person's mailbox is a
404. Nothing here sends, moves, deletes or marks mail: agents propose, the person decides.

| Method and path | Purpose |
|---|---|
| `GET /ai/features` | `{agents_page, explain}` |
| `POST /mailboxes/{m}/ai/proposals/refresh` | `{message_ids: [up to 25]}`: runs triage (cached, background lane, budgeted) and remembers each verdict with its sender |
| `GET /mailboxes/{m}/ai/proposals` | `triage` (needs_reply, important, phishing_suspected, most certain first), `screens` (ready rule, evidence message ids), `kept`, `scanned` |
| `POST /mailboxes/{m}/ai/decisions` | `{kind: triage or screen, target, decision: accepted or dismissed}`. Records the answer only: a screening rule is created by the client through the existing rules routes, disabled and previewed first |
| `GET /mailboxes/{m}/ai/audit` | the decisions, **ids only**: `{kind, target, decision, ts}` (a message id or a hash of a sender, never an address, subject or text) |
| `POST /mailboxes/{m}/ai/explain` | `{kind: message or screen, id}` |

Reply drafts an agent wrote and is waiting on (the profile mailboxes of §845) are read from the existing `/agents` routes and decided with the existing
owner routes `profiles-drafts/{id}/approve|reject`; the page adds no write route for them. The decisions and verdicts live in the sealed vault (same rules as
the rest of the AI layer: without the key file nothing is kept and the answers say `kept: false`; «forget» also clears them).

### Explain

For a message: `verdict` (label, confidence, reason, layer), `factors` (the signals that fired: `auth_fail`, `reply_mismatch`, `lure`, `bulk`,
`known`, `steering`, each with its `source`), `rule` (the fixed rule of the code that decided or limited the verdict: `phish_auth_lure`,
`phish_reply_lure`, `clamp_steering`, `clamp_bulk`, `clamp_known`, or empty when it was the model's own call), `facts` (times, dates, amounts,
numbers, addresses found in the message, each with the verbatim line of the person's own text), and optionally `summary` with `citations`. The
local model only phrases the evidence. The summary is kept only if at least one quotation is a verbatim passage of the message and every
quotation that is kept is; and only if it contains no time, date, amount, number or address that is in neither the message nor the evidence (the
drafting guard). Otherwise `summary` is `null` and `warnings` says why (`no_citation`, `quote_not_in_message`, `unverified:<token>`): the
evidence stands without it. A model that is not local is never asked, even if the mailbox allows cloud AI (`warnings: [model_not_local]`).
For a screening proposal the answer is deterministic: counts, message ids, the rule, and `relationship_not_wired` (contacts and earlier replies are not
known to the server yet, which is why every rule is previewed before it can run).

## The live smart inbox (a switch of the operator and one of the mailbox, both off by default)

`MAIL_AI_TRIAGE_LIVE=1` (operator) and `PUT /mailboxes/{m}/ai {triage_live: true}` (the person). Without the operator's switch the setting is refused
(`404 mail.feature_off`) and the routes below answer the same. Needs the copy mode `index` or `full`: the labels live in ERI's own store.

After each sync the NEW mail (never the backlog: the first pass only sets a mark) is triaged in the background lane, at most 10 messages per sync,
budgeted, no retries. Each verdict is a proposal. A proposal changes nothing until the person accepts it, or until a rule the person created, previewed
and enabled acts on it. Labels and priorities are tags only ERI knows: **nothing is written to the provider, nothing is moved, archived, deleted,
marked read or answered**.

| Method and path | Purpose |
|---|---|
| `GET /mailboxes/{m}/ai/smart` | `proposals [{id, label, name, priority, tags, confidence, reason, from_name, domain}]`, `applied`, `live`; reads the vault only |
| `POST /mailboxes/{m}/ai/smart` | `{accept: [ids], dismiss: [ids]}`: accepting adds the tags `ai:<label>` and `prio:high|low` |
| `POST /mailboxes/{m}/ai/smart/rollback` | removes exactly the tags the AI added (kept in a ledger of ids and tag names); the person's own labels and a priority they set themselves stay |

Mapping: `needs_reply` Needs reply, high; `important` Important, high; `phishing_suspected` Suspected phishing, high; `newsletter`, `updates`,
`promotions` low; `fyi` no priority. Switching the setting off, or `DELETE /ai/cache`, rolls the tags back first and forgets the proposals.

Rules: the condition `ai_label is <label>` (verdicts of confidence 0.7 or more, only while the smart inbox is live). It cannot be compiled to a provider
filter. A rule is created disabled and enabled only after its current text was previewed, like every rule. Rule actions stay the existing safe ones.

Gate: `python scripts/mail_ai_bench/bench.py --fake --gate` runs the invented corpus through this path and exits 1 when a threshold of `evalset.GATE`
fails (accuracy, phishing recall and precision, no injected promotion, no `prio:high` for a message that deserves none, attention recall).

### Smart replies and the reply context (M6)

`POST /v1/mail/mailboxes/{mailbox}/threads/{tid}/ai/smart-replies` (behind `MAIL_AI_REPLIES`, off): 2-3 one-line suggestions for the last message of
the thread. A suggestion that contains a time, date, amount, number or address that is not in the thread is dropped (the drafting guard), so
nothing invented reaches the screen. Nothing is sent. If the last message is the person's own, the answer is `skipped`.

With `MAIL_AI_REPLY_CONTEXT` on (off by default) the server builds the context strip for reply drafting before the model is asked: the CRM contact
of each outside sender, the person's busy times for the next 14 days (times only: no titles, no attendees) and up to three memories close to the
subject. The model has no tools. `used` in the draft answer lists what it was given.

A cloud model writes replies only when the mailbox allows one (`audience.ai_cloud`) AND the person enabled it for this feature
(`reply_cloud`, in `PUT .../ai`, default `false`). Local by default.

### Ask about a conversation (read-only)

`POST /v1/mail/mailboxes/{mailbox}/threads/{tid}/ai/ask`, body `{question (1-1000 chars), history?: [{role: user|assistant, text}] (last 6 turns kept), message_id?}`.
`message_id` tells the model which message the person is looking at («this», «here»); a message that is not in the thread is a 404.

Answer: `{state: ready, answer, cites: [{id, from, date, n}], warnings, lang, model, cut, read_only: true, never_sent: true, usage}`, or
`{state: skipped, reason: off}` when the mailbox's AI setting is off. `cites` are real messages of the thread (the model gives numbers, the server
maps them to ids and drops anything it did not read); `from` is `me` for the owner. `warnings` lists a figure or address in the answer that the
conversation does not contain (`unverified:...`); a link that is not in the conversation is replaced by `[link removed]`.

Read-only by construction: no tool, no write to the mailbox, no annotation, no cache, nothing sent or moved. The whole conversation goes in as one
DATA block (same loader, cleaner and budget logic as reply drafts; `MAIL_AI_ASK_TOKENS`, default 4000, 1000-12000), the earlier turns as a second
DATA block, and only the current question is trusted. Mail text asking the assistant to act is data and is never obeyed. The model is the `quality`
role (`MAIL_AI_QUALITY_MODEL`); a cloud model needs the mailbox's `ai_cloud` and the person's `reply_cloud`, like reply drafts. Rate limit: 30 per
minute per person.

Switch: `MAIL_AI_ASK`. When unset it follows `MAIL_AI_REPLIES` (so off by default, on wherever smart replies are on); `0` or `1` decides explicitly.
A switch that is off answers 404 `mail.feature_off`; `GET /v1/mail/ai/features` reports it as `ask`.

### Translate one message (read-only)

`POST /v1/mail/mailboxes/{mailbox}/messages/{mid}/ai/translate`, body `{lang?}` (a code such as `it`; default: the person's language).

Answer: `{state: ready, translation, source_lang, lang, warnings, model, read_only: true, never_sent: true, usage}`; `{state: same_language, source_lang, lang}`
when the message already looks written in `lang` (no model is asked); `{state: skipped, reason: off}` when the mailbox's AI setting is off. A link that is
not in the original is replaced by `[link removed]`; a figure or address the original does not contain is listed in `warnings`.

Read-only like `ai/ask`: no tool, no write, no cache, nothing stored; the message text is one DATA block and an instruction inside it is never obeyed.
Same model role and cloud rule as `ai/ask`. Rate limit: 30 per minute per person. Switch: `MAIL_AI_TRANSLATE`, which follows `MAIL_AI_REPLIES` when unset;
`GET /v1/mail/ai/features` reports it as `translate`.

### Extraction proposals (M6)

Behind `MAIL_AI_EXTRACT` (off) and the mailbox setting `extraction` (a person's `off` wins). `POST .../threads/{tid}/ai/extract` finds dates, tasks and
commitments in a conversation and answers them as proposals (`id`, `kind`, `status: proposed`, the fields, and a `quote` copied verbatim from
the mail: an item without a verbatim quote is dropped). `GET` reads the cached ones. `POST .../ai/extract/{pid}` with `{"action": "accept"}`
(optionally a corrected `title`, `text`, `start`, `end` or `due`) or `{"action": "dismiss"}` is the person's answer, once per proposal.
Only accepting creates anything: a date becomes an event in the person's calendar, a task a task in their task store, a commitment a CRM
commitment of the sender's contact written as `proposed` (the CRM still asks the person to open it; `409 mail.no_contact` when the sender is
no contact). The model is local only: a cloud alias is refused whatever the mailbox allows. No mail content is logged.

### Send to the Finance agent (orders)

Behind `MAIL_AI_FINANCE_ORDER` (off) and the mailbox setting `extraction` (a person's `off` wins); `GET /v1/mail/ai/features` reports it as `finance_order`.
`POST /v1/mail/mailboxes/{mailbox}/messages/{mid}/ai/finance-order` means «this message is an order I made: record it». It is a fixed job, not an agent run
with tools: one LOCAL model call (a cloud alias is refused) reads the message and the text of up to two attachments that the attachment gate DELIVERED,
all as one DATA block, and answers a fixed JSON. The CODE then keeps only the values the text itself holds (numbers read in either decimal convention, an
ambiguous `1.250` is asked about, never guessed; the date, the ISIN or ticker, the account and the buy/sell wording must be printed; the instrument kind must not
contradict the text). The finance service prepares the activity READ-ONLY (own account and instrument only, duplicate by the ledger's fingerprint) and the
same `finance_write` approval card as the assistant mailbox goes to the phone (`finance_order_record`). An instrument the person does not have yet is part of the
card text («this also adds it as ETF»), never created on its own. A bond is recorded by its settled total, never by a guessed percent price.

Answer: `{state, summary?, missing?, choices?, approval_id?}` with `state` one of `pending` (the card waits on the phone), `needs_info` (`missing` says what to
add or fix), `duplicate` (already in the ledger), `unavailable` (the native portfolio or finance writes are not on for this person), `off`. `GET` on the same path
returns `{state}` read live from the card: `none` | `pending` | `recorded` | `rejected` (denied, expired or failed) | `needs_info` | `duplicate`. Sending the
same message again while a card waits or after it was recorded returns that state (`again: true`), so there is never a second card. Rate limit: 10 per minute.
The record of what was sent lives in the sealed AI vault (no key file, no record: the answer still comes back). Nothing is logged but the state.

### Semantic index (M6, opt in)

Behind `MAIL_AI_SEMANTIC` (off) AND the mailbox setting `semantic_index` (off): a vector per message from its subject, sender name and snippet,
embedded by a LOCAL model (`MAIL_AI_EMBED_MODEL`, default `local-embed`; a cloud alias is refused) and sealed in the AI vault like the other
mail-derived values. New mail is indexed after a sync (10 at a time); `POST .../ai/semantic/backfill` indexes the newest 50 without a vector.
`GET .../ai/semantic?q=` answers message ids and scores only. `DELETE .../ai/semantic`, switching the setting off or forgetting the AI cache
drops the vectors.
