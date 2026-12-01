## 802. /loop and /schedule inside a session (2026-11-30, branch `track/code-parity-b4`)

Block 4 of the Code-parity track, the CLI part (I1). Guide for authors of modules: `docs/dev/queri-plugin-registry.md`; the module is `core/src/scheduler.ts` (phase `session`).

### 802.1 Contract

- `/loop 10m <request>` sends the request again every interval (1 minute to 24 hours); `/loop` lists what is active; `/loop stop [ID|all]`. `/schedule in 30m <request>` runs once; `/schedule daily 09:00 <request>` runs at that clock time every day while the session is open.
- **Only the person starts one.** They are slash commands; there is no tool, so the model cannot schedule anything (a test asserts only `loop` and `schedule` are registered). This is the same rule as background sub-agents (§798): the 14/09 delegation loop is the reason for each limit below.
- **Limits.** At most 3 active at once; an interval under a minute is refused; a repeating job stops after `ERI_LOOP_MAX_RUNS` runs (default 24, at most 200); `in` runs once; a run is SKIPPED, not queued, when the agent is busy or the person has typed something waiting (a one-shot tries again a minute later); never in Bypass mode (the run is refused and the job stopped; starting one in Bypass is refused too); never without a terminal and an interactive session.
- **Nothing outlives the session.** Timers are cleared at `session_shutdown`; nothing is written to disk; nothing is re-armed at the next start. A schedule that must run with no session open would need a daemon and is NOT done: ERI Code's scheduled sessions (I2) belong to the server and the notifications API.
- The request goes out as the person's own message (`sendUserMessage`), so it passes through the permission rules like anything they type. `ModuleCtx` gained `mode()` (the approvals' current mode) for modules that must not act in Bypass.

### 802.2 Not done, and what is verified

- Not done in this block: H (fewer permission taps in ERI Code: closing the `HOST_EXEC` auto hole, finer prefix classes, shared project rules `.eri/permissions.json`). It changes `policy.py`, `policy.ts` and the golden vectors together, and shared allow rules from a repository need the content-pinned trust of hooks (§786) first. I2 (an ERI Code session started by a schedule) needs the server and the notifications API.
- J (ERI Chat to ERI Code) already exists as `code_task` (SPEC §144: project found by name, approval card on the phone, session in the chosen mode, summary and PR posted back in the same chat); nothing to add without a live session to check the routing prompts against.
- Tests: `scheduler.test.ts` with a fake clock (parsing, run limit, 3 active, busy skip and one-shot retry, Bypass, daily, commands, no tool, session end clears the timers). Not run: a real session where a loop fires into a running turn.
