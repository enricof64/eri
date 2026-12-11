## 880. Capability classes of a scheduled job: `read` | `inbox` | `propose`, and `ticket_open` (2026-12-11, branch `feat/auto-p3`)

Phase 3 of `docs/design/2026-12-11-unified-schedules-v2.md` (decision D1). A job never changes a person's data, money, mail or systems without a tap; what it MAY
do unattended is a short, explicit list of low-risk, reversible, internal actions that show up in the person's own inbox. Off unless `SCHEDULES_INBOX=1`: off, a
stored class is ignored, the field is refused (422 `schedule.capability_disabled`) and absent from the API, and every run is today's run.

### 880.1 The classes, and the lower-of rule

A schedule carries `capability`: `read`, `inbox` or `propose` (`act` is NOT a class: nothing irreversible runs unattended; any other value is a 422). The class is read
from the STORED job (and the stored agent) at every run, never from text. A job with no class is today's job: its agent's level decides, exactly as before.

| class | the run may |
|---|---|
| `read` | read-only tools (today's behaviour) |
| `inbox` | `read` plus the inbox allowlist (880.2); any other write is refused (or a proposal / phone approval, see below) |
| `propose` | `read` plus any write, none executed: each is a proposal row (agent) or a phone approval (plain ERI), as today |

The effective class of a run is the LOWER of the job's class and its agent's level (`schedules/capability.py`, `effective`, one table-driven test covers every cell):
a job never exceeds its agent, an agent at `read` caps a job at `read`. Plain ERI and an agent at `off` have no level of their own, so the job's class decides.
An agent at `inbox` with a job that has no class is `read` (the inbox tools run only when a job explicitly asks). A job on a crew takes no class (422), and the
`inbox` class is for personal tasks (422 in a work space).

SPEC §264 gains the level `inbox` between `read` and `propose` (`agents/autonomy.py`): `PATCH /v1/agents/{id}` accepts it only while the switch is on (422
`agents.autonomy_inbox_disabled` otherwise), a stored `inbox` with the switch off is held to `read`, and `GET /v1/agents/tools` lists it only while on. For an
agent run at `inbox`, an MCP write is a proposal, as for `propose`. The levels list is `off, read, inbox, propose, act`.

### 880.2 The inbox allowlist (by tool name, one test per entry)

`capability.INBOX_TOOLS`, enforced in the unattended loop (`unattended.run`) BEFORE the tool executes; a pinned test asserts the set is exactly these three. Each has a
per-run cap (counted at admission, so the parallel calls of one step cannot overshoot; the model is told when it is reached; `0` turns the tool off).

| tool | effect | per-run cap | pinned by the loop |
|---|---|---|---|
| `task_add` | a task or reminder in the person's own DEFAULT list | `SCHEDULES_INBOX_TASKS` (5) | `list`, `shared_with`, `assign_to`, `parent` refused; a `job-<id>` label added; a secret-looking text refused |
| `journal_note` | an entry in the person's own journal | `SCHEDULES_INBOX_NOTES` (3) | a `user_id` other than the person refused; text prefixed `[<job name>]`; a secret refused |
| `ticket_open` (new, 880.3) | a ticket assigned to an agent that investigates | `SCHEDULES_INBOX_TICKETS` (2) | see 880.3 |

`journal_note` is the note tool: it is the only model-facing tool that writes a note (the ERI Notes app has none in the registry), and it writes at once. `wiki_create`
was rejected on purpose: a shared or Work wiki answers with a draft and a `confirm_id`, a two-step the unattended model could confirm itself. The same reason keeps
every two-step tool off the list.

Anything else a run calls is refused with a text of its own and never reaches the dispatcher, even if a caller offered it by mistake: the loop admits a built-in only
when it is an inbox tool within its cap or a read-only one (`undo_log.REVERSIBILITY` class `none`); an external (MCP) tool keeps its own gate (a proposal for an
agent, a phone approval otherwise). Without the guard (every other unattended caller) an inbox tool never runs. Never allowed unattended, so always a proposal or a
phone approval: sending or replying to mail, paying, editing Wealthfolio or any record, restarting or changing a service, deleting, sharing a file, controlling the
home, posting outside ERI.

### 880.3 `ticket_open`

Built on the routines' ticket creation (SPEC §106.2), registered from `main.py` like `ticket_report`, never offered in a chat: only to a schedule's own principal
(`schedule:<id>`), in the personal space, while the switch is on, and admitted by the loop only for an `inbox` run.

`ticket_open(title, description, agent?, project?, priority?)`: creates the ticket AS the person (`via=eri:job`, their own membership and rights decide) in the project
named (default `SCHEDULES_INBOX_TICKET_PROJECT`, else `AGENT_TICKET_PROJECT`) among the projects they reach, assigned to ERI (`agent:eri`, the only agent assignee
mem0-api accepts, SPEC §85) and labelled `job-inbox`, `agent:<name>`, `job:<id>`. `agent` is one of the person's own agents (id, name or alias); empty is the Code
agent. The investigation then starts in the background (one at a time): the agent runs read-only, as class `read`, so it can never open tickets itself, and posts a
PROPOSED STRATEGY as an ERI comment (`as_eri`); the person is notified (category `job`, deep link `brain://work/tickets/<id>`) and resumes the ticket in a Code
chat with the ticket's own ERI Code actions (SPEC §85). A failed or timed-out investigation says so in a comment and a push. Nothing merges, deploys or changes.

Guard rails: `SCHEDULES_INBOX_TICKETS_PER_DAY` (4) per job and person; the same title (accents, case and punctuation ignored, `SCHEDULES_INBOX_TICKETS_DEDUPE_DAYS`, 14)
while its ticket is still open gets a COMMENT instead of a new ticket; a secret-looking text is refused, e-mail addresses and phone numbers are masked; a run that
already read the person's private data (mail, calendar, contacts) may open a ticket only in a project of the person's personal space. Ledger
`inbox_tickets.sqlite` (`INBOX_TICKETS_STORE`): person, job, title hash, ticket key, space, time; no text. Undo log: `ticket_open` is `reversible` (`ticket_trash`).

### 880.4 History and undo

Every inbox call is recorded in the run (`schedule_runs.actions`, JSON: tool, a masked summary of at most 100 characters, ok, a short result; refused attempts too, with
`refused: true`) and returned as `actions` by `GET /v1/schedules/{id}/runs`, and, with `UNDO_LOG=1`, written to the undo log (SPEC §235) by the dispatcher like any
effectful call. `GET /v1/schedules` rows carry `capability` and `capability_label` (plain words: «reports only», «may create tasks, notes and tickets for you», «may
prepare changes you approve», translated with `ASSIST_LANG`) while the switch is on.

### 880.5 Env, files and tests

`SCHEDULES_INBOX`, `SCHEDULES_INBOX_TASKS`, `SCHEDULES_INBOX_NOTES`, `SCHEDULES_INBOX_TICKETS`, `SCHEDULES_INBOX_TICKETS_PER_DAY`, `SCHEDULES_INBOX_TICKETS_DEDUPE_DAYS`,
`SCHEDULES_INBOX_TICKET_PROJECT`, `INBOX_TICKETS_STORE` (docs/operate/configuration.md). Files: `schedules/capability.py`, `tickets/inbox.py`, `unattended.py`,
`schedules/{runner,routes,store}.py`, `agents/autonomy.py`. Not done on purpose: no app UI for the class yet (the field and its label are in the API; the Automazioni
screen is phase 8), no `act`, no per-class budget, an investigation interrupted by a restart is not resumed (the ticket stays open).

`tests/test_schedule_inbox.py`: the lower-of table, one run-through per allowlist entry (allowed under `inbox`, never offered nor run under `read`, `propose` or no
class, recorded in the run), the caps, the pinned arguments, ten effectful tools never run unattended (and refused by name even when offered), MCP writes keep
their gate, flag off equals today, another person cannot see or edit a class, the undo log row, and `ticket_open` end to end (assignee, dedupe, cap, secrets,
private data, the read-only investigation and its notification).
