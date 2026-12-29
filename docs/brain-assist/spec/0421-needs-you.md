## 421. «Needs you» («Serve a te»): one card per person (2026-11-19, branch `feat/agents-w1-needs-you`)

Work package W1 of `docs/design/2026-11-19-agents-proactive-contracts.md`. Everything below is behind `NEEDS_YOU_ENABLED` (default off).

### 421.1 What it is

ONE card per person that lists what is waiting for that person, **computed on every read** from signals that already exist. It is a view, not a store: nothing is saved, nothing is posted into a conversation (the history store cannot edit message text), a re-read is always the current state, an item leaves when its source is resolved. Dismiss and snooze are out of scope (they would need a store). Never posted when empty: `count = 0` is `card: null` and the clients draw nothing.

### 421.2 Signals and who sees them

| kind | read path | who |
|---|---|---|
| `approval` | `approvals` pending rows (`_mine_sql`, `viewer_can_approve`) | the approver; a server action («ops») only the owner |
| `ask` | the person's conversations of the last 7 days whose branch **ends** on an assistant message with `meta.ask`, older than the grace (§431.2) | the person (personal space only) |
| `agent_proposal` | `agent_proposals` pending (§264) | the agent's owner |
| `failed_run` | `schedules` with `last_status` failed/interrupted in the last 24 h, enabled | the schedule's owner (a space: its `run_as` member) |
| `connector` | `mcp_servers.last_error` (`mcp.blocked`, 401/403, `mcp.secret`, `mcp_oauth.*`) and an OAuth row `needs_reauth` | only who may manage connectors (`MCP_OWNERS`/`MAIL_OWNERS`, a space: its manager) |
| `draft` | proactive events whose `action.state = pending` (reply draft, reminder; `fix` and `event` are left out) | the event's person |
| `digest` | today's proactive events in `digest` not yet sent: ONE line with the count | the person |
| `crew_gate` | a crew run paused on its human gate (`crews.gate.open_all`, in memory: it leaves when answered, timed out or on a restart), the run's own owner in the same space; `action.target` `crew_run` (id = run). Never pushed from here: the crew runner already notifies | the run's owner |
| `code_waiting` | ERI Code sessions with status `waiting_approval` that the person sees (`session_store.list_visible`); `conversation` when the session has a chat, else `code_session`. Never pushed from here: the Code approvals already notify | the session's owner (a space: its members, by project) |
| `bank_consent` | ERI Finance `native/connections` with consent `expiring` or `expired` (personal space, finance on, not a service token); `action.target` `finance`. Bank name only, no account data. Pushed | the person |
| `connector` (more) | also the person's OWN connections from `/v1/integrations` in `needs_action` for a reason only she can fix: `needs_reauth`, `broken`, `token_failed`, `sync_errors`, `ingest_error` (personal space). Tool servers and server-level problems are not listed here | the person |
| `proposed_done` | reserved for W3 (agent tickets proposed done); registers in `needs_you.COLLECTORS` | the ticket's reporter |

A source without a read path for the caller is simply absent. A source that fails or exceeds its **1.5 s** budget is reported in `degraded` (collector names) and never as «nothing waiting»; the other items stay. A work-space principal sees approvals, proposals and failed schedules of THAT space (and its connectors if it manages the space); never the personal ones. A service token (`all`) is refused (`needs_you.person_only`).

Titles are built from labels the person already saw, on one line, clipped to 120 characters, with credential-looking strings (Bearer, `sk-…`, long hex/base64, `password=…`, IBAN) replaced by «…». They are localised on the server (`en`/`it`/`fr`, `?lang=` or `ASSIST_LANG`); every label the clients draw around them comes from their own catalogs.

### 421.3 API

`GET /v1/app/needs-you[?lang=en|it|fr]`, same auth as `/v1/app/approvals`, the caller's own data only.

```
200 {"generated_at":1763560000,"count":3,"degraded":[],
     "items":[{"id":"ap:ap_9","kind":"approval","title":"…","since":1763559000,
               "action":{"type":"open","target":"approvals","id":"ap_9"},"severity":"normal"}]}
200 {"generated_at":…,"count":0,"degraded":[],"items":[],"card":null}
404 needs_you.disabled
```

`kind` ∈ `approval, ask, agent_proposal, failed_run, connector, draft, digest, proposed_done, crew_gate, code_waiting, bank_consent`; `severity` ∈ `info, normal, warning`; `id` is `<prefix>:<source id>` and stable, so a client merges by id and the card updates in place. Order: what blocks first (approval, ask, failed run, connector, proposal, draft, digest), then oldest first. At most `NEEDS_YOU_MAX_ITEMS` (default and ceiling 12) items; `count` is the true number. `action.target` is where the client opens (`approvals`, `conversation`, `agent_proposals`, `schedule`, `connector`, `proactive`, `crew_run`, `code_session`, `finance`). The new sources report in `degraded` as `crew_gates`, `code_sessions`, `bank`, `integrations`. Async sources (bank, integrations) run on the event loop within the same 1.5 s budget.

### 421.4 Brief and push

`NEEDS_YOU_BRIEF=1`: the morning brief gets `facts["serve_a_te"]` (at most 6 titles) only when non-empty, one line is appended to the brief prompt to quote them as «waiting for you» and not invent others, and the full brief and the LLM-down fallback carry a «Serve a te» block. `proposte_di_agenti_in_attesa` stays; `serve_a_te` is the superset and the model is told not to repeat. With the flag off the facts, the prompt and the posted brief are byte for byte what they were.

`NEEDS_YOU_PUSH=1` (last to switch on): one `alert` notification when the count of `approval`/`failed_run`/`connector`/`bank_consent` items goes from 0 to more than 0 **while the server is up**, and only for an item that has not already pushed in the last 24 h (process memory). The first read after a restart only records the state (no repeat), the card itself is silent, a work space never pushes. The state is process memory, not a store.

### 421.5 Clients

Web: a «Serve a te» section (`serve-a-te` tab), added to the menu only when the server answers (a 404 `needs_you.disabled` or a 403 leaves the menu exactly as it was), with a count badge, one row per item and its one action; it also says when a source could not be read.

Apps (`NeedsYouApi` in `core:network`, models and the pure `NeedsYouRules` in `core:model`): a card at the top of **ERI Brain's Today** (iOS: `core:today`; Android: `androidApp` Today) and **above ERI Chat's list** (iOS: `core:chatui`, which draws the same `core:today` card). It shows at most 3 rows and «+N more» (the true count), is hidden when `count = 0`, when the server answers 404/403 (off or older) and when the read fails after being shown it keeps the last card. A row that is a conversation opens it; the others open ERI. Strings are the apps' own (en, it).

### 421.6 Limits

- (Superseded by §431.2) The ask card used to read only the last 24 h of the 15 newest conversations; it is now one indexed read, shown after a grace of `NEEDS_YOU_ASK_GRACE_S`.
- A per-person connector connection (`userconn`) never writes `last_error`, so it is not covered; failed host cron jobs have no per-person read path and are not listed.
- `NEEDS_YOU_PUSH` is evaluated when the card is read (no scheduler), and an approval already pushes when it is created: with both on, an approval can notify twice. Turn push on last and only if that is acceptable.
- The apps do not send `lang`, so titles come in the server's language (`ASSIST_LANG`), not the phone's.
- ERI Chat for Android has its own list (`app-chat` `ChatHome`) and does not show the card yet; the web, ERI Brain (Android, iOS) and ERI Chat (iOS) do.
