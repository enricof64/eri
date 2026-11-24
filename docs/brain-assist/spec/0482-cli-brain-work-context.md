## 482. The `eri` CLI is linked to the Second Brain for work; personal data is off by default (2026-11-24, branch `feat/cli-brain`)

Design: `docs/design/2026-11-16-eri-cli-sync-remote-and-integration.md` §5 items 6 and 8 (§5.1/§5.2). Owner directive: **QuERI stays oriented to
work** (code, projects, tickets, work documents) and is **connected to the Brain when it has the network and a login**, not otherwise. This section
supersedes the first cut of the window (a read-only window with ask/memories/sessions, never merged) with the work/personal split below.

### 482.1 The window: `assist/code/cli_brain.py`

Off unless `CODE_CLI_BRAIN=1`; the owner's own ERI Code clients (`service.require_code`); **personal space only** (a work-space principal is
`409 cli_brain.personal_only`). Not the brain MCP: an MCP token reaches every tool, writes included; a CLI device token reaches ONLY these routes.
The person is `principal.user_id` from the token, never a body or query field (`extra="forbid"`: a `user_id`/`scope` in a body is a 422; an extra
query field is ignored); `family` is read only when the token has that scope; a returned row naming somebody else is dropped.

| Tier | Route | What |
|---|---|---|
| **work** (always) | `GET /v1/code/cli/brain` | the allowlist as data (tools, limits); the personal tools appear only when the CLI asks for them |
| work | `GET …/recall?project=&ticket=` | the start-of-session context: the last coding sessions of THIS project and the few memories filed under `coding`/`work` that mention the project or ticket; ≤ 6 rows, ≤ 1500 characters; with neither project nor ticket nothing is asked. Never the person's profile |
| work | `GET …/sessions?project=&limit=` | the person's recent coding sessions |
| **personal** | `POST …/ask`, `POST …/memories/search` | one question across memories, journal, sessions, documents, notes, tasks; memories (and the family's) |
| personal | `GET …/tasks?query=&when=`, `GET …/notes?query=&limit=`, `GET …/agenda?start=&end=` | open tasks (the app's own task service), notes (the app's notes route, filtered here), calendar events (end exclusive, ≤ 31 days) |
| personal | `POST …/remember` `{fact, category?}` | the ONLY write, and only when `CODE_CLI_BRAIN_WRITE=1`: one fact for the token's own person (never `family`), `source_ui=eri-cli`, provenance `said_by=assistant` (so it lands in «Da rivedere»), refused when it still matches the secret patterns of §253, 10 per 10 minutes |

**The personal tier answers only with the header `X-ERI-Personal: 1`** (`403 cli_brain.personal_off` otherwise, before anything is asked of mem0).
The header is the CLI saying «this profile switched personal data on» (482.2); the server cannot know about `-p` or CI, so the CLI never sends it
there. Health, money, diary and private messages therefore never reach a terminal unless the person asked, per profile.

Every route is bounded (query ≤ 500 characters, ≤ 10 results, ≤ 600 characters a result, ≤ 8000 in all, 30 requests a minute per token), returns
whitelisted fields, and the text the model reads is one delimited, neutralised data block (`untrusted.wrap_untrusted`, flagged `untrusted`).
A query or an answer is never logged; an upstream failure is a clean 502/504.

`POST /v1/code/cli/ingest/{sid}` takes an optional `session.ticket` (`[A-Za-z0-9._#-]{1,64}`, a new nullable column), returned as `ticket` by the
mirrored-session list: `eri --ticket ID` labels the session.

### 482.2 In the terminal (`eri-pi/core/src/brain.ts`, installed by the CLI only)

- **Optional, degrading quietly.** One probe and one recall in parallel, 1.5 s each, no retry. No server, no login, an older server, the feature
  off, a network failure: no Brain tools, the prompt untouched, no error, the footer says `brain ○ offline`; the session starts as it did before.
- **Plain Pi extension tools** registered from what the server offers (no MCP config, no fork): `eri-coding_recall_coding_sessions` (work);
  with personal data on also `eri-brain_ask_brain`, `eri-brain_search_memories`, `eri-brain_list_tasks`, `eri-brain_search_notes`,
  `eri-brain_get_agenda`, `eri-brain_remember`. The names are the ones the approval policy classifies: a read is allowed and counts as a private
  read for the exfiltration guard; `remember` has no read verb, so **every call asks** in Ask/Auto/Plan (and runs in Bypass, the mode the person chose).
- **Recall at the start** is appended to the system prompt as one delimited block «Earlier work on this project», and a session that received it
  counts as having read private data (`startsPrivate` in `approvals.ts`): an egress tool asks.
- **`eri brain personal on|off|status [--yes]`** keeps `brainPersonal` in `eri.json` (default off; `on` needs `--yes`). It is **ignored in a
  headless run (`-p`, piped, `--mode json|rpc`), with `ERI_TOKEN` from the environment (CI), and with `ERI_BRAIN_PERSONAL=0`**.
- **`eri --ticket ID`** labels the mirrored session (482.1) and adds «working on ticket ID» to the prompt and the recall query.

### 482.3 Not done

Tickets and work context (`work_context`, `get_ticket`, `claim_ticket`): the server has them only behind `/v1/work/agent/*`, with a token bound to a
work space, its policy and its approvals; this window is personal-space only, so the CLI offers none yet (the next step is a work-space CLI token,
not a copy of that door). Work-space tasks, notes and agenda likewise: the work/personal split of tasks, notes and calendar is today the person's
own switch, not a space. Semantic search of coding sessions. **Owner action:** set `CODE_CLI_BRAIN=1` (and `CODE_CLI_BRAIN_WRITE=1` to allow
`remember`); a reverse proxy that allowlists paths needs `/v1/code/cli/brain`.

### 482.4 Tests

`brain-assist/tests/test_code_cli_brain.py` (a fake mem0-api that records who was asked; personal off by default for every personal route; the
manifest hides them; recall is project-centred and drops health/personal/foreign rows; a token of one person never reads another's notes, tasks,
calendar, memories; remember is off unless enabled, own person only, no secrets, bounded, rate-limited), `tests/test_cli_sync.py` (the ticket
label), `eri-pi/core/test/brain.test.ts` (the tool set, the policy decisions, the header only with personal on, offline = no tools and no error
and one attempt each, the recall block and the private marker), `eri-pi/cli/test/brain-cmd.test.ts`. Not verified: a real mem0-api answer
shape beyond the rows the tests fake; the task and notes stores of a real install; a real terminal session (a fake Pi API and print mode only; that Pi chains
two `before_agent_start` handlers was read in Pi 1.3's `runner.js`).
