## 164. Proactive ERI: an event inbox, two-stage triage, a budget, and a log (2026-11-06, branch `feat/proactive`)

**Why.** The owner receives server alerts (ntfy topics, Healthchecks downs, script failures, image updates), mail, new Paperless documents, and forwards screenshots to a person who investigates. ERI should do that first pass — without becoming noise on the server: «non averlo che gira come un pazzo per ogni singola email». Every design choice below is about cost: code decides first, the model sees only what survives, in batches, under a hard budget.

### 164.1 The event inbox (`assist/proactive/store.py`)

One sqlite store (`PROACTIVE_STORE`, default `/data/proactive.sqlite`, 30 days) of **events**: `{id, user_id, source: infra|mail|documents|calendar, key, title, data, severity: info|warning|critical, status, rule, count, due, outcome, action}`. `key` identifies the thing inside its source (Healthchecks check, job name, a normalised alert text with the numbers taken out, the mail thread's root Message-ID, the document id, the pair of calendar events). **Coalescing:** a second occurrence while the first is still `queued` is merged into it (`count` + 1, latest text). **Cooldown:** an occurrence within the source's cooldown after the same key was handled is counted on the handled event instead of becoming a new one (infra: `PROACTIVE_INFRA_COOLDOWN_S`, 6 h; calendar: 7 days). So a flapping check is one event and a thread is one event. Statuses: `queued` → `done` | `digest` | `dropped` (stage-1 rule, `rule` names it) | `resolved` (an «up» arrived before the triage) | `failed`. Every LLM call is recorded (`llm_calls`: purpose, events, tokens, ms, ok): it is both the budget and the noise measure. Cursors keep what a polled source already saw.

**Sources.**
- **infra** — the existing `POST /v1/internal/push/infra` webhook (§P9, HMAC). When proactive infra is active for the route's user (the owner) the body goes into the inbox and the route answers `200 {status: queued|coalesced|handled|resolved|digest, proactive: true}` instead of pushing. «Active» = `PROACTIVE_ENABLED` and the owner's infra source on **and** a way to diagnose (read-only `stato_server` configured, or an `infra_agent`); otherwise the old plain push path is unchanged.
- **mail** — the person's own mailboxes (`mailboxes.for_user`, never the assistant's auto-reply mailbox), every `PROACTIVE_MAIL_POLL_S` (15 min): envelopes of the last two days, a message is read (peek, never marked read) only when new.
- **documents** — Paperless documents indexed since yesterday, from the RAG's document list (no call to Paperless), every `PROACTIVE_DOCS_POLL_S` (1 h).
- **calendar** — the next 7 days every `PROACTIVE_CAL_POLL_S` (6 h); overlapping timed events (all-day events never conflict). Rules only, no LLM: a conflict within 48 h is pushed, a later one goes to the digest.
- A first poll of mail or documents only sets the baseline (no burst on the backlog when a source is turned on).

### 164.2 Two-stage triage

**Stage 1, rules, no LLM** (`rules.py`, pure functions). Mail: our own addresses, denied senders (`deny_senders`), spam (`X-Spam-Flag`, SPF/DKIM/DMARC), newsletters and lists (`List-Unsubscribe`, `List-Id`, `Precedence`), promotions (subject words) → `drop`; automated senders (`noreply@`, `Auto-Submitted`, bounces) → `digest`, unless the subject has one of the person's `important_keywords`; VIP senders (`vip_senders`) → stage 2 sooner; everyone else → stage 2. Infra: an «up» or a positive outcome resolves the waiting «down» of the same key; image updates (diun) → digest; text in `infra_benign` → digest; text in `infra_critical` or a critical priority → `critical`. Documents: the `nobrain` tag → drop.

**Stage 2, LLM, batched** (`engine.py`). A mail or document waits `batch_minutes` (default **120**; a VIP mail `PROACTIVE_VIP_DELAY_S`, 10 min; an infra alert `PROACTIVE_INFRA_DELAY_S`, 3 min, so a flap that resolves itself costs nothing). When the oldest waiting event is due, **all** the waiting events of that source go in one call (up to `PROACTIVE_MAIL_BATCH` 15 mails, `PROACTIVE_DOC_BATCH` 8 documents; an infra alert is one call). Strict JSON schemas, the data wrapped as untrusted, the model `PROACTIVE_MODEL` (default the base model), on the LLM's **background lane** (`llm.background()`).
- **Budget** (per person, all sources together): `budget_hour` (default 4) and `budget_day` (default 12). Exhausted: an infra alert is still pushed as plain text («inviato senza diagnosi (budget esaurito)»: an alert is never lost); a VIP mail is pushed without a summary; other mail and documents wait an hour; what still waits when the day's budget is gone goes into the digest unanalysed. A failed call counts (no retry loop) and its batch waits for the next window; a crashing action closes its event (`failed`) with the plain alert, never retried every tick.
- **Quiet hours** (`quiet_start`–`quiet_end`, default 22:30–07:30): only `critical` infra is analysed and pushed; everything else waits for the end.
- **Never while a person is answered:** `llm.interactive_busy()` (an interactive call running or waiting) → nothing of stage 2 runs in that tick.

### 164.3 Actions (one per surviving event, nothing executed without the owner)

- **(a) infra** → diagnosis. With `infra_agent` set (a specialist agent with read-only server tools, e.g. the install's server agent), a consult sub-turn (§154) asks for «Cosa è successo / Causa probabile / Correzione proposta / Azione» (each model step counts in the budget); otherwise ERI runs read-only broker checks itself (`checks`, and `status` + `container-logs 40` of the containers the alert names, else `containers`) and makes **one** call. ONE notification: when the proposed action is an approvable server verb (`approvals.VERBS`, validated against the broker's whitelists) and approvals are configured, the **approval card is the notification** (`approvals.create(..., title=, body=)` — the diagnosis is its text, «Approva» runs the fix through the broker as in §P9 ops); otherwise a plain push with the three lines. **No auto-fix.**
- **(b) mail** → per batch, the important ones in **one** push («2 mail importanti», sender, subject, a one-line Italian summary); a reply draft (in the mail's language) is kept as a proposal. Not important → digest with its summary.
- **(c) documents** → category, what it asks, deadline and amount; a deadline within `doc_deadline_days` (30) → one push per batch and a **reminder proposal**; a later deadline → digest with the proposal; no deadline → digest.
- **(d) low value** → the day's digest, not a push.
- **Proposals** are frozen in the event (`action = {kind: reply|reminder|fix, state: pending|running|accepted|dismissed, …}`) and accepted only by the person: `POST /v1/proactive/events/{id}/accept {confirm: true, draft?}` sends the (possibly edited) reply from the mailbox the mail came in (`himalaya.send_raw(confirmed_by_user=True)`) or creates an all-day calendar event on the deadline; `…/dismiss`. A `fix` is approved only from its approval card (409 here). State moves are conditional (one winner).

### 164.4 The digest

At `digest_time` (default 18:30), once a day, code only: how many things ERI looked at and how many model calls it used, what the rules dropped (by rule), the low-value lines («Da sapere»), and the proposals waiting. Push category `briefing`, `source=proactive:digest`. Nothing to say → nothing sent.

### 164.5 Owner controls (web-first; apps via the same API)

- `GET/PUT /v1/proactive/prefs` — `{enabled, sources{infra,mail,documents,calendar}, budget_hour, budget_day, batch_minutes, quiet_start, quiet_end, digest_enabled, digest_time, vip_senders, deny_senders, important_keywords, infra_benign, infra_critical, infra_agent, doc_deadline_days}` plus `defaults`, `limits`, `infra_owner`, `infra_active`, `server_enabled`. Stored in the person's `proactive` block of the notification preferences file (`notify.user_section`). The infra fields only for the owner (ignored for anyone else). Always the caller's own data; a service token is refused.
- `GET /v1/proactive/events?day=YYYY-MM-DD` — the «Cosa ha fatto ERI oggi» log: every event with its status, the rule that dropped it, its outcome, its occurrences and its proposal (never the mail body); `stats`. `GET /v1/proactive/stats` — events, LLM calls, estimated GPU-seconds, budget used.
- Web: **Impostazioni → ERI proattivo** (`js/tabs/proattivo.js`, pure model `proattivo-model.js`): the sources, budgets, batch wait, quiet hours, digest, VIP/denied senders, important words, (owner) harmless/critical alert texts and diagnosis agent; then the day's log grouped «Aspettano te / Fatto / In coda / Nel riepilogo / Risolti da soli», the dropped counted by rule, the reply draft editable with «Invia la risposta a …», «Crea il promemoria del …», «Lascia perdere». Android: not yet; it reads the same routes when it gets the screen.
- `GET /v1/internal/status` gains `proactive {enabled, infra_active}`; job `proactive` (`POST /v1/internal/jobs/proactive`) runs one tick by hand. The in-process worker (`PROACTIVE_WORKER`, supervised, one tick per `PROACTIVE_TICK_S` = 60 s) needs no host cron.

**Defaults ship quiet:** every source off except infra alerts, so a deploy changes nothing noisy; and infra goes through the inbox only where a diagnosis is possible.

### 164.6 Noise, measured (simulation in the tests)

`tests/test_proactive.py::test_simulated_day_noise`: one day, defaults, mail and documents on — **150 mails** (45 newsletters, 25 promotions, 30 noreply notifications, 10 spam, 5 denied, 3 VIP, 32 from people in 12 threads), **30 alerts** (a check flapping down/up six times, a disk check failing four times, 10 image updates, a job failing twice, two free-text alerts), **10 documents** (3 with a deadline), one tick a minute until the next morning. Result: **12 LLM calls that day** (mail **6**, documents **2**, infra **4**) + 1 mail batch the next morning after the quiet hours; ≈ 5 400 prompt and 700 completion tokens that day, **≈ 19 GPU-seconds** estimated (21.5 with the next morning) (`PROACTIVE_PREFILL_TPS` 900, `PROACTIVE_GEN_TPS` 55); **9 pushes** (3 VIP mails, 4 diagnoses, 1 deadlines, 1 digest). The flaps cost nothing (resolved before the window), the repeated disk and job alerts one diagnosis each, the 10 updates and 131 of the 150 mails no model at all.

### 164.7 Environment

| Variable | Default | Meaning |
|---|---|---|
| `PROACTIVE_ENABLED` | `1` | `0` = off everywhere (webhook back to plain pushes) |
| `PROACTIVE_WORKER` | `1` | in-process tick loop |
| `PROACTIVE_STORE` | `/data/proactive.sqlite` | the event inbox |
| `PROACTIVE_MODEL` | base model | stage-2 model |
| `PROACTIVE_TICK_S` | `60` | tick interval |
| `PROACTIVE_INFRA_DELAY_S` / `_VIP_DELAY_S` | `180` / `600` | wait before an alert's / a VIP mail's analysis |
| `PROACTIVE_INFRA_COOLDOWN_S` | `21600` | a handled alert's repeats are counted, not re-pushed |
| `PROACTIVE_MAIL_POLL_S` / `_DOCS_POLL_S` / `_CAL_POLL_S` | `900` / `3600` / `21600` | poll intervals |
| `PROACTIVE_MAIL_BATCH` / `_DOC_BATCH` | `15` / `8` | events per call |
| `PROACTIVE_PREFILL_TPS` / `_GEN_TPS` | `900` / `55` | GPU-seconds estimate |

**Tests.** `brain-assist/tests/test_proactive.py` (mail/infra/document rules, thread key, quiet hours, conflicts; coalescing and flap resolution; cooldown; diagnosis as the approval card and an invalid fix ignored; read-only checks only; the agent's reply parsed; batch timing and one call per batch; budget deferral, VIP without LLM, infra without budget; quiet hours with critical infra; nothing while a person's call runs; a failed call counted and retried next window; a crashing action not retried; important mail → one push and the reply sent on accept; documents → deadline push and reminder created on accept, dismiss; calendar conflicts; mail poll baseline then new only; digest once a day and the day budget's leftovers; prefs API, validation, owner-only infra fields; the webhook queueing instead of pushing, and the old path when off; the job; the simulated day). `mem0-dashboard/tests/proattivo.test.mjs` (form round trip, owner-only fields, validation, log grouping and actions).

