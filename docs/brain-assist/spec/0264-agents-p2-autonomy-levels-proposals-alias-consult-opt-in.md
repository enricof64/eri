## 264. Agents P2: autonomy levels, proposals, @alias, consult opt-in (2026-11-16, branch `feat/agent-autonomy`)

Design: `docs/design/2026-11-16-agent-evolution.md` (sections 6, 6.4) with the owner's decisions of 2026-11-16. Everything lives in `agents.meta` (no column), absent = today's behaviour; no tool the model can call reads or writes any of it.

### 264.1 Fields (`PATCH /v1/agents/{id}`, additive in every response)
`autonomy` (`off` default, `read`, `propose`, `act`), `alias` (2-24 chars `[a-z0-9_-]`, reserved words refused, unique per person/space, 409 `agents.alias_taken`), `callable` (other agents may consult it), `can_consult` (this agent may consult callable agents), `budget {monthly}` (money, only for a paid model). Responses also carry `autonomy_effective`. Versioned (`to_preset` carries `autonomy`, `callable`, `can_consult`: a change is a new version). Never applied by an IMPORT (bundle, preset, hub, copy to a space, duplicate): the new agent starts `off`, no alias, not callable. A version restore keeps the CURRENT level.

### 264.2 What each level does (an unattended run = a schedule with `agent_id`)
| level | tools in the run | writes |
|---|---|---|
| `off` | as before | owner approval card, as before |
| `read` | only tools the SERVER declares read-only (`readOnlyHint` and risk `read`, no two-step preview) | impossible: not in the offered list AND refused at `registry.invoke` |
| `propose` | read tools plus the allowlisted write tools | a write is never executed: a row in `agent_proposals` (frozen args), the run is told |
| `act` | as `propose` | accepted only with `AGENT_AUTONOMY_ACT=1`, by an install admin (in a work space also a space manager and `AGENT_AUTONOMY_SPACE_ACT=1`); NO executor yet: the undo log (§235) is record-only, so it behaves as `propose` |
Enforcement is on the server, keyed on the server's declaration, never on the allowlist or the owner's risk override. The level is read from the STORED agent at each run into `channel.autonomy`; the run's channel is `schedule`, so the approval policy (§225) can never answer `auto` there. The run takes the plain tool loop (not longjob) in the background lane (it yields to interactive work), reports into the agent's OWN conversation (channel key `agent:<id>:auto`, bound to the agent), with caps: steps 8, 600 s, 60000 tokens (env can only lower them); at the token cap the next step goes without tools so the model must write its report.

### 264.3 Proposals
`GET /v1/agents/{id}/proposals`, `GET /v1/agents/proposals` (those the caller may edit), `POST /v1/agents/proposals/{id}/approve|reject`. Deciding needs the strong approver (owner's app token or real web login, as §26) AND edit rights on the agent; claimed once (`pending` to `approved|rejected` atomically, a second click is 409); approving runs the FROZEN call through `registry.execute_approved` as the member the run acted for (executed or failed with the result stored). At most 20 pending per agent, identical ones collapsed. Pending ones are listed in the morning brief (`proposte_di_agenti_in_attesa`, personal space only). Not done: the approved call does not pass the dispatcher's idempotency key or the undo log (known gap of §235: approved card actions); a chat card with Approve/Reject buttons.

### 264.4 Budget
Default model of an agent is the local one. A paid `model` spends from `paid_usage` (source `agent_run`, ref = agent id): a run does not start when the agent's monthly cap, the provider's or the person's budget (§200) is used up; it posts one line (`Stopped: ...`) in the agent's chat, status `skipped`, no model call. The advisor model like ERI Code's is NOT built.

### 264.5 @alias and consult
`@alias question` at the start of the person's own message, in app/chat/web only, routes THAT turn to the agent (the conversation is not bound to it); the alias is looked up among agents `can_use` allows, so a stranger's agent is never woken; ignored for WhatsApp, voice, schedules, sub-turns. `consult_agent` for an agent: allowed only when ITS stored `can_consult` is set and the callee is `callable` and usable, never itself, 1 consult per agent turn by default (`CONSULT_AGENT_MAX_PER_TURN`; per agent see 264.8), depth 1 as before (a consulted sub-turn can't consult). ERI's own consult is unchanged.

### 264.6 Memory (migration note)
Outside work spaces a person's agent feeds the person's memory (end-of-conversation) only when its allowlist gives it `remember` (a null list = every tool: yes). Before, every agent turn fed it. `AGENT_MEMORY_FEED_LEGACY=1` restores the old behaviour. Work spaces are unchanged.

### 264.7 Tests and not verified
`tests/test_agent_autonomy.py` (levels, never-write, proposals lifecycle, budget, caps, alias, consult, memory, canaries: hostile tool text cannot raise a level, widen the allowlist, change a schedule or approve a proposal; no registered tool touches agents/schedules/proposals); spaces golden regenerated (7 additive keys). Not verified: a real model run, a real paid model, the Studio selector (separate PR).

### 240.2 Onboarding (step 3, branch `feat/ios-parity-task-3`)
ERI Task on iOS shows the shared `:core:onboarding` screen when there is no profile (token, QR scan, sign-in with `oidcApp = "tasks"`)
instead of the «No server yet» text; the Task target gets the camera usage text. Rebase on the Chat agent's changes to the module when they land.

SPEC §880 adds the level `inbox` (between `read` and `propose`), the per-job capability class and the three-tool inbox allowlist.

### 264.8 Per-agent consult limit (2026-12-13, branch `fix/consult-limits`)
`consult_per_turn` (integer, `PATCH /v1/agents/{id}`, `agents.meta`, same path as `can_consult`; an agent editor in the web studio has the field next to it): how many consults THIS agent may start in one turn. Absent, null or 0 = the global `CONSULT_AGENT_MAX_PER_TURN` (1). Values above `CONSULT_MAX_PER_TURN_CAP` (default 10) are clipped on save and again on read, never an error. ERI's own limit is `CONSULT_MAX_PER_TURN` (default 4). Unchanged: crew members of a project consult nothing (§854), depth stays 1. The `consult.too_many` message names the EFFECTIVE limit of the caller and tells the model to say which agent it could not consult and what is missing, or to ask the person to continue in a new message.

Two separate limits: the TOTAL of consults in a turn (above) and the PARALLELISM, `CONSULT_MAX_PARALLEL` (default 3; 0 or 1 = one at a time): how many run at the same moment, enforced by a semaphore per turn AND one per process (several people or turns together stay under it). Consults beyond it WAIT for a free place (never refused); each one's time budget and retries start when it really starts; the places are released in every case (error, timeout, cancellation). Background consults (`background`) are not gated.
