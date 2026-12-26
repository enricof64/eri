# Agents, proactive and autonomous: work-package contracts W0-W7

Status: design / work order, 2026-11-19. Docs only. Nothing here is implemented. Parent plan: `2026-11-16-agent-evolution.md` (section 14 has the code-verified state and the merged research).

## Riepilogo in italiano

- Otto pacchetti di lavoro (W0-W7), ognuno con un **contratto**: scopo, file che possiede (così agenti in parallelo non si pestano i piedi), modello dati (solo aggiunte), endpoint con JSON di esempio, flag (**tutti spenti di default**), cosa mostrano web/Android/iOS, test, criteri di accettazione, stima e rischi.
- Ordine: **W0** (controllo dell'esito dopo un'azione confermata) e **W1** («Serve a te», una scheda per persona) partono subito e sono indipendenti; poi **W3**, **W2**, **W4** in parallelo; poi **W5**; infine **W6** e **W7**. Gli intrecci veri sono su `schedules/runner.py` (W4, W5, W6: in serie), su `tickets/agent_gateway.py` (W3, W7: in serie) e su `studio-ui.js` (W2, W3, W5: un solo aggancio, aggiunto da W3).
- **F1 è chiusa** (`approval_policy.py`, old PR 375): l'autonomia P3 può partire. Restano due note per W0: il gate è in `evaluate()` e non in `apply()`, e F4 (`""` tra i canali interattivi).
- **Regola di rilascio:** tutto si fonde con i flag spenti; **nessun cambio di comportamento degli agenti in produzione prima dell'onboarding della compagna del titolare (21-22/11)**; W0 e W1 sono i primi ad accendersi dopo.

## 0. Shared rules for every package

1. **Additive only.** New columns/tables/fields never change an existing meaning; absent = today's behaviour. A rollback of the code must leave old rows readable (sqlite: `ALTER TABLE ... ADD COLUMN` guarded like `schedules/store.py` `_ADDED`; agents: next migration number, today **8**; Postgres: the next free `packages/brain_core/db/migrations/00NN_*.sql`, today after `0018`, always `IF NOT EXISTS`).
2. **Flags OFF by default.** Named `AGENT_*` or `NEEDS_YOU_*`, read by a function at call time (so tests can monkeypatch; see `autonomy._flag`). A flag off = the code path is byte-for-byte today's. Where a flag is also visible to clients, it is returned in the existing capability/catalogue payload (`GET /v1/agents/catalogue` `autonomy` block, `features.py` for the install-level rows), never inferred by the client.
3. **No model-callable writer.** Nothing a model can call may change a flag, an agent's autonomy, a schedule, a proposal or a note budget (canary tests as in `tests/test_agent_autonomy.py`). Text from tools, mail, web and other agents is data (`untrusted.wrap`), never instructions.
4. **Identity.** Every endpoint resolves a `Principal` through the existing auth (`require_principal`), scopes by person; work spaces keep their rules (`spaces.space_id(p)`), personal agents are invisible in a space. A service token is refused on person-private routes.
5. **Public repo.** No personal data, hosts, IPs or secrets in code, fixtures or docs; fixtures are synthetic.
6. **SPEC.** Each package adds its own `docs/brain-assist/spec/NNNN-*.md` section **at implementation time** (the number is taken at merge, `scripts/spec-sections.py` rejects duplicates; this file reserves none). i18n for user-visible strings (`i18n/`, `scripts/i18n-lint.mjs`, `ui-lint.mjs`). Model-facing text stays English.
7. **Tests** in the repo's existing style (pytest with fakes in `brain-assist/tests/`, JS model tests next to the dashboard module, Kotlin `commonTest`). A package is not done without its acceptance list passing.
8. **Commits:** `Signed-off-by` and `Assisted-by: AI`, as in `CONTRIBUTING.md`. One package = one branch = one PR; no package edits another package's owned files except through the hook points named in section 9.

Effort scale: S <= 2 days, M 3-5, L 6-10 (one agent, including tests and SPEC).

## 1. W0 «Outcome check» (deterministic reviewer)

**Goal.** After a two-step (preview, then confirm) action executes, compare *what the server's result says it acted on* with *what the person approved* (the preview target stored when the card was created). A confirmed mismatch turns the outcome red and pushes. It is the deterministic first step of the «independent reviewer» idea; no model call. Motivation: the 2026-11-18 incident of SPEC §394 (card said one film, the confirm step deleted another) was fixed at the **label**; nothing yet checks the **effect**.

**F1 state (verified 2026-11-19).** Closed (`157f4435`, #375; see parent plan 14.4). W0 includes the two residual hardening items: (a) `apply()` also refuses `auto` for a class whose server is known not to declare `readOnlyHint` when the registry knows it (otherwise the rule is stored but never fires and the UI lies); (b) F4: `evaluate()` treats an empty channel as `ask` (remove `""` from `INTERACTIVE_CHANNELS`) and `suspended.rebuild` keeps the `auto_resume`/`eval`/`long_job` markers. Both hardening edits only matter while the approval policy is on (`approval_policy.enabled()`); with the policy off (today's default) `evaluate()` already returns `ask` first, so they change nothing, and the snapshot test says exactly that instead of claiming identity for the policy-on path. Gate for autonomy P3: met; W5 may start.

**Owns.**
- NEW `brain-assist/assist/outcome_check.py` (pure functions + the verdict type).
- EDIT (small, listed hook points only) `brain-assist/assist/mcp_client/registry.py` (freeze the preview target into the approval payload in `_ask_approval`; call the check at the end of `execute_approved`), `brain-assist/assist/approvals.py` (`_outcome` carries `outcome_check`; card payload field), `brain-assist/assist/approval_policy.py` (hardening a, b).
- NEW tests `brain-assist/tests/test_outcome_check.py`.
- Web: NEW `mem0-dashboard/js/chat/outcome-badge.js` (+ model test); Compose: one field in the existing approval outcome model.

**Data model (additive).**
- Today `_PREVIEWS` (`registry.py:62`) is an in-process dict that expires and is lost on restart, and only `payload.preview.{tool,args}` is frozen into the approval row. New: when the card is created, also freeze the target fields into the payload: `payload.preview.target = {"to_confirm": "...", "effect": "...", "label": "..."}` (the same clipped strings `_remember_preview` stores as `da_confermare`/`effetto`/`etichetta`). Old rows have no `target`: the check returns `unknown`.
- Approval row result JSON gains `outcome_check`: `{"verdict": "match|mismatch|unknown|skipped", "expected": "...", "found": "...", "field": "..."}`. Strings are clipped (120) and passed through the existing redaction; never the full result.
- No migration (approvals payload and result are JSON text).

**Algorithm.**
1. Only for `kind: mcp` approvals whose payload has `preview.target.to_confirm` (or `label`).
2. Extract the *named targets* of the confirm result with the §395 normaliser (quoted strings, capitalised names, 3+ digit numbers, e-mail addresses, URLs, file names) from the result's structured fields first (`titolo`, `title`, `name`, `item`, `oggetto`, nested one level), then from its text.
3. `match` if every named thing of the stored target appears in the result (case/accents/whitespace normalised) **or** the result's own target field equals it. `mismatch` only if the result *does* carry a target field (or a named thing) and none of the approved target's named things is in it. **No target field in the result = `unknown` (amber), never red.**
4. `mismatch`: outcome status `warning_mismatch`, outcome row red with expected/found, one push (category `approval`, once per approval id, ignores quiet hours because a wrong deletion is not noise), recorded in the undo log as `unknown` class so nothing is claimed reversible. The action is **not** reverted (no inverse is known).
5. Never raises into the turn; a bug = `skipped` + log.

**API.** No new route. Existing payloads gain the field:
```json
GET /v1/app/approvals/{id}
{"id":"ap_1","status":"executed","outcome_title":"Deleted «Film A»",
 "outcome_check":{"verdict":"mismatch","expected":"Film A","found":"Film B","field":"verra_cancellato.titolo"}}
```
A debug read for the owner: `GET /v1/app/approvals/{id}/outcome-check` (same JSON), 404 if none.

**Flags.** `AGENT_OUTCOME_CHECK=off|shadow|on` (default `off`). `shadow` computes and logs counters (no UI, no push); `on` shows and pushes. `AGENT_OUTCOME_CHECK_PUSH=0` keeps the badge but not the push.

**Clients.** Web chat and dashboard outcome row: green check on `match`, amber «not verifiable» on `unknown` (collapsed, no push), red with «you approved X, the server acted on Y» on `mismatch`. Android and iOS (common Compose approval outcome row): same three states from the same field; unknown fields ignored by old apps.

**Tests.** Match (flat and nested title); mismatch from the 2026-11-18 incident fixture (Jellyfin collection vs Radarr film); unknown when the result has no target; old approval without `target`; restart between preview and confirm (target comes from the row, not from `_PREVIEWS`); a hostile result string cannot make a mismatch look like a match (injection text with the expected name only in a free-text sentence is not accepted when a structured target field disagrees); redaction (no token in `expected/found`); push once; flag off = identical outcome payload (snapshot); F4: empty channel asks; `apply()` refuses the listed verbs. Property test: `match` is symmetric under accent/case changes.

**Acceptance.** All tests green; `shadow` run over a recorded day of approvals produces counters and no user-visible change; the incident fixture is `mismatch` and pushes exactly once; no extra model call anywhere.

**Effort.** M. **Risks.** False red on tools whose result names the target differently (hence `unknown` by default and shadow first); a result that echoes the *requested* target even when it acted on another (cannot be caught without the server's cooperation: documented limit); the preview target is clipped to 120 chars (long titles compare on the clip).

## 2. W1 «Needs you» (Serve a te)

**Goal.** ONE card per person that lists, from signals that **already exist**, what is waiting for that person. It is a *view*, not a store: computed on read, never posted when empty, scoped to the caller (a second household member never sees owner/admin items such as server alerts or connectors she cannot manage). It also feeds a section of the morning brief.

**Signals (all with an existing read path; no new store).**

| Signal | Read path today | Who sees it |
|---|---|---|
| Pending approvals (and groups) | `approvals` store, `GET /v1/app/approvals` | the approver (owner token or real web login) |
| Unanswered ask cards | **v2 / `degraded` in v1.** `ask_user.py` stores the questions on the assistant message, but no query finds unanswered ones without scanning messages across conversations. v1 reads only conversations the person opened in the last 24 h through the history store's existing per-conversation read; if that index is not cheap, the kind is omitted and `degraded:["ask"]` is returned | the person |
| Agent proposals waiting | `agent_proposals` via `agents/autonomy.digest_lines` / `GET /v1/agents/proposals` | people who may edit that agent |
| Failed cron jobs and agent schedule runs | `schedule_runs.status in (failed, interrupted)` in the last 24 h, not already seen | the schedule's owner |
| Blocked connectors | `mcp_client/store.py` server row `last_error` (`mcp.blocked`, auth failures) | whoever owns the server; install-wide connectors only the owner |
| Drafts waiting | proactive events with `action.state = pending` (reply draft, reminder, §164.3) | the event's person |
| Proactive digest | `proactive/store` `digest` lines (§164.4) | the person |
| (W3, when on) agent «proposed done» tickets | gateway list | the ticket's reporter |

If a signal has no read path for a given person, it is simply absent (`GET` never errors for one failing source: each source is read in `_safe`, a failure is reported as `degraded: ["connectors"]`, **never as «nothing waiting»**).

**Owns.**
- NEW `brain-assist/assist/needs_you.py` (collectors, scoping, pure `build(facts)`), NEW `brain-assist/assist/needs_you_routes.py`, NEW `brain-assist/tests/test_needs_you.py`.
- EDIT `brain-assist/assist/jobs.py` (the brief: ONE new fact key `serve_a_te`; **W1 is the only package that edits `jobs.py`**), `brain-assist/assist/main.py` (router include, one line).
- Web: NEW `mem0-dashboard/js/tabs/serve-a-te.js` + `serve-a-te-model.js` (+ model test), NEW section registered in the dashboard tab list; i18n keys.
- Compose: NEW `apps/brain-android/core/today/.../NeedsYouCard.kt`, NEW `core/network/.../NeedsYouApi.kt` (shared by ERI Chat and ERI Brain; the card is a view of the same JSON, rendered at the top of the Today screen).

**Data model.** None. «Edited in place»: because the card is computed on read, a re-read is always the current state; the history store cannot edit message text (only `update_message_meta`, `history/store.py:622`), so nothing is ever posted into a conversation. Push: one notification only when the count goes from 0 to >0 for an item of kind `approval`/`failed`/`blocked` (existing push paths; the card itself is silent). Dismiss/snooze is **out of scope for v1** (it would need a store); an item leaves when its source is resolved.

**API.**
```
GET /v1/app/needs-you            (caller's own, same auth as /v1/app/approvals)
200 {"generated_at":1763560000,"count":3,"degraded":[],
     "items":[
      {"id":"ap:ap_9","kind":"approval","title":"Delete the calendar event «Dentist»","since":1763559000,
       "action":{"type":"open","target":"approvals","id":"ap_9"},"severity":"normal"},
      {"id":"pr:prop_3","kind":"agent_proposal","title":"Weekly report agent wants to create 2 drafts","since":1763550000,
       "action":{"type":"open","target":"agent_proposals","id":"prop_3"},"severity":"normal"},
      {"id":"cn:srv_2","kind":"connector","title":"Could not read «Analytics»: reconnect","since":1763500000,
       "action":{"type":"open","target":"connector","id":"srv_2"},"severity":"warning"}]}
200 {"count":0,"items":[],"card":null}   # empty: clients draw nothing
```
`kind` is one of `approval, ask, agent_proposal, failed_run, connector, draft, digest, proposed_done`. `id` is stable (`<kind prefix>:<source id>`) so clients merge by id and a card updates in place. At most 12 items; `count` is the true number.

**Brief.** `facts["serve_a_te"] = [lines]` (max 6, same wording as the titles) only when `NEEDS_YOU_BRIEF=1` and non-empty; the brief prompt gets one line telling the model to quote them as «waiting for you», never to invent others; a brief with no items has no such section.

**Flags.** `NEEDS_YOU_ENABLED` (default `0`: route returns 404 `needs_you.disabled`), `NEEDS_YOU_BRIEF` (default `0`), `NEEDS_YOU_MAX_ITEMS` (default 12, only lowered), `NEEDS_YOU_PUSH` (default `0`).

**Clients.** Web: «Serve a te» section (own tab entry, count badge), one row per item with the one action each. ERI Chat and ERI Brain (common Compose `core/today`): card at the top of Today, hidden when `count = 0` or the field is missing (old server). iOS uses the same common module.

**Tests.** Scoping matrix (owner vs second member vs a space: no owner/admin items for the member; a space member sees only the space's items); empty = `card:null`, no push, no brief section; each collector with a fake store; a failing collector reports `degraded` and does not drop other items; stable ids; item cap; no content leaks (titles are built from labels the person already saw, secrets redacted); flag off = 404 and brief unchanged (snapshot of the facts dict); push only on 0 to >0; ask card answered disappears.

**Acceptance.** With the flag on and synthetic fixtures for all eight signals, the endpoint returns the right items per person in under 300 ms; never an empty card; the brief fact appears only when non-empty; flag off leaves `jobs.py` output identical.

**Effort.** L. **Risks.** A collector that is slow (each runs with a 1.5 s budget); the «unanswered ask card» signal has no cheap read path (v1 limited as above, `degraded` otherwise); leaking admin noise to a second member (the scoping matrix is the main test); duplication with the existing brief lines (`proposte_di_agenti_in_attesa` stays; `serve_a_te` is the superset and the model is told not to repeat).

## 3. W2 «Per-agent scratchpad memory»

**Goal.** An agent keeps a few durable notes of its own (last report numbers, open ideas, what to check next time) without a fifth memory layer and without writing into the person's personal facts. It is the P5 scratchpad of the old plan, **redefined**: not a new table, a scope on the memory layer that already has tags, provenance, archive and review.

**Design.**
- A note is an existing memory row with `metadata: {"type":"agent_note","agent_id":"<id>","space_id":<or null>}` and tag `agent:<id>`. One fact per line, **rewritten** by the agent, not appended.
- **Budget (always loaded):** at most `AGENT_NOTES_MAX_LINES` (default 40) lines / `AGENT_NOTES_MAX_BYTES` (default 4096) of the agent's notes are injected at the start of each of ITS turns, wrapped with `untrusted.wrap` (a note is a persistent injection channel). Overflow: the oldest lines move to an **archive** row (`tag agent_note_archive`), **written before** the active note is shortened; a failure to write the archive aborts the rewrite.
- **Isolation (the retrieval leak).** Agent notes live in the person's mem0 scope, so `search_memories`/`ask_brain` would return them. `mem0api/memories.py` already excludes `superseded`/`archived` tags (`memories.py:96`); W2 adds, **only when `AGENT_NOTES_ENABLED=1`** (flag off leaves every query's SQL untouched; rows cannot exist then), an exclusion of `agent:*` tags and `type=agent_note` from every general search/list/graph/ask path, and an explicit include only for the owning agent's loader and the owner's Studio panel. Test: no general search ever returns a note; with the flag off the generated SQL is identical (snapshot).
- **Redaction:** before writing, credential-looking strings (tokens, keys, IBANs, long hex/base64, `Bearer`, `sk-...`) are replaced by `«redacted N chars»` (reuse `approvals.is_secret_key`/`redact`-style regexes and the privacy guard patterns).
- **Change journal with undo:** every rewrite stores `{at, run, before_hash, after_hash, diff_summary}` in the note's `metadata.journal` (last 20) and the previous full text in the archive row; `POST .../undo` restores the previous version (itself journaled).
- **Gauge:** `loaded_lines/total_lines`, `not_loaded` count, bytes; shown in the Studio.
- **Per-agent on/off:** `agents.meta.notes = {"enabled": bool}` (JSON, no migration), default absent = off. Off = nothing loaded, no tool offered, existing notes kept.
- **Writer:** ONE tool `agent_notes_rewrite(lines: [str])` offered only to the agent itself, only when its notes are on, only in a turn that agent runs (never in a consult sub-turn or for ERI). Cap: 1 rewrite per run; version check (`expected_version`) so two runs cannot interleave; never promoted to the person's memories.

**Service split.** The agent record, `can_edit`, the loader, the tool and **all `/v1/agents/{id}/notes*` routes live in brain-assist** (`agents/notes.py`, `agents/notes_routes.py`). mem0-api only provides the storage primitive (an internal, token-protected read/write of rows with `type=agent_note`) and the exclusion from every general read path; it exposes **no** agent-facing route.

**Owns.**
- NEW `mem0-api/mem0api/agent_notes.py` (internal storage primitive only), EDIT `mem0-api/mem0api/memories.py` (the `agent:*` exclusion only, one helper `_exclude_agent_notes`, **gated on `AGENT_NOTES_ENABLED`**), EDIT `mem0-api/server.py` (one include line), NEW `mem0-api/tests/test_agent_notes.py`.
- NEW `brain-assist/assist/agents/notes.py` (loader, tool, redaction, gauge), NEW `agents/notes_routes.py`, NEW `brain-assist/assist/tools/agent_notes.py` (tool registration), EDIT `brain-assist/assist/prompt.py`/`orchestrator.py` only at the one spot where the agent's `knowledge_block` is built (hook point; a function call). NEW `brain-assist/tests/test_agent_notes.py`.
- Web: NEW `mem0-dashboard/js/chat/studio-notes.js` + model (panel registered through the Studio hook, section 9).

**Data model.** No new table. Memory metadata keys above; `agents.meta.notes.enabled`. Archive and journal as memory rows. (Memory rows already have provenance: `kind = agent`.)

**API.**
```
GET  /v1/agents/{id}/notes
200 {"enabled":true,"version":7,"lines":["Report week 46: 1,240 visits","Check the SEO draft on Monday"],
     "gauge":{"loaded":2,"total":2,"max":40,"bytes":61,"max_bytes":4096,"not_loaded":0},
     "journal":[{"at":1763560000,"run":"run_8","summary":"+1 line, -0"}]}
PUT  /v1/agents/{id}/notes        {"lines":["..."],"expected_version":7}   # the OWNER edits in the Studio; 409 on stale version
POST /v1/agents/{id}/notes/undo   {}   -> 200 same shape
PATCH /v1/agents/{id}             {"notes":{"enabled":true}}               # additive field of the agent
```
Edit rights as for the agent (`can_edit`); a work-space agent's notes belong to the space scope.

**Flags.** `AGENT_NOTES_ENABLED` (install switch, default `0`: the field and routes are 404, nothing loaded), `AGENT_NOTES_MAX_LINES`, `AGENT_NOTES_MAX_BYTES` (only lowered).

**Clients.** Web Studio: «Notes» panel in the agent's edit screen (lines, gauge «N lines not loaded», journal with Undo, edit, per-agent switch). Android/iOS: read-only list and gauge in the agent screen (v2; the web is the editing place, as for the other Studio settings per the owner's «web first» rule).

**Tests.** Rewrite replaces (does not append); overflow archives first and a failing archive aborts; redaction table; no general search/ask/graph returns a note (the leak test, the main one); injection text inside a note is wrapped on load and cannot change the agent's tools or autonomy; version conflict 409; undo restores and is journaled; per-agent off loads nothing; a consult sub-turn never gets the tool; a space agent's notes never appear in the person's scope and vice versa; flag off = prompt byte-identical (snapshot).

**Acceptance.** An agent can keep and update notes across three runs within budget; the owner sees, edits and undoes them; the leak test passes; flag off changes nothing.

**Effort.** M. **Risks.** The exclusion must cover every read path of memories (search, list, graph, ask, consolidation/distil jobs, export): a missed path is a leak, hence the test enumerates the routers; the distil/consolidation jobs must skip `agent_note` rows (otherwise they would be turned into «facts about the person»); prompt-cache impact: notes load after the cached prefix (volatile block), not before the tools block.

## 4. W3 «Proposals queue + human-only close»

**Goal.** (a) A real inbox for the existing `agent_proposals` (SPEC §264.3) in web and apps, plus a push and a morning-digest line. (b) Agents may *propose* that a ticket/task is done; **only a person closes it**. Nothing is ever executed automatically.

**Today.** REST exists (`GET /v1/agents/proposals`, `GET /v1/agents/{id}/proposals`, `POST .../approve|reject`, `agents/routes.py:373-430`), the web Studio shows Approve/Reject inside one agent's edit screen (`studio-ui.js:955-962`), and the brief lists them (`jobs.py:362`). Missing: a cross-agent inbox, apps, a push, and the closure rule. Tickets today: an agent may `transition`; `close` defaults to an approval card (`agent_gateway.py:57-61`) but an owner may set it to `allow`.

**Owns.**
- NEW `brain-assist/assist/agents/proposals_inbox.py` (list/group/summary helpers, push), EDIT `agents/routes.py` only to add `GET /v1/agents/proposals/summary` (new route, no change to the existing ones).
- EDIT `brain-assist/assist/tickets/agent_gateway.py` (the closure rule: **W3 owns this file first; W7 afterwards**), `eri-coding-mcp/server.py` docstring of `transition_ticket` (text only).
- Web: NEW `mem0-dashboard/js/chat/proposals.js` + model; **W3 adds the single Studio hook** (`studio-panels.js` registry plus one `registerPanel` call site in `studio-ui.js`) that W2 and W5 then use.
- Compose: NEW `app-chat/.../agents/ProposalsScreen.kt` and additions in `core/network/.../AgentsApi.kt`, `core/model/.../Agents.kt` (autonomy/proposal fields, additive, `ignoreUnknownKeys` already).
- NEW tests `brain-assist/tests/test_proposals_inbox.py`, `tests/test_ticket_human_close.py`.
- Does **not** edit `jobs.py` (the digest line already exists; W1 owns the brief).

**Data model.** `agent_proposals` unchanged (migration 7). The closure rule uses the project's existing workflow: «proposed-done» is **a status of category `review`** (every workflow already has `review` in `CATEGORIES`, `packages/brain_core/scopes/tickets.py:25`), plus a comment `proposed done: <note>` and an event. No new state column. A project without a `review` status falls back to the first `started` status plus the comment and the label `proposed-done`.

**Closure rule.** When `AGENT_PROPOSED_DONE=1`, in the agent gateway (principal is an agent token) any `transition` or `close` whose target category is `done` or `cancelled` is **never executed and never turned into an approval card**: the response is `202 {"state":"proposed_done"}`, the ticket moves to `review` with the comment, the ticket's reporter/assignee person gets one push («<agent> thinks #12 is done»). The person closes it from the normal UI (a human principal, unchanged). The space policy value `allow` for `close` is **ignored** for agents when the flag is on. Human principals are untouched. ERI Task items: the same rule is intended, but the task API path and whether the task backend can hold a «proposed done» marker were **not verified**: it is a follow-up (section 11), not part of W3's acceptance.

**API.**
```
GET /v1/agents/proposals/summary
200 {"pending":3,"by_agent":[{"agent_id":"ag_1","name":"Weekly report","pending":2,"oldest":1763500000}]}

POST /v1/work/agent/tickets/{ref}/transition   {"status":"Done"}     (agent token, flag on)
202 {"state":"proposed_done","ticket":"ERI-12","moved_to":"In review"}

POST /v1/agents/proposals/{id}/approve    # unchanged; 409 on a second click
```
Proposals list gains `label`, `agent_name`, `age_s` (additive).

**Flags.** `AGENT_PROPOSED_DONE` (default `0`), `AGENT_PROPOSALS_PUSH` (default `0`: one push per run that created proposals, silent hours respected), `AGENT_PROPOSALS_INBOX` (default `0`: the summary route and the apps' entry).

**Clients.** Web: «Proposals» list across agents (grouped by agent, each with the frozen call as readable text, Approve/Reject, link to the agent's home conversation). Android/iOS ERI Chat: Agents → Proposals screen with the same actions; the strong approver rule (owner's token or real web login) is enforced by the server, the app only shows the server's 403 as text. Ticket views show a «proposed done» chip on a `review` ticket with that comment.

**Tests.** Agent transition to `done` returns 202 and never closes, also with policy `allow` and with `approve`; human principal closes as before; a project without `review`; an agent cannot approve its own proposal or any proposal (canary: no registered tool touches proposals); second approve 409; summary counts per person and space; push once per run; flag off = gateway behaviour byte-identical (existing gateway tests unchanged and passing).

**Acceptance.** With flags on: an unattended agent cannot close anything; proposals show in web and app and the push arrives; with flags off nothing changes.

**Effort.** M. **Risks.** An integrator relies on agents closing tickets with `allow` (flag off by default, documented); the strong-approver requirement makes app approval impossible on a weak token (by design, the screen explains it); `review`-category naming varies per project workflow.

## 5. W4 «Checks before model» for scheduled/unattended runs

**Goal.** An unattended agent run costs no model call when there is nothing new. Plain-code **checks** run first (calendar next 36 h, mail since a cursor, failed jobs, ticket state); a quiet tick makes no model call. This extends §164 (two-stage triage for events) to **agent schedules**.

**Today.** `schedules/runner.py` `tick()` claims a due slot and `execute_run` always starts a model run in the agent's own conversation (`agent:<id>:auto`). A slot later than the grace period is recorded `missed` and skipped (`runner.py:489`); there is no catch-up, no backoff, no cursor, no per-job model, no overlap rule beyond «one at a time» in `run_pending`.

**Owns (first on `runner.py`; W5 and W6 come after).**
- NEW `brain-assist/assist/schedules/checks.py` (registry, built-in checks, cursor store, answer schema), NEW `schedules/reliability.py` (overlap, catch-up merge, backoff with jitter), NEW tests `tests/test_schedule_checks.py`, `tests/test_schedule_reliability.py`.
- EDIT `schedules/runner.py` at **three hook points only**: `tick()` before `store.claim` (`checks.gate(sch)` returns `quiet` or the items; catch-up merge instead of `missed` when enabled), start of `execute_run` (reads `checks_result` to build the model's input), end of `execute_run` (`checks.commit(...)`, `reliability.on_result(...)`, token count written to `schedule_runs.tokens`). These call sites are the only edit; everything else lives in the new modules.
- EDIT `schedules/store.py`: additive columns on `schedules` (`checks` JSON, `model_override` TEXT, `failures` INTEGER, `backoff_until` REAL) via `_ADDED`; NEW table `schedule_cursors` (same sqlite file).
- `schedules/routes.py`: additive fields on create/patch/read.

**Data model (additive).**
- `schedules.checks`: JSON list, e.g. `[{"id":"calendar_36h"},{"id":"mail_since"},{"id":"failed_jobs"},{"id":"ticket_state","project":"ERI"}]`. NULL = today's behaviour (no checks).
- `schedule_cursors(schedule_id, check_id, cursor TEXT, seen_ids TEXT, updated REAL, PRIMARY KEY(schedule_id, check_id))`: ids and times only, never content.
- **Design decision (claim mechanism).** `tick()` claims a due slot and writes the run row in the same transaction before anything executes (`schedules/store.py` docstring, `claim`). So the checks run **inside `tick()` before `store.claim`** (pure code, no I/O beyond the readers, bounded by a 2 s budget per schedule): a quiet schedule is *not claimed as a run*; its `next_run` is advanced with the existing conditional update, and `last_checked_at`/`quiet_streak` are updated on the schedule row. No run row, no history flood. When the check has news, `tick()` claims as today and passes the check result to `execute_run` through the run row's new additive column `checks_result` (JSON, ids and titles only). `execute_run` therefore needs only the end hook (`checks.commit`). `RUN_STATUSES` is unchanged.
- `schedule_runs` gains additive `tokens INTEGER` (owner: **W4**, through `_ADDED`; W5's usage meter reads it) and `checks_result TEXT`.

**Behaviour.**
1. Each check is a pure function `(principal, cursor) -> CheckResult{items:[{id,title,detail}], new_cursor, read_ok}`. Built-ins reuse existing readers: calendar (`brain.calendar_events`), mail envelopes since cursor (`mailboxes.for_user`, peek only, as proactive §164.1), `schedule_runs` failures, ticket list for a project.
2. If every check has `read_ok` and zero new items: **quiet**: the slot is not claimed as a run, no model call, `last_checked_at` updated, one metric increment. If any read failed: the run is `failed`-class «could not check», never quiet (a failed read is never «nothing new»), with backoff.
3. If items exist: the model gets them wrapped as data with their ids and must answer a **strict JSON** `{"quiet":true}` or `{"items":[{"id":"...","action":"report|propose|ignore","text":"..."}]}`. An unreadable answer fails the run and is never posted. Ids not in the offered set are dropped.
4. **Cursors advance only after the answer is accepted** (and, for `report`, after the post succeeded). Ids are deduplicated across runs through `seen_ids` (bounded to the last 500).
5. **Per-job model override:** `schedules.model_override` (a model alias the person may use; cheap model for a simple check); default = the agent's model.
6. **Reliability.** No overlap: a run of the same schedule still `running` skips the tick (checks may continue, the model step waits). Catch-up: missed slots since the last run are **merged into one** run (grace window `AGENT_SCHEDULE_CATCHUP_MAX_H`, default 24). Backoff: after a failure the next try waits 15 min doubling to 4 h with ±20% jitter, one notice per failure streak (not per failure), reset on success.
7. **Local-model protection.** Runs use the background lane (`llm.background()`), do not start while `llm.interactive_busy()` (they wait, bounded), and count against a per-person daily unattended-run cap (`AGENT_UNATTENDED_RUNS_PER_DAY`, default 24, per-schedule tunable and **warned about, not silent**).

**API.**
```
PATCH /v1/schedules/{id}
{"checks":[{"id":"calendar_36h"},{"id":"mail_since"}],"model_override":"eri-nothink"}
GET  /v1/schedules/{id}
200 {"id":"sch_1","checks":[...],"last_checked_at":1763560000,"quiet_streak":14,"failures":0,"backoff_until":null}
GET  /v1/schedules/checks            # catalogue of built-in checks {id, title, params}
```

**Flags.** `AGENT_CHECKS_ENABLED` (default `0`: `checks` fields ignored and not exposed), `AGENT_SCHEDULE_CATCHUP` (default `0`: `missed` as today), `AGENT_SCHEDULE_BACKOFF` (default `0`), `AGENT_UNATTENDED_RUNS_PER_DAY`.

**Clients.** Web schedule list shows «checked 14:02, nothing new» (from `last_checked_at`/`quiet_streak`, so it does not depend on run rows) and the check list per schedule; the alarm-clock panel of W5 embeds it. Android/iOS: the same line in the schedule row (additive fields).

**Tests.** Quiet tick makes zero model calls, claims no slot and writes zero run rows (counter asserts), while `next_run` still advances exactly once; failed read is not quiet; cursor unchanged when the answer is malformed, advanced when accepted; dedup by id; unknown ids dropped; injection in a mail subject cannot add items; catch-up merges N missed slots into one run; no overlap; backoff schedule with seeded jitter; one notice per streak; per-job model used; background lane and `interactive_busy` respected (fake llm); flags off = `tick()`/`execute_run` identical (existing `test_schedules*` untouched and passing); migration on an old sqlite file.

**Acceptance.** A schedule with checks on a day with no news makes 0 model calls over 48 simulated hours; with news, exactly one call per batch; an old database opens without error.

**Effort.** L. **Risks.** `runner.py` is shared with W5/W6 (serial chain); mail checks must not mark mail read (peek); catch-up merging a day of mail into one prompt can be large (batch cap as §164: 15); the 24-runs/day cap of the source product is deliberately **not** a hard throttle here, it is a per-person default with a visible warning.

## 6. W5 «Autonomy P3 UI + home channel»

**Goal.** Make autonomy usable and visible: the toggle and alarm clock inside the agent's edit screen, a pinned **home channel** per agent where the agent posts its autonomous work, pending approvals and status, a roster with live status, and per-agent caps with `stops: unattended` semantics.

**Today.** Web Studio already has the autonomy selector (`studio-ui.js:929`), alias, consult opt-ins and a monthly budget (SPEC §264.1/§264.4). The home conversation already exists (`agent:<id>:auto`, `schedules/runner.py:234`) but is not pinned or labelled and nothing lists agents by state. Android/iOS have none of it. Schedules with `agent_id` exist (web: Automation tab), not inside the agent's screen.

**Owns (after W4 on `runner.py`, after W3 for the Studio hook).**
- NEW `brain-assist/assist/agents/roster.py` (status derivation), NEW `agents/home.py` (home channel helper: pin, status line), NEW `agents/caps.py` (usage meter, `stops: unattended`), NEW routes file `agents/roster_routes.py`; tests `tests/test_agent_roster.py`, `tests/test_agent_caps.py`.
- EDIT `schedules/runner.py` at two hook points (W4's hooks plus `caps.check_unattended(sch)` before the run and `home.post_status(...)` after); **only after W4 is merged**.
- Web: NEW `mem0-dashboard/js/chat/studio-alarm.js` (alarm clock panel, uses `/v1/schedules` with `agent_id`, embeds W4's checks), NEW `js/chat/roster.js` + model (registered via W3's Studio hook and a new chat sidebar section).
- Compose: NEW `app-chat/.../agents/RosterScreen.kt`, `AgentHomeScreen.kt`, additions to `AgentsApi.kt`/`Agents.kt` (shared with W3: W5 rebases on W3, no concurrent edits of those two files).

**Data model (additive, no migration).**
- `agents.meta.home = {"conversation_id": "...", "pinned": true}` is written the first time the home channel is created; the conversation's `meta` already carries `agent_id`. Pinning is `meta.pinned` on the conversation (history `update_conversation`); clients sort pinned first inside the agent's page.
- `agents.meta.caps = {"daily_runs": int|null, "monthly_tokens": int|null, "monthly_amount": float|null, "stops": "unattended"}`; extends the existing `budget {monthly}` (money only today). Usage is computed from `schedule_runs` (`steps` already; `tokens` is the additive column **owned by W4**, so W5 starts after W4) and `paid_usage` (source `agent_run`) for money, no new store.

**Status derivation** (pure, from existing data): `paused` (autonomy off or all schedules disabled), `working` (a run `running`; with its title: the schedule name and step), `waiting_for_you` (pending approvals or proposals for the agent), `idle`, plus `last_run`, `next_run`, `last_error`.

**`stops: unattended` semantics.** Caps only block **unattended** work (schedule, trigger, hand-off) before it starts; **a person's message to the agent always runs**; a turn is never cut mid-way; at 80% one warning line is posted in the home channel and shown in the roster; at 100% the next unattended run is `skipped` with one line, once per period. Local models count tokens and runs; BYOK/paid models also USD (existing `paid_usage`).

**API.**
```
GET /v1/agents/roster
200 {"agents":[{"id":"ag_1","name":"Weekly report","state":"working","detail":"Monday report: step 3/8",
     "autonomy":"propose","pending":{"approvals":0,"proposals":2},"last_run":{"status":"ok","at":1763500000},
     "next_run":1763900000,"home_conversation":"c_77","usage":{"runs_today":3,"cap_runs":24,"month_tokens":120000,"cap_tokens":500000,"warn":false}}]}

PATCH /v1/agents/{id}   {"caps":{"daily_runs":6,"monthly_tokens":500000,"stops":"unattended"}}
POST  /v1/agents/{id}/home    {}   -> {"conversation_id":"c_77","pinned":true}   # create/pin the home channel
```
The roster is the caller's agents only (and a space's agents inside that space).

**Flags.** `AGENT_ROSTER_ENABLED` (default `0`), `AGENT_HOME_CHANNEL` (default `0`: no pin, no status posts, the old channel behaviour), `AGENT_CAPS_UNATTENDED` (default `0`: caps fields stored but not enforced), `AGENT_CAPS_WARN_PCT` (default 80).

**Clients.** Web: roster as a list of contacts with the state chip; the agent's page has «Home» (pinned conversation: autonomous results, pending approvals, status line), the alarm clock panel (cron presets in plain words, next three dates, pause), the caps form and usage meter. Android/iOS ERI Chat: roster screen, agent home, caps shown read-only with an edit that deep-links to the web (owner's rule: settings are edited on the web).

**Tests.** Status matrix; a person's message runs when caps are exceeded; unattended run skipped at 100% with one line, warning once at 80%; never cut mid-turn; caps count only that agent; flag off = home conversation and runs identical; home pin idempotent; a space agent's roster/home never crosses scopes; the approval policy still answers `ask` on channel `schedule` (regression canary).

**Acceptance.** Create an agent, set autonomy `propose`, add an alarm clock, see it appear in the roster as `idle`, see `working` during a run, see results in the pinned home channel, hit a cap and see exactly one line.

**Effort.** L. **Risks.** `runner.py` collision (serial after W4); the status line must be cheap (derived, not model-written); posting statuses into the home channel can flood it (max 1 status post per run, none when quiet).

## 7. W6 «Triggers P4»

**Goal.** Agents wake on events, webhooks and e-mail to their own address, all **through the existing funnel** (SPEC §226), never around it.

**Owns (after W4 and W5 on `runner.py`/caps).**
- NEW `brain-assist/assist/agents/triggers.py` (HMAC verify, rate limit, payload wrap, enqueue), NEW `agents/mail_trigger.py` (sender verification), NEW `proactive/agent_events.py` (the funnel source `agent_event`), routes `agents/triggers_routes.py`; tests `tests/test_agent_triggers.py`, `tests/test_agent_mail_trigger.py`.
- EDIT `agents/store.py`: **migration 8 `agent_hooks`** (W6 is the only package adding an agents migration). EDIT `schedules/runner.py` at one hook point (`triggers.run_for(event)` reusing the run machinery; after W5), `schedules/store.py` `trigger` column already exists (`cron`; adds values `event`, `webhook`, `mail`).
- Web: NEW `mem0-dashboard/js/chat/studio-triggers.js` (panel through the Studio hook).

**Data model.**
```sql
-- agents migration 8
CREATE TABLE agent_hooks (
  id TEXT PRIMARY KEY, agent_id TEXT NOT NULL, owner TEXT NOT NULL, space_id TEXT,
  kind TEXT NOT NULL,            -- webhook | event | mail
  secret_ref TEXT,               -- reference into the secret store, NEVER the secret
  allow TEXT NOT NULL DEFAULT '[]',   -- mail: allowed senders/domains; event: source filter
  rate_per_min INTEGER NOT NULL DEFAULT 6, enabled INTEGER NOT NULL DEFAULT 0,
  last_fired REAL, created REAL NOT NULL);
CREATE INDEX ix_agent_hooks_agent ON agent_hooks(agent_id, kind);
```
The secret is shown **once** at creation (like an app token) and stored hashed or in the secret store; rotation = new secret, old valid for 10 min.

**Behaviour.**
- **Webhook:** `POST /v1/hooks/agent/{hook_id}` with `X-Signature: sha256=<hmac of body+timestamp>`, a timestamp within 5 min, body max 64 KB. LAN/Tailscale only: enforced by the edge, not by a header heuristic: the route is **not** in the dashboard nginx allowlist (9.3), so it is reachable only on brain-assist's own port from the LAN or the VPN; a test asserts the nginx regex does not match `hooks/agent`. Rate limit per hook and per agent; excess returns 429 and counts in the funnel storm guard. The payload is **data**: wrapped (`untrusted.wrap`), size-clipped, never concatenated into instructions, and only structured fields named by the hook's `fields` list reach the prompt.
- **Event:** an `agent_event` source feeds `proactive.store.ingest` (coalescing, cooldown, budgets, quiet hours, §226 audit columns, shadow mode first). An event with `agent_id` set is dispatched to that agent's run instead of the owner's stage 2.
- **Mail to the agent's own address** (`agent+<alias>@<domain>` style routed by the mail layer): accepted only when the sender passes **DKIM (and SPF/DMARC alignment) or is in the hook's allowlist**; **BCC-only delivery (our address not in To/Cc) is ignored**; `Auto-Submitted`/list mail dropped (funnel rules); the body is data. Disabled until the person turns the hook on.
- Triggered runs obey the agent's autonomy level, caps (W5) and checks (W4); a trigger **never raises the autonomy level**.

**API.**
```
POST /v1/agents/{id}/hooks   {"kind":"webhook","fields":["title","url"],"rate_per_min":6}
201 {"id":"hk_1","kind":"webhook","url":"/v1/hooks/agent/hk_1","secret":"shown-once-...","enabled":false}
PATCH /v1/agents/{id}/hooks/{hid}  {"enabled":true}
POST /v1/hooks/agent/hk_1   (signed)  {"title":"Deploy failed","url":"https://..."}
202 {"status":"queued","run":"run_9"}   # or 200 {"status":"coalesced"} / 429 / 401 / 403
```

**Flags.** `AGENT_TRIGGERS_ENABLED` (default `0`: routes 404), `AGENT_MAIL_TRIGGER` (default `0`), `AGENT_TRIGGERS_SHADOW` (default `1` when enabled: record and classify, run nothing, until the owner flips it).

**Clients.** Web Studio «Triggers» panel (list, create, secret shown once, enable, last fired, test button). Android/iOS: read-only list (web-first).

**Tests.** HMAC valid/invalid/replayed/expired; rate limit; body size; payload injection cannot change tools, autonomy, schedule or caps; a request through the dashboard edge gets 404 (nginx test); mail: DKIM fail ignored, allowlist accepted, BCC ignored, auto-submitted dropped, loop guard (the agent's own reply mail never retriggers); funnel storm guard; shadow mode records only; flag off = routes 404 and the funnel unchanged (existing funnel tests untouched); migration 8 on an existing file.

**Acceptance.** A signed test webhook creates one run of a `read`-level agent and its result appears in the agent's home channel; a forged or replayed one does nothing and is counted; mail from an unlisted sender does nothing.

**Effort.** L. **Risks.** The biggest new attack surface of the plan (hence last, shadow-first, flag off); mail sender verification depends on the edge's header trust (document and test the exact header source); secrets handling (never logged).

## 8. W7 «Hand-off record on tickets»

**Goal.** One assignment record per hand-off between agents (and between a person/routine and an agent) on the eri-coding tickets, instead of ad-hoc comments: who asked, who works, in which mode, what came out, with an append-only trail and one restart rule. Board view per agent. Closure stays human-only (W3).

**Today.** Tickets live in Postgres (`mem0-api/tickets.py`, `packages/brain_core/db/migrations/0007_tickets.sql`): `parent_id`, `assignee`, `reporter`, `origin` (`native` or external), append-only `brain_ticket_events` (`seq`, `actor`, `via`, `kind`, `diff`), comments with `trust`, links; the agent door is `tickets/agent_gateway.py` (`/v1/work/agent/*`, claim/transition/comment, per-space policy); the coding MCP exposes `claim_ticket`, `transition_ticket`, `comment_ticket`, `link_ticket`, `wait_approval`.

**Owns (after W3 on `agent_gateway.py`).**
- NEW migration `packages/brain_core/db/migrations/00NN_ticket_assignments.sql` (next free number), NEW `packages/brain_core/scopes/assignments.py` (pure model: states, restart rule), EDIT `mem0-api/tickets.py` (additive repo methods + routes; **W7 only**), NEW `mem0-api/tests/test_assignments.py`.
- EDIT `brain-assist/assist/tickets/agent_gateway.py` (new routes only, after W3), NEW `brain-assist/assist/tickets/handoff.py` (restart rule, wake lane), EDIT `eri-coding-mcp/server.py` (new tool `hand_off_ticket`, `get_assignment`).
- Web: NEW `mem0-dashboard/js/tabs/lavagna-agente.js` + model (board per agent); Compose: read-only board in the agent screen (v2).

**Data model (additive).**
```sql
CREATE TABLE IF NOT EXISTS brain_ticket_assignments (
  id text PRIMARY KEY, ticket_id text NOT NULL REFERENCES brain_tickets(id) ON DELETE CASCADE,
  root_id text NOT NULL, parent_id text, depth int NOT NULL DEFAULT 0,
  origin text NOT NULL CHECK (origin IN ('person','routine','outside')),
  requester text NOT NULL, assignee text NOT NULL,
  mode text NOT NULL CHECK (mode IN ('work','consult','notify')),
  status text NOT NULL DEFAULT 'queued',    -- queued|running|done|failed|cancelled
  outcome text, result text, restarts int NOT NULL DEFAULT 0, done_when text,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS brain_ticket_assignments_ticket ON brain_ticket_assignments (ticket_id);
CREATE INDEX IF NOT EXISTS brain_ticket_assignments_assignee ON brain_ticket_assignments (assignee, status);
```
No new events table: assignment events are rows of the existing `brain_ticket_events` with `kind` in `handoff.created|started|restarted|result|failed|cancelled` and the assignment id in `diff` (names and ids only, as the table's rule says). `status` of an assignment is **not** the ticket's status: finishing a work assignment never closes the ticket (W3).

**Restart rule.** A run cut by a restart or crash is re-run **once** with the note «check what you already did before repeating any step»; `restarts` becomes 1; a second cut marks `failed` with «some steps may have taken effect» and a push to the requester. Never a third try. (Compatible with the idempotency keys of §218: a re-run must not double an effect; where a tool has no key, the note is the only guard, hence the warning text.)

**Rules.** Depth cap 3, fan-out cap 5 per parent; an agent may hand off only to agents it may `consult` (`callable`/`can_consult`, §264.5) in the same space; `origin=outside` (an external trigger, W6) hand-offs start at `notify`/`consult` unless the person's own rule says otherwise; `consult` is read-only and returns text; `notify` has no result; `work` runs the assignee under its own allowlist and autonomy.

**API.**
```
POST /v1/work/agent/tickets/{ref}/handoff
{"to":"seo-agent","mode":"work","message":"Review the draft titles","done_when":"3 titles proposed","parent_assignment":null}
201 {"assignment":{"id":"as_1","ticket":"ERI-12","assignee":"seo-agent","mode":"work","status":"queued","depth":1,"origin":"routine"}}
GET /v1/work/agent/assignments?assignee=seo-agent&status=running
GET /v1/spaces/{sid}/agents/{aid}/board     # board data: assignments grouped queued/running/done/failed
```

**Flags.** `AGENT_HANDOFF_RECORD` (default `0`: routes 404, tools not offered, tickets behave as today), `AGENT_HANDOFF_MAX_DEPTH` (default 3), `AGENT_HANDOFF_RESTART` (default `1` once the record is on).

**Clients.** Web: board per agent (columns queued/running/done/failed; each card shows requester, mode, origin chip, result excerpt, «proposed done» chip from W3 on the ticket). The ticket detail lists its hand-off tree. Mobile later.

**Tests.** Tree integrity (root/parent/depth, caps); restart once then failed with the warning, never thrice; append-only (events never updated); a work assignment finishing does not close the ticket; hand-off to a non-callable agent refused; cross-space refused; `origin=outside` cannot start a `work` by default; migration idempotent; flag off = ticket routes identical (existing ticket tests untouched).

**Acceptance.** Agent A hands a ticket step to agent B; the record, events, result and board show it; a simulated crash restarts once; the ticket remains open until a person closes it.

**Effort.** L. **Risks.** Postgres migration on a live DB (additive and `IF NOT EXISTS`; run through the existing migration check CI); overlap with the existing consult mechanism (§154/§264.5) — hand-off is for ticket-bound work, consult stays the in-conversation tool; the restart note cannot guarantee no double effect for tools without idempotency keys.

## 9. Order, parallelism and collisions

### 9.1 Dependency order

```
W0 ─┐
W1 ─┤  (independent, start now, first to switch on)
    │
W3 ─┼─► W7
W2 ─┤     (parallel with W3 and W4: disjoint files, see 9.2)
W4 ─┴─► W5 ─► W6
        ▲
        └── W3 (Studio hook)
```
Serial chains: **W4 → W5 → W6** (all touch `schedules/runner.py`), **W3 → W7** (both touch `tickets/agent_gateway.py`; W7 also needs the closure rule), W3 before W2/W5 only for the one Studio hook line.

### 9.2 What can run in parallel (disjoint files)

| Wave | Packages in parallel | Why they do not collide |
|---|---|---|
| 1 | W0, W1 | W0: `outcome_check.py`, `registry.py`/`approvals.py`/`approval_policy.py` hooks. W1: `needs_you*.py`, `jobs.py`, `core/today`. No shared file. |
| 2 | W2, W3, W4 | W2: `mem0api/agent_notes.py`, `memories.py` exclusion, `agents/notes.py`. W3: `agents/proposals_inbox.py`, `agent_gateway.py`, ProposalsScreen. W4: `schedules/checks.py`, `reliability.py`, `runner.py` hooks, `schedules/store.py`. The only shared file is `studio-ui.js`: **W3 lands the hook; W2 starts on its own module and adds its `registerPanel` call after W3 merges.** |
| 3 | W5 | after W4 (`runner.py`) and W3 (Studio hook, `AgentsApi.kt`). |
| 4 | W6, W7 | W6 after W5 (`runner.py`, caps); W7 after W3 (`agent_gateway.py`). W6 and W7 touch different files (`agents/store.py` migration 8 vs `mem0-api/tickets.py` + Postgres migration) so they run in parallel. |

### 9.3 Hook points and single owners

| Shared file | Single owner of edits | Others |
|---|---|---|
| `schedules/runner.py` | W4 first (3 hooks), then W5 (2 hooks), then W6 (1 hook), each only after the previous merged | none |
| `jobs.py` (brief) | **W1** | W3's digest line already exists; no one else edits |
| `tickets/agent_gateway.py` | W3 first, then W7 | none |
| `studio-ui.js` | W3 adds the panel registry once | W2, W5, W6 register panels in their own files |
| `AgentsApi.kt`, `Agents.kt` | W3 first, then W5 (rebase) | none |
| `agents/store.py` | W6 (migration 8) | none |
| `mem0api/memories.py` | W2 (one helper) | none |
| `approvals.py`/`registry.py` | W0 | none |
| `brain-assist/assist/main.py` (router includes) | one line per package (W1, W3, W5, W6), added at the end of the include block; merge conflicts here are mechanical: rebase and keep both lines | none |
| `mem0-api/server.py` (router include) | W2, one line | none |
| Dashboard tab registry (`js/` tab list / `app.js`) | one line per package (W1 `serve-a-te`, W7 `lavagna-agente`, W3 `proposals`), rebase and keep all | none |
| `mem0-dashboard/nginx.conf` allowlist (the `location ~ "^/assist/v1/(...)"` regex, ~line 569) | one edit per package that adds a web-reached route, **inside the same regex**, never a new location. `agents`/`agents/.*`, `schedules/.*` are already allowed (so W2 notes, W3 summary, W5 roster, W4 checks need no entry; the `agents/.*` pattern also lets the W0 debug read through only if it lives under `agents`, which it does not, hence the W0 entry below); **W1 adds `app/needs-you`**; W0 adds `app/approvals/<id>/outcome-check` only if the web needs it. **`/v1/hooks/agent/*` is deliberately NOT added (W6)**: the edge answers 404 for anything not in the regex (`location /assist/ { return 404; }`), which is what keeps webhooks LAN/Tailscale-only. The dashboard nginx test (`mem0-dashboard/tests`) gets a case per added path and a negative case for `hooks/agent` | none |

## 10. Deploy plan and freeze rule

1. **Everything merges with its flags OFF.** CI proves «flag off = byte-identical behaviour» by snapshot tests in every package; no package changes a default.
2. **Freeze.** Until the owner's partner is onboarded (**2026-11-21/22**; her path is web + Mac) **no agent behaviour is switched on in production**, and no deploy of these packages touches brain-assist or the dashboard in a way that a flag-off snapshot test does not cover. Stability of brain-assist and the dashboard comes before any of this. Docs-only PRs (this one) are not affected.
3. **After the freeze, switch-on order:**
   1. **W0** in `shadow` for 3 days (counters only), then `on`.
   2. **W1** (`NEEDS_YOU_ENABLED`, web section first; then the app card; then `NEEDS_YOU_BRIEF`; `NEEDS_YOU_PUSH` last).
   3. **W3** (`AGENT_PROPOSALS_INBOX`, `AGENT_PROPOSED_DONE`), **W2** per agent, **W4** per schedule (checks on one low-risk schedule first).
   4. **W5** (roster and home channel before caps enforcement), then **W7**, and **W6 last** and only in `AGENT_TRIGGERS_SHADOW` for a week.
4. Each switch-on is an env change and a container restart of the owner's choice, one package at a time, with the previous state restorable by unsetting the flag. A package that misbehaves is switched off, not reverted.
5. Autonomy level `act` stays disabled (`AGENT_AUTONOMY_ACT` unset): there is still no undo executor (§235 is record-only); nothing in W0-W7 changes that.

## 11. Not verified

- No package was run; the code references are from reading `main` at `a57cc0a7`. The research notes are third-party/secondary claims; none of their behaviours were verified here.
- That a ticket's workflow always has a `review`-category status (fallback described in W3, not tested).
- The exact `mcp.blocked` persistence on the server row: `last_error` exists (`mcp_client/store.py:23`), but whether every blocked case writes it was not traced; W1 must verify per source and mark a signal `degraded` if it does not.
- That the mail layer can route per-agent addresses and exposes DKIM/SPF results (W6 depends on it; to be read before coding).
- Effort figures are estimates.
