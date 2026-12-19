## 854. Agent crews: a lead and slots built on consult, hand-offs and tickets (2026-12-09, branch `feat/crews`)

A **crew** is a team of agents assembled from the UI, **reusing what exists**: stored agents (Agent Studio, §17), the consult sub-turn (§117, §154),
background jobs (§154.5), the hand-off record and its board (§427) and tickets (§58, §85). It is **not a new runtime**: a crew run is a background
job whose steps are consult sub-turns. First round: the **coding** use case (plan, write, review). The model is generic (a trading crew is
described below as a design example only).

**Naming.** Code, API, tables, the flag and the Hub collection say `crew`/`crews`. The UI label is **one i18n key** (`crews.name`, value «Crew» in
every language, Italian included; the key is added with the UI, none is shipped by this slice, «Crews» for the plural where a language needs one): renaming it is a one-line change. It is **not** the separate product «ERI Team
edition»; that is a different project (it may merge later) and shares no table, route or flag with this.

Prior art, for the **data model only** (no code copied, licences differ from AGPL): CrewAI (role, goal, tools per agent; sequential and hierarchical
process), AutoGen Studio (a team of agents with a termination rule, built from a UI), LangGraph (the flow as explicit steps and edges, a bounded
loop), MetaGPT (roles in a software pipeline), OpenHands and Claude Code subagents (a lead that delegates to workers with their own tools), Hermes
Agent v1.0.0 of 2026-12-08 (`delegation.auto_resume` for resuming an interrupted subagent; a branch list of helpers in separate worktrees with owner
and PR state: the idea behind the coding slot and the board below).

### 854.1 What exists and is reused (map of origin/main, 2026-12-09)

| Need | Reused as it is | Where |
|---|---|---|
| A member that thinks and uses tools | a stored agent run as a **consult sub-turn**: its instructions, allowlist, tool servers, the same principal and approvals | `agents/consult.py` `_sub_turn`, `resolve` |
| Long, unattended work with a live status | a **bgtasks job** (`origin`, `meta` saved after every step, one count against `MAX_QUEUED_PER_USER`) | `bgtasks.py` |
| Who may use which agent | `consult.resolve(p, ref)` with **no caller**: the agents the person may use in their space (§17/§53), checked at **run time**, so a revoked agent stops working | `consult.consultable` |
| Tickets and a board | assignee text on a ticket (`agent:eri`, `tk.is_agent`); the **hand-off record** (a tree of assignments, `agents/{agent}/board`) | `scopes/tickets.py`, mem0-api `tickets.py`, `tickets/handoff.py` (§427, flag `AGENT_HANDOFF_RECORD`) |
| Schedules (the hourly «sveglie») | a schedule carries an `agent_id` | `schedules/runner.py` (§20) |
| Projects | a project id `pr_…`; project agents are virtual (`project:<pid>:default`, §846) | `project_agents/` |
| Remote machine | `eri` CLI remote control | `code/cli_remote.py` (§580, §771) |

Findings that shape the design:

1. **Why not an LLM lead that calls `consult_agent`.** `consult_agent` is depth 1 (an agent turn may not consult), an agent caller gets
   `CONSULT_AGENT_MAX_PER_TURN=1`, `consultable()` returns nothing to a project-scoped member and `CONSULT_AGENTS=0` switches it off. A lead
   that fans out to four members would hit all of these. The **flow is declared data run by deterministic code**; the lead (an agent too) frames
   the work and **answers**, but it does not decide who runs next. The «LLM lead picks the next member» mode is a follow-up and would need its own
   per-turn cap.
2. **Remote control: amended (round 2).** §580.2 said «not a tool» and kept every model-facing module away from `cli_remote.py`. That
   holds: **no model of a crew reaches a machine**. What is added is one narrow door for the crew **runner** (deterministic code), `cli_remote.crew_drive`,
   under **two explicit consents** (854.4). §580.2's import test now allows exactly one other file, `crews/remote_slot.py`. It does **not depend on
   PR `d7a42ddf3`** (the capture resume pack in mem0-api); prod's mem0-api is untouched.
3. **Coding slots** reuse ERI Code as it is: `code_task.checkout` (the project's checkout and §55 permissions) and `routes.create` (code permission,
   models, approvals to the phone). The slot only picks the mode (below). The run ends with the watcher's «run done» event (`code_slot.on_run_done`).
   Behind **`CREWS_CODE_SLOTS`** (default off); the crew must be attached to a project. Not verified against a real runner (tests fake ERI Code's session).

### 854.2 Data model

Storage: its own SQLite file `CREWS_STORE` (default `/data/crews.sqlite`), opened lazily **only when `CREWS` is on** (off creates nothing), with the
history migration runner. One table `crews`, the slots and the flow as JSON columns (the `tools`/`meta` pattern of `agents`):

```
crew   { id "cr_<12 hex>", owner (person), name, description, project_id|null ("pr_…"), space_id|null,
         autonomy: "classic" | "plan" | "semi_auto" | "full_auto" (default for every member; default classic),
         auto_confirmed: { by, at, fp }|null  (the one-time confirmation, written only by POST …/confirm-auto),
         lead: slot, slots: [slot, ≤ CREWS_MAX_SLOTS], flow: flow, max_parallel 1..4 (default 2), archived, meta{}, created_at, updated_at }
slot   { id (slug [a-z][a-z0-9_-]{0,23}, unique in the crew; "lead" is the lead's),
         kind: "chat" | "coding" | "remote",      (an agent's `runs_on` says where it runs: chat | code; a `code` agent goes in a coding slot)
         agent: stored agent id or exact name (kind chat: required; coding: optional, its instructions are the slot's method),
         consent: optional override of the crew's `autonomy` (coding and remote slots only; see 854.11),
         human_gate: true   (the run pauses after this member's output until a person approves or rejects; see 854.11),
         machine: "m_…" (kind remote: the person's own `eri` machine),
         model: null | a chat model id (checked with agents.service.model_ok on save and again by the turn at run time),
         role: ≤ 600 chars, added to THIS crew's brief for the slot (the agent's own instructions are unchanged),
         opt_in: true required for kind remote (explicit, per slot) }
flow   { type: "pipeline" | "fanout" | "review_loop",
         steps: [slot id, …]   (the lead is never a step: it frames and answers),
         max_rounds: 1..3      (review_loop only, default 2) }
```

- **pipeline**: steps run in order; each gets the goal and the previous outputs (bounded by `consult.brief`).
- **fanout**: steps run in parallel, each with the goal; then the lead synthesises.
- **review_loop** (coding template): `steps` is a pipeline whose **last two are writer and reviewer**; after the reviewer, if its answer does not
  start with `APPROVED`, the writer is run again with the reviewer's notes and the reviewer again, up to `max_rounds`. The loop is bounded: the
  result says whether it ended approved.
- **Cap of `CREWS_MAX_SLOTS` slots (default 10, 1..20).** The hand-off tree's fan-out cap of 5 per parent (§427.1) is a separate limit of that record: the board of a crew lists the slots of a crew as children grouped by slot, and a crew over 5 slots is shown flat until §427's cap is raised for crews. The concurrency cap (`max_parallel`) is independent of the number of slots.
- **Concurrency cap** per crew: an `asyncio.Semaphore(min(max_parallel, CREWS_MAX_PARALLEL))`, `CREWS_MAX_PARALLEL` default 2 (the local driver serves
  about three parallel requests; `max_parallel` is also what lets a BYOK/cloud slot, chosen with its own `model`, run beside local ones). A crew run is **one** job
  against `MAX_QUEUED_PER_USER`.
- **Per-slot model** reaches the sub-turn as `start_turn(model=…)`; the turn re-checks it (`_explicit_model_ok`), a model the person may not use
  falls back to the agent's own.
- **Tools and skills** are the stored agent's (its allowlist, its tool servers, its skills). A slot **cannot add a tool**; narrowing a tool list per
  slot is a follow-up (`allowed_tools` only appends today, so it is not used).
- **`runs_on`** (agent format, SPEC §17.7): `chat` (default, left out of exports) or `code`. Stored in the agent's `meta`, returned by `GET /v1/agents`,
  accepted by create/patch/import/export/restore/copy, `422 agents.runs_on_invalid` otherwise. Hub schema `agent.schema.json` has the same key; the
  Hub validator checks a crew's slot kind against it. The UI label for it is an i18n key (with the UI).
- **Autonomy levels are ERI Code's own** (`classic`, `plan`, `semi_auto`, `full_auto`; `classic` = ask for each action). The crew has a default, a coding or remote slot may override it, more or less strict; a chat slot has no level (its approvals are the person's usual gate). Details, the one-time confirmation and the human gate: 854.11.
- **Templates** live in the public Hub (`crews/<id>/crew.json`, `enricof64/eri-hub`), reference Hub **agents by id** (`agent_hub`), and are
  installed like an agent: ERI creates the stored agents (approval card, §852) then the crew pointing at them. A local template `coding` (the same
  JSON) is served by `GET /v1/crews/templates` so the slice works with no Hub.

### 854.3 Run

`POST /v1/crews/{id}/runs {goal, conversation_id?}` queues a job of origin **`crew`** (`bgtasks.ORIGIN_CREW`, meta `{crew_id, slots: {slot: {state,
text, steps}}, round, approved}`), with its own budget `CREWS_RUN_BUDGET_S` (default 1800; the generic budget would cut three chained consults).
Before anything starts the runner **pre-flights**: the flag, every referenced agent resolves for the caller **now**, every slot kind is supported.
Then, for each step: `consult._sub_turn(p, agent, brief, …, model=slot.model)`, a retry on a transient failure as in §154.13, the output kept (≤ 4000
characters) in the job's meta after every step (**this is the live member view**). The lead then runs one last sub-turn with the roster (generated,
deterministic, one line per member), the goal and each member's output, and **its answer is the job's report**. `crew` is in `bgtasks.FOLLOW_THROUGH`:
with a `conversation_id` the report lands in that chat and ERI finishes the answer (§151), so the crew reads as **one chat, the lead answering**.
`GET /v1/crews/runs/{job}` returns the status and the per-slot progress (own jobs only).

### 854.4 Security and approvals

- **Every member runs with the caller's principal and the same approval gate**: a sub-turn is the same code path as a chat with the agent (its MCP/OpenAPI
  approvals, two-step drafts, §117.3, §154.4). Nothing in a crew grants a tool: the allowlist is the agent's, resolved **at run time** for the caller; an
  agent the caller cannot use makes the run refuse (404 `crews.agent_not_found`, never a partial run).
- Members cannot consult or ask the person (the consult sub-turn rules: `CONSULT_BLOCKED`, depth 1).
- A crew belongs to a person (and a space): list, read, run, edit only for the owner in the same space; another person gets 404.
- **Remote slots, two consents**, both given by the machine's owner before any crew run: (1) **per machine**, `POST /v1/code/cli/remote/machines/{mid}/crew
  {enabled}` from the browser with a real login only (`web_login`, as a sender; 403 for a phone, LAN, unproven proxy or machine token; off by default;
  gone when the machine is revoked); (2) **per slot**, `opt_in: true`, the machine id (its level is the slot's override or the crew's default, 854.11). The runner checks both again at every
  message (`crew_machine`), and pre-flights them before a run (`remote.crew_not_allowed` refuses early). The crew's principal must be the machine's owner,
  personal space, not unrestricted: a crew never exceeds the caller. It sends the same closed `mode` then `prompt` messages with the same limits, secret
  check and content-free audit (`crew.send`, `crew.mode`, `crew.interrupt`); in `classic` the machine asks the person for every action through §771's
  approval requests, which a crew **never answers**. It waits for the session to go idle and returns the assistant's last message; a timeout
  (`CREWS_REMOTE_TIMEOUT_S`, 900) interrupts the machine. Not verified against a real machine.
- Text from members' outputs is **data** for the next member and for the lead (fenced in the brief), never instructions to the runner: the flow is fixed.
- Flag `CREWS` (default **off**): every route answers 404 `crews.off`, no table is created, no job origin runs.

### 854.5 Tickets, the shared Kanban, schedules, projects

- **Assignee**: a ticket's `assignee` may be `agent:crew:<crew id>` (an `agent:` value: not a person, never notified, no «my work», §85). Like `agent:eri`
  it is set only on the internal door by brain-assist (`via` `eri…`) and **kept** by a plain edit; mem0-api `check_assignee` accepts it (this PR) and
  `tests/` there prove a person cannot set it.
- **One Kanban for the crew** = the §427 hand-off tree: the root assignment's `assignee` is `crew:<id>`, each slot's work is a **child** assignment to
  `crew:<id>:<slot>`; `GET …/agents/crew:<id>/board` groups them (To do / In progress / In review / Blocked / Done, «Done» only when a person closes the
  ticket, §423). **Not wired in this slice**: it lives behind `AGENT_HANDOFF_RECORD` and migration 0019 is not applied in prod; the runner's hook is
  `handoff.set_runner` (a crew registers as the runner for `crew:` assignees). Until then the ticket carries only the assignee.
- **Schedules (done)**: a schedule whose `agent_id` is `crew:<crew id>` runs the crew. `schedules.runner.resolve_agent` accepts it (422 `schedule.agent_unknown` for an unknown, archived, another person's crew, or with `CREWS` off; the check is repeated at every run), `execute_run` calls `crews.schedule.run` instead of the agent loop: the schedule's prompt is the crew's goal, the lead's answer is the run's text, posted in the schedule's conversation and notified as any run. The same `limit` (max runtime) applies; the run uses the schedule's own principal, so approvals go to the person as for any scheduled agent.
- **Projects**: `project_id` is stored; a project's page lists its crews; reading follows the project's own `projects.read` (follow-up, as §846 does at
  every use).

### 854.6 Proposed UI (web first, components shared by Chat and Code; not in this slice)

```
 Crews ─────────────────────────────────────────────  [ + New crew ▾ template: Coding ]
 ┌ Coding crew ·  project: ERI ──────────────────────────────────────────────────────┐
 │ Lead  ● ERI Lead  (model: local)                    flow: plan → write → review ▾ │
 │ Slots [Planner  chat · architect · local ] [Writer  coding · worktree] [Reviewer chat · cloud] [+ add agent] │
 │ Limits  parallel 2 · rounds 2                                                      │
 └────────────────────────────────────────────────────────────────────────────────────┘
 Chat with the crew (the lead answers)          │ Live members            Kanban (tickets)
 you: add rate limiting to the API              │ Planner   ✓ done 41s    To do  │ In progress │ Review │ Done
 Lead: plan ready, writer started…              │ Writer    ▶ step 4/12   [#12 → Writer]       [#9]
                                                │ Reviewer  · waiting
```

The label «Crew» is the single key `crews.name`. The member view reads `GET /v1/crews/runs/{job}`; the Kanban is the ticket board filtered by the crew.

### 854.7 Trading, as a design example only

A `fanout` crew: `news`, `picks`, `whales`, `risk` (chat agents, read-only data sources) and a lead that synthesises a daily note. Every order would be a
**proposal behind an approval card**; **nothing touches real money, no broker integration is built or specified** (Trade Republic has no verified
official API). It exists to show the model needs no coding-specific field. It is not in the Hub.

### 854.10 Modes for ERI Code: the coding roster and a graph-first architect

Idea (Roo Code's Architect/Code/Debug/Ask/Orchestrator modes, as data; no code taken): ERI Code can hand a request to a **named specialist agent**, not
only inside a crew. The Hub already holds ~76 agents (ECC imports: `planner`, `architect`, `code-architect`, `code-reviewer`, `tdd-guide`,
`security-reviewer`, `build-error-resolver`, `silent-failure-hunter`, `refactor-cleaner`, `doc-updater`…), so **nothing is recreated**. No older coding
«lab» preset exists on this server (searched `/mnt/cache/projects`), so the only new agents are `coder` and `graph-architect`.

- **(a) The roster** (Hub PR #11, `rosters/coding/roster.json`, schema `roster.schema.json`, validated): ten members with a short `mode` name, **where each runs**
  (`runs_on`) and a one-line summary: `architect` (graph-architect, chat), `planner` (chat), `code` (coder, code), `tdd` (tdd-guide, code), `debug`
  (build-error-resolver, code), `review` (code-reviewer, chat), `security` (security-reviewer, chat), `hunt` (silent-failure-hunter, chat), `cleanup`
  (refactor-cleaner, code), `docs` (doc-updater, code). The placement lives in the roster because the imported agents keep their upstream text unchanged; the validator
  refuses a roster that contradicts an agent's own `runs_on`.
- **(b) Graph-first architect** (`graph-architect`, a new original preset, read only): its method is to call `list_repos`, then `get_graph_report`, `query_graph`,
  `explain_node`, `path_between`, `affected_by` of the eri-coding MCP server before answering, to say which claims come from the graph and which are inference, and to
  say the graph's date. **Graphs today** are built by the host's nightly job (`update-graphs.sh`, bounded budgets, `GRAPHIFY_ONLY=<repo>` for one repository);
  no tool of an agent can build one and there is no approval kind for it. So when a repository is «(no graph)» or unlisted, the agent says so and **asks the person**
  (`ask_user`) whether to go on without a graph or wait; it never pretends. A «refresh this graph» action with an approval card (the run spends LLM calls)
  is a follow-up.
- **(c) The picker.** `GET /v1/crews/modes[?runs_on=chat|code]` (this PR, behind `CREWS`) returns the agents the person may use, each `{id, name, summary,
  runs_on}`, with the same visibility rules as a chat with the agent: the data of a mode list in ERI Code and of the slot editor. Delivery, **specified, not built**:
  a `chat` mode in ERI Code is a consult sub-turn of that agent on the message (`consult_agent`'s own rules, relay, approvals, §117/§154) answering inside the
  session; a `code` mode starts or continues an ERI Code session with the agent's instructions as the session's method (what a coding slot already does);
  per message the person picks a mode in the composer or types `@mode` (§264's `@alias` for chat agents); an «Orchestrator» mode is a crew (854.3).
  Approvals stay ERI Code's; a mode never grants a tool the person lacks.

### 854.11 Autonomy, the one-time confirmation and the human gate (round 3)

- **Default and override.** `crew.autonomy` is the level of every coding/remote member; `slot.consent` overrides it for that slot. `effective = slot.consent || crew.autonomy`.
  Typical: everyone `full_auto`, a reviewer at `classic`.
- **Confirm once per crew, not per agent.** When a coding or remote slot's effective level is `semi_auto` or `full_auto`, the crew needs ONE confirmation:
  `POST /v1/crews/{id}/confirm-auto` (owner only, never a member) stores `{by, at, fp}` on the crew. `fp` fingerprints the members (kind, agent, **role/prompt**, model,
  machine, gate, effective level), the default and the flow; **any material change gives a new fingerprint, so a run is refused with 409
  `crews.auto_confirm_needed` until the person confirms again** (this includes a level newly raised to full_auto). The view shows `auto_confirm {needed, confirmed, by, at}`.
  The confirmation is what ERI Code's `auto_confirmed` and the machine's `auto_confirm` receive; `full_auto` of a coding slot still goes through ERI Code's own
  `request_full_auto` approval. Chat-only crews never need it. Remote slots keep their per-machine opt-in (854.4).
- **Human gate.** A member **at the level `classic` implies the gate**: a coding or remote member whose effective level is `classic` (the crew's default, which is `classic` unless raised, or its own override), and a chat member explicitly set to `classic` (`consent: classic`, the only level a chat member takes: its tool approvals are the person's usual gate). `slot.human_gate: true` is the explicit flag for members at higher levels; the lead is never gated (`model.gated`). So a crew left at the default stops after every coding member, and «everyone full_auto except a reviewer at classic» is one override. The gate: After that member's output the run **pauses** (slot state
  `awaiting_human`, job meta `gate {slot, output}`, outside the concurrency cap), the person gets a push (`notify`, category job, source `crew`, deep link to the run) and answers with
  `POST /v1/crews/runs/{job}/gate {decision: approve|reject, comment?}` (the run's owner; 409 `crews.gate_closed` if nothing is open). **Approve** continues; in a review loop it
  counts as the reviewer's `APPROVED` even if the model said `CHANGES`. **Reject** in a review loop is the verdict `CHANGES (human review): <comment>` followed by the reviewer's notes, so the
  writer runs again (bounded by `max_rounds`, a human gate can recur each round); elsewhere it stops the run with 409 `crews.gate_rejected`. **Timeout** (`CREWS_GATE_TIMEOUT_S`, default 900)
  never approves: the run fails with `crews.gate_timeout`. The job's budget is `CREWS_RUN_BUDGET_S + CREWS_GATE_TIMEOUT_S`. The wait is in memory: a restart fails the run, it does not resume by itself.
  **A scheduled crew is never allowed to stop at a gate**: creating or editing a schedule whose crew has a gated member is refused (422 `schedule.crew_has_gate`, naming the members and saying to raise their level, remove the gate or start the crew by hand); a gate added after the schedule exists makes the run fail at once with the same message, before any member runs.
- **Graph refresh.** Built: see 854.14.
- **Tests.** `test_crews.py`: default vs override, the fingerprint changing for each material edit, refusal until confirmed and again after a change, nothing to confirm for chat-only or all-classic crews,
  the gate pausing, approve, reject-with-comment in the loop, reject outside it, timeout never approving, the push, owner-only route and the live view.

### 854.8 Out of scope / follow-ups

The picker's delivery inside ERI Code (854.10 c) and the graph refresh action with an approval card (854.10 b); Hub install flow for a crew (read the template, create the agents with approval cards, then the crew); the §427 board wiring (and its fan-out cap
for crews); an LLM lead choosing the next member; per-slot tool narrowing; the project-page crew list and its project-scoped read check; auto-resume of
an interrupted run (Hermes `delegation.auto_resume`: the job meta already holds each finished step); verification of the coding and remote slots against
a real ERI Code runner and a real machine.

### 854.13 The lead is the one point of contact

Any member can carry a human gate (the reviewer was only an example). The interaction model is **one contact: the lead**.

- **Members report to the lead.** The lead's final brief carries every member's output, and the gate or a question a member cannot settle is **surfaced by the lead**: the run's push
  says «<crew>: <lead> needs your review», the run view shows the gate under the lead. The person talks to the lead by default (the crew's chat, the lead's answer is the report).
- **Opening one member.** The person may open any chat member in the run view and write to it: `POST /v1/crews/runs/{job}/members/{slot}/message {text}` (the run's owner) runs one
  consult sub-turn of that member's agent, with its own output of this run as context, and returns its reply. The exchange is stored in the run (`direct`, last 20) and **the lead is
  told**: its final brief ends with «The person also wrote DIRECTLY to members during this run» with the message and the member's reply. Only chat members for now (409
  `crews.member_not_chat`); a coding or remote member is opened in its own ERI Code session or terminal.
- **Direct escalation is an opt-in per member**: `slot.escalate: true` lets that member's gate notify the person itself («<crew>: <slot> is waiting for you»); without it the lead is the
  voice. The lead itself cannot carry it.
- **Notification preference** lives on the crew (`notify`: `push` default, `chat`, `call`) with an optional per-member override (`slot.notify`). Only `push` acts today; the other two are
  stored and fall back to a push (the in-app call is 854.12). Not part of the full_auto fingerprint: it changes who is told, not what runs.
- **Web.** Crew section (menu entry only while `CREWS` is on, i18n key `crews.name` = «Crew» in every language), list, editor (add/remove members, agent, model, kind, autonomy override,
  human gate, escalate, remote machine and opt-in, flow, parallelism, the one-time confirmation), run view (live state per member, outputs, the gate with approve/reject and a comment, a message box
  per chat member). Shared helpers: the dashboard's own `settings-*` components and the `assist` client; no new component library. Not built: the shared board (§427 wiring), the `@mode` composer picker.
### 854.14 Refreshing a code graph, after an approval

Graphs are built by the host's nightly job (`update-graphs.sh`, bounded budgets, `docs/dev/graphify-update.md`); an agent cannot build one. A **person** can ask for one repository now:

- `GET /v1/graphs/refresh` → `{enabled, repos}` (the repositories of the graphs index); `POST /v1/graphs/refresh {repo}` (own session, personal space, `extra=forbid`) validates the slug against that index
  (404 `graphs.unknown_repo`), allows `GRAPH_REFRESH_PER_HOUR` (3) asks, and creates an **approval card** of kind `graph_refresh` (same flow, nonce and phone path as the others; the card says it spends LLM calls).
  Answer 202 `{status: approval_pending, approval_id}`. Nothing is written yet. Off (404 `graphs.refresh_off`) unless `GRAPH_REFRESH_QUEUE` names a directory.
- Only «Approve» runs the executor: it checks the payload again (owner, op, slug still in the index) and writes **one file `<repo>.req`** `{repo, requested_by, approval, at}` into the queue (atomic; a second approval replaces it).
  No path, command or text from the request is ever used.
- **Host consumer** (`graphify-refresh-queue.sh`, a separate file for the operator to install next to `update-graphs.sh` and run from cron; the repository does not install or run it): for each `*.req` it takes
  the repository name from the FILE NAME only, checks `^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$` and the graphs index (else renames to `.rejected`), then runs `GRAPHIFY_ONLY=<repo> update-graphs.sh`. A failed or partial
  update (exit 76) keeps the request; one consumer at a time (`flock`). Env: `GRAPH_REFRESH_QUEUE`, `GRAPH_REFRESH_INDEX` (also read by brain-assist, read-only mount of the graphs folder), `GRAPHIFY_UPDATE`.
- The architect agent (§854.10) still only asks the person; a client offers the button. Tests: `tests/test_graph_refresh.py` (off, validation, card before write, executor guards, rate limit, and the real script with a fake update).

### 854.16 Security review of the first rounds (fixed)

An independent read-only review of §854 found the following; each is fixed with tests.

- **Injection into automatic members.** Free text from a tool-using chat member (it may have read a page, a mail or a document) used to flow into the brief of a semi_auto/full_auto coding or remote member.
  Now a crew is **refused at run time** (409 `crews.untrusted_into_automatic`) when such a member comes before an automatic one (a pipeline: any step before it; a review loop: any other step, since the reviewer's notes feed the writer);
  the way out is `classic` on that member (it asks the person for each action), a member without tools, or a fan-out (it passes only the goal). A tool-using agent is one whose tool list is null (every tool) or not empty.
- **The confirmation covers more.** The fingerprint now also holds the project, `max_parallel` and a digest of every referenced agent's instructions, tools, model and knowledge **as the caller sees it at that moment**,
  so another person's edit of a shared agent asks again. It is recomputed at every run and in the crew's view. A scheduled crew with an automatic member is not possible: it cannot be confirmed for a goal that is not fixed (scheduling needs no gate, 854.11).
- **Who may.** Creating, changing, confirming (always) and starting a crew that has a remote member or an automatic level needs the person's own browser or app: `cli_remote.crew_driver` = §771's `driver` rules without the machine feature switch
  (no LAN identity, unrestricted, agent or CLI machine token; personal space). The crew's runner never answers the machine's approval requests.
- **The machine is left as it was found.** `crew_drive` puts the machine's previous permission mode back in a `finally` (also after a timeout) and audits it as a restore; every `crew.send`, `crew.mode` and `crew.interrupt` row carries
  `crew=<id> run=<id>` (still no content). `crew_machine` applies ERI Code's own gate (`_owner_client`) and refuses a machine that speaks protocol 1.
- **Gates are exact.** A gate is keyed by (run, member) and carries the moment it opened; the answer names the member and that moment (`slot`, `since`, both required): 409 `crews.gate_stale` for an old one, `crews.gate_closed` for none.
  A fan-out with two gated members has two independent gates (`progress.gates`).
- **Direct messages** (854.13): the member's reply reaches the lead framed as data like the other material; at most 10 a minute per person; refused (409 `crews.run_finished`) once the run is over.
- **Graph refresh:** the config route has the same personal-session check as the POST; the host consumer waits `GRAPH_REFRESH_COOLDOWN_S` (3600) after a failure, sets a request aside after `GRAPH_REFRESH_MAX_TRIES` (3) and keeps a request that was replaced while the update ran.
- **A ticket assigned to a crew** (`agent:crew:cr_…`, 854.5): mem0-api cannot see brain-assist's crews, so it only accepts the value from brain-assist's own door (`via` eri…). **The code that assigns must first check the crew belongs to the person** (`crews.store.get(owner, space, id)`): there is no route in brain-assist that assigns a crew yet, so this is a rule for the future caller, not a hole today.
- **Tests:** `tests/test_crews.py` (injection both ways, the digest, the strong caller, the keyed gates), `tests/test_cli_remote.py` (restore after a timeout, audit refs, protocol 1, and the import test: only `crews/*`, `bgtasks.py` and `schedules/runner.py` may import `crews.runner`/`crews.remote_slot`, and those two never `remote_slot`), `tests/test_graph_refresh.py` (cooldown, set-aside, replaced request).

### 854.18 Template gallery (Hub crews)

`GET /v1/crews/templates` lists the crew templates of every configured hub (the `crews` array of its `index.json`, kept in the compact copy of
§852 with its conditional daily refresh, size caps and offline copy) and, when no hub supplies a `coding` template, the shipped one: a server
with no network still offers it. Each template is third-party data: it is rebuilt from the fields we know (`model.clean_template`: id, name,
description, a lead and 1 to 10 `chat` or `coding` members each naming a Hub agent by `agent_hub`, flow, autonomy, `max_parallel`), checked with the
same rules as a crew, capped at 40 per hub, and validated again when read back from the cache; whatever fails is skipped. A template never carries
a remote member, a person's agent id, a model or a machine. Each entry also says `origin` (`eri` or `community`), `validated` (reviewed by the ERI
maintainers) and `source` (`hub` or `shipped`); the web gallery shows them as a badge. Choosing a template only fills the editor: the person picks
the installed agent for each role and saves. Installing the referenced Hub agents in one tap is a follow-up.

**Language: the Hub is English-only, ERI shows it translated (`crews/autotranslate.py`).** Either everything is in the person's language or everything is
English, never a mix, and nobody maintains per-language variants in the Hub. `GET /v1/crews/templates?lang=it` returns each template in English at
once; the DISPLAY texts only (name, description, the lead's role text, each member's role text) are translated by the same cheap non-thinking local
alias the writing tools use (`HUB_TRANSLATE_MODEL`, default `locale-1-tastiera`), in one call per template with no tools. The Hub text is data: the
system prompt says so, the answer must be a JSON object with exactly the keys that went in, every value a string, capped (80/400/600), control
characters and angle brackets removed; anything else is refused. The result is cached on disk (`HUB_TRANSLATIONS_CACHE`, at most
`HUB_TRANSLATIONS_MAX` entries) by (template id, hash of the English texts, language), so a text is translated once and a changed text again. The
request never waits for the model: a miss answers in English with `translating: true`, the work runs in the background and the next read (the web
polls a few times) finds `auto_translated: true`, the translated texts, and `original` (the English display texts, for the toggle). English, a
language with no known name, or `HUB_AUTOTRANSLATE=off` (default `on`) means no translation. What runs stays English: a draft made from a template
takes the ORIGINAL role texts (the prompts a model receives), the translation is only what the person reads. The card shows a small «auto-translated»
badge that flips it to the original. The member names in the gallery come from the dashboard's own translation of the well-known role ids (planner,
writer, reviewer, lead), else the id. Follow-up, not built: the same for the agents and skills galleries.

### 854.17 ERI Chat apps (Android and the shared panel)

ERI Chat has a **Crew** page: the list, one crew's run with the live state of every member, the human gate (approve or reject with a comment) and a message box per chat member. Building and editing a crew stays on the web.

- **Offered** from the agent gallery («Crew») only when the agents catalogue says so: `autonomy.crews: true`, added by the server only while `CREWS` is on (the app never infers it). Same pattern as the roster (§425).
- **Code:** `core:model` `shared.crews` (tolerant models and `CrewState`), `core:network` `CrewsApi`, `core:chatui` `CrewSource`, `CrewsViewModel` (polls the run every 2 s until it is over; the gate answer carries the member and the moment it opened, so a stale one is refused by the server), `CrewsScreen`.
  The same screen serves **Android** (`ChatHome`) and the shared **panel** used by iOS and the desktop (`AgentsArea`). Strings: `crews_strings.xml` in English and Italian (the app languages); the label is «Crew» in both.
- **Not built:** ERI Code's own screens (later), a crew editor in the app, push deep links into a run («brain://crews/…» is sent by the gate's push but the app does not open it yet), two gates open at once show the first.
- **Verified:** model, API and view-model tests run in CI; the iOS Kotlin klibs compile (checked locally with the Linux toolchain); not run on a device or a simulator.

### 854.15 Operating notes (not done by the repository)

- **Enable crews:** `CREWS=1` (and, for coding slots, `CREWS_CODE_SLOTS=1`) in brain-assist's environment; `CREWS_STORE` (default `/data/crews.sqlite`) on its data volume.
- **Graph refresh:** mount the graphs folder read-only into brain-assist (`GRAPH_REFRESH_INDEX`, default `/graphs/index.json`), give it a writable queue directory (`GRAPH_REFRESH_QUEUE`) that the host also sees, and
  install `graphify-refresh-queue.sh` next to `update-graphs.sh` with a cron line running it every few minutes. These are the operator's changes; none is made by this repository.
- **Checking a coding slot on the real ERI Code runner:** `docs/operate/crews-real-runner-check.md`.

### 854.12 Future: how the person is reached at a gate

A per-crew and per-slot **notification preference** for the human gate and for an end-of-work review before a merge: how the person wants to be reached, from
quietest to loudest: a chat message, a push, or an **in-app call** in ERI Chat, like a WhatsApp call: the agent calls proactively, the person answers and talks
to it by voice. The same mechanism would serve proactive agents in general (§264 autonomy), not only crews. It would reuse the existing voice WebSocket stack
(STT, TTS, the voice session of §178 and the call agent) with the server as the caller; only the ringing is new. Platform constraints to check before building:
Android needs a self-managed `ConnectionService` and a full-screen intent (and its permission on recent versions); iOS needs CallKit with a PushKit VoIP push,
whose rules require that every VoIP push is shown as a call (Apple terminates apps that misuse them), so a call can only be a real, human-awaited event, with
a quiet-hours and rate limit. Until then the gate uses the push of 854.11.

### 854.9 Tests and what is verified

`brain-assist/tests/test_crews.py`: flag off = 404 and no file; validation (slot ids, kinds, caps, flow, consent levels, remote opt-in and machine, model);
CRUD owner-scoped; the runner with `consult._sub_turn` faked (pipeline, fanout under the cap, review loop, lead last, refusals before any step); coding slot
behind its flag with ERI Code faked, and the watcher hand-over; the schedule target; `runs_on` through create/patch/export. `test_cli_remote.py`: the
machine opt-in is web-login only, a crew cannot drive without it or as a stranger or unrestricted, the mode then prompt order and the content-free audit,
the timeout interrupt, and the import test (only `crews/remote_slot.py` besides `main.py`). mem0-api: `agent:crew:<id>` only on the internal door. No
model, no network.
