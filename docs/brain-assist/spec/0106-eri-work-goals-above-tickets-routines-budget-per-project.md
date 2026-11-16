## 106. ERI Work: goals above tickets, routines, budget per project (2026-10-27, branch `feat/work-goals-routines-budget`)

Three ideas taken from Paperclip (internal ticket #23: patterns only, nothing integrated): the «why» of the work,
recurring work as tracked tickets, and what the work of a project costs.

### 106.1 Goals

Each project has at most 5 goals that are not `dropped` (`title` ≤ 120, optional `description` ≤ 4000 bytes and
`target_date`, `status` `active|done|dropped`, `position`). A ticket links to at most one goal of its own project
(`goal_id`). Progress = done / total of the live tickets linked to the goal; `cancelled` tickets are left out of the
total.

- Storage: migration `0013_ticket_goals` (table `brain_project_goals`, nullable `brain_tickets.goal_id` with
  `ON DELETE SET NULL`). Additive and idempotent; mem0-api applies it at start like 0011 (`ensure_goals_schema`), and
  until it is there every goal route answers 404 `goals.unavailable` and tickets look as before.
- API (mem0-api, also under `/v1/internal`, and the app's gateway `/v1/app/spaces/{sid}/…`):
  `GET|POST /spaces/{sid}/projects/{pid}/goals`, `PATCH|DELETE …/goals/{gid}`. Read: whoever reads the project's
  tickets; create and edit: `tickets.write`; delete: `tickets.delete` (the linked tickets stay, without a goal).
  `409 goals.limit` past 5. Tickets accept `goal_id` on create and edit (`422 tickets.bad_goal` for a goal of another
  project); the ticket view carries `goal_id`, the full ticket a `goal` brief.
- The «why» for agents: «Fai lavorare ERI» puts the goal's title and description in the session's first message
  (§85), and the agent gateway's ticket (MCP `get_ticket`, `claim_ticket`) carries `goal`.
- App: «Obiettivi» in «Panoramica» between the status and the repository cards (progress bars, new / edit / delete
  following the permissions above); the ticket sheet shows and sets «Obiettivo».

### 106.2 Routines

Recurring work of a project: a row of the existing scheduler (§20, `schedules.sqlite`) with `kind = routine` and a
ticket template (`title`, `body`, `labels`, optional `goal_id`, `assignee`, `agent_id`). No second scheduler: the same
claim-before-run slots, misfire grace, recovery and notifications. Each run creates a tracked ticket AS the member the
routine runs as (`via eri:routine`, idempotency key per run, so a retried run never makes two tickets). With an agent
(`eri` or a custom agent of §17) the agent is woken the way scheduled tasks run (unattended read-only loop, §20) with
the ticket and its goal as the task, and its answer is posted on the ticket as ERI's comment. A project whose budget is
in hard stop skips the run (`skipped`, notified).

- API (brain-assist, the request in the space): `GET|POST /v1/app/spaces/{sid}/projects/{pid}/routines`,
  `PATCH|DELETE …/routines/{rid}`, `POST …/{rid}/run`, `GET …/{rid}/runs`. Editing: owners/admins, or members with
  `tickets.write` on the project. `/v1/schedules` does not list routines.
- Activity (§105.2): each run is an item `routine_run` (actor ERI, for the member), next to the ticket it created.
- App: «Routine» card in «Panoramica»: list, pause/resume, «Esegui ora», «Nuova routine».

### 106.3 Budget per project

`work_budget.sqlite` (`WORK_BUDGET_STORE`, default next to the chat history) records the LLM use attributed to a
project: ERI Code work sessions with a project (per-model deltas of each run, paid or local), routine runs and project
schedules (tokens and LLM seconds), and code-map runs (source `maps`, §181.16). Paid models get their estimated cost from the registry price (§25.15); local models
count tokens (and seconds where the loop measures them). Chats are not attributed: the answer says so
(`attribution.complete: false`).

- Limits (optional, monthly): tokens and/or amount, an alert threshold (`alert_pct`, default 80) and a hard stop. Each
  level (alert, over) is pushed once per month through `notify` to whoever set the limits. With the hard stop, new ERI
  Code runs of the project's sessions answer `402 budget.project_paused` and routine runs are skipped, until the limit
  is raised, the month ends, or an owner/admin taps «Riprendi questo mese» (override for the month).
- API: `GET /v1/app/spaces/{sid}/projects/{pid}/budget` (readers of the project: totals, per model, per source,
  limits, `state ok|alert|over|paused`), `PUT …/budget` and `POST …/budget/override` (owners/admins).
- App: «Budget» card in «Panoramica» (this month, by model; limits for owners/admins). Without attributed use it says
  so instead of showing zeros as facts.

Left out: GPU time per model (llama-swap exposes no per-request GPU time; LLM wall time is the proxy), chat attribution,
per-agent and per-goal budgets, webhook/API triggers for routines.

