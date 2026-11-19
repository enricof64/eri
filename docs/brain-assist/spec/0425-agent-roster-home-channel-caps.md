## 425. Agents: roster with live status, home channel, per-agent caps (2026-11-19, branch `feat/agents-w5-autonomy-home`)

Work package W5 of `docs/design/2026-11-19-agents-proactive-contracts.md` (section 6). It builds on §264 (autonomy levels, proposals, the monthly money budget), §423 (the Studio panel registry) and §424 (checks before the model; `schedule_runs`). **Everything is behind flags that are OFF by default; off = today's behaviour, byte for byte** (tests prove it: an autonomous run with the flags off leaves the conversation meta, the agent meta and `schedule_runs.tokens` exactly as they were).

The autonomy selector (`off | read | propose | act`, `act` gated by `AGENT_AUTONOMY_ACT` and an administrator, §264.2) already existed in the web Studio and is unchanged. W5 adds what makes autonomy usable and visible.

### 425.1 Flags

| Flag | Default | Effect |
|---|---|---|
| `AGENT_ROSTER_ENABLED` | `0` | `GET /v1/agents/roster` exists; the catalogue (`GET /v1/agents/tools` → `autonomy`) gains `roster: true`; the web Studio shows the «Agents» roster tab, the apps the roster screen. |
| `AGENT_HOME_CHANNEL` | `0` | `POST /v1/agents/{id}/home` exists; a run marks and pins the agent's home conversation; catalogue `home_channel: true`; the web edit screen shows «Home» and the alarm clock. |
| `AGENT_CAPS_UNATTENDED` | `0` | The caps are ENFORCED on unattended runs (425.4); catalogue `caps_enforced: true`. Without it caps are stored, shown and counted, never enforced. |
| `AGENT_CAPS_WARN_PCT` | `80` | Where the one warning line is posted (1-99; anything else is 80). |

Any of the three first flags also turns on the `caps` field (accepted by `PATCH /v1/agents/{id}`, shown in the agent JSON, catalogue `caps: true`) and the usage counters. Clients never infer a flag: the catalogue says it. Without a flag, `PATCH {"caps": ...}` is 404 `agents.caps_off`, the routes are 404 `agents.roster_off` / `agents.home_off`, and the agent JSON has no `caps` key.

### 425.2 Roster and status

`GET /v1/agents/roster` → `{"agents":[{id, name, emoji, color, state, detail, autonomy, pending:{approvals, proposals}, last_run:{status, at}|null, next_run, home_conversation, usage:{runs_today, cap_runs, month_tokens, cap_tokens, cap_amount, warn, blocked}, last_error?}]}`: the caller's own agents, in the caller's own space (a personal agent is invisible in a work space; another person's never appears). The state is derived on read from rows that exist (never written by a model, never stored), with this precedence:

1. `working`: a run of one of the agent's schedules is `running`; `detail` = the schedule's name (the step is only known when the run ends, so none is shown);
2. `waiting_for_you`: a pending proposal (§264) of this agent, or a pending approval of its home conversation;
3. `paused`: autonomy `off`, or the agent has schedules and all are disabled;
4. `idle`.

A waiting item beats `paused` on purpose. The route is included before `/v1/agents/{id}` (otherwise «roster» would be read as an agent id); `agents/.*` is already in the dashboard edge's allowlist, so no nginx entry is needed.

### 425.3 Home channel

The home of an autonomous agent is the conversation `agent:<id>:auto` that scheduled runs already post into (one per member in a work space). With `AGENT_HOME_CHANNEL`: after a run (and on `POST /v1/agents/{id}/home`, idempotent: same conversation, same pin, 404 for an agent the caller cannot use) the conversation gets `meta.home = true`, `meta.pinned = true` and the real pin of the person it belongs to (the owner's, or the member's own pin in a space or shared account); for a personal agent the caller OWNS `agents.meta.home = {conversation_id, pinned}` (never written into someone else's agent, e.g. a public one, nor into a space agent; nothing reads it, the roster finds the home by key). Clients open it from the roster entry (`home_conversation`) or from `POST .../home`. The status line is **not** a message: it is the roster entry, so a quiet agent never floods its home. The only lines the system adds are the cap warning and the cap stop (425.4), once per period each.

### 425.4 Caps: `stops: unattended`

`PATCH /v1/agents/{id}` accepts `{"caps": {"daily_runs": int, "monthly_tokens": int, "monthly_amount": number, "stops": "unattended"}}`; absent keys stay, `null` clears one. `monthly_amount` is the existing `budget.monthly` of §264.4 (one money cap, not two). The caps and the counters live in `agents.meta` (`caps`, `usage`, `caps_state`), written only by that route and by the scheduler; they are not part of an export, a duplicate or a copy. The counters are in `agents.meta` and not summed from `schedule_runs` because that table keeps only the last 50 runs of a schedule (so the meter reads these counters, not `schedule_runs.tokens` as the work order first said, and they start at 0 when a flag is switched on). A run counts once it is past every check that can skip it (the §264 money budget included). As with the §264 money budget, the caps of a PUBLIC agent are shared by everyone who schedules it: strangers' runs use up its owner's cap.

Semantics (enforced only with `AGENT_CAPS_UNATTENDED`):

- caps stop only **unattended** work, **before it starts** (`execute_run`, next to the §264 budget check). Nothing in the chat path imports the caps (a test scans the source), so **a person's message to the agent always runs**; a turn is **never cut mid-way** (no enforcement inside the loop: a run that crosses 100 % finishes, the next one is skipped);
- `trigger = manual` («Run now») is a person's request: it counts in the meter and is never blocked;
- at `AGENT_CAPS_WARN_PCT` of a cap one warning line is posted in the home channel (once per cap and period); the roster shows `usage.warn`;
- at 100 % the next unattended run is `skipped` with ONE line and one push, once per period; the following ones in the same period are skipped silently (no prompt, no line, no push, no model call);
- caps count only their own agent; local models count runs and tokens, a paid model also money through the existing `paid_usage` (§200);
- daily runs reset by day and tokens by month in the schedules' timezone.

`schedule_runs.tokens` (W4's column) is now also written for autonomous runs while a W5 flag is on (W4 wrote it only for runs with checks).

### 425.5 Clients

Web: the Studio tab «Agents» (roster: a list of contacts with the state chip, usage meter, «Open home», proposals/approvals counts) and, inside the agent's edit screen, a «Home and alarm clock» section: the alarm clock (the agent's schedules from `/v1/schedules` with `agent_id`, plain-language presets, next three dates, pause, and W4's «checked 14:02, nothing new» line when checks are on), the limits form (runs per day, tokens per month; the money cap stays the «Monthly budget» field of the main form, shown read-only there, so one form can never overwrite the other) and the usage meter. The edit screen gets its sections through `studio-panels.js` (`registerSection`, one call site in the builder render and one in `afterBuilderRender`; the same hook W2's notes can use). Apps (ERI Chat, Android and iOS shared models): `AgentRosterEntry` and friends in `core/model`, `AgentsApi.roster()/openHome()` in `core/network`, the roster and agent-home screens in `app-chat`; caps are read-only there, with a deep link to the web (settings are edited on the web).

### 425.6 Tests

`tests/test_agent_roster.py` (state matrix with precedence, route not shadowed, per-person scoping, lifecycle idle/working/waiting/paused, pending approvals, home idempotent and the same conversation the run posts into, per-member homes and pins, flags off), `tests/test_agent_caps.py` (validation, one money cap, tells once, manual never blocked, warning once, never cut mid-run, only own agent, stored-not-enforced, period roll-over, exports carry nothing, flag-off equivalence of an autonomous run, no import of the caps outside agents/schedules, approval policy still `ask` on channel `schedule`). Web: `mem0-dashboard/tests/roster.test.mjs`. Apps: `AgentRosterTest` (JVM).

Not verified here: the Kotlin screens were compiled by CI only (no JDK on the build host), nothing was run on a device or on the live server, and no flag was switched on anywhere.
