## 798. Background sub-agents (opt-in, capped, resumable) and /security-review (2026-11-30, branch `track/code-parity-b3`)

Block 3 of the Code-parity track, the part that is safe to do on the QuERI side now. Sub-agents stay as they were; this adds the background mode on top and keeps it OFF.

### 798.1 Contract

- **Opt-in by the person, never by the model.** `task` takes `background: true`; it works only when background sub-agents are on: `/subagents on` (this session), `/subagents default on|off [N]` (written to `<agentDir>/subagents.json`, which the policy keeps out of the model's reach, next to `trustedProjects`), or `ERI_SUBAGENTS_BACKGROUND=1`. Off, the call returns an error saying only the person turns it on. The foreground `task` (wait for the answer) is unchanged.
- **Hard caps (the 14/09 delegation loop of three hours is the reason).** Parallelism `maxParallel`, default 2, configurable 1..8 (`/subagents max N`, the file, `ERI_SUBAGENTS_MAX`) and shown by `/subagents`; at most 20 jobs started per session; each job is killed after `ERI_SUBAGENT_MAX_MIN` minutes (default 30); a child never has the `task` tool (depth 1, unchanged); ending the session kills every job (no orphan). A call that asks for more jobs than the room left is refused whole.
- **Returns at once.** The tool result lists the job ids and tells the model to do other work and collect later. When a job ends the person gets a notification and the model's NEXT turn is told (`sendMessage` with `deliverAs: "nextTurn"`): nothing starts a turn by itself.
- **Reading and managing.** `task_result {id}` gives the state and final answer (never waits; a running job says so); with no id it lists the jobs. `/agents` lists them, `/agents kill ID` stops one (the person's command; the model has no tool to kill).
- **Resume.** `task {resume: "<finished job id>", task: "follow-up"}` starts a new child with the earlier brief, the earlier answer and the follow-up (a child session is `--no-session`, so it cannot be reopened; the carry-over is explicit text). A running job cannot be resumed. A resumed job runs in the foreground or, with `background: true`, in the background under the same caps.
- **State on disk.** `<agentDir>/subagent-jobs/<id>.json` (0600), written at start and at the end, pruned after 7 days, so `task_result` answers from another process too.
- `SubagentStop` hooks (§786) still run for each background child when it ends.
- **`/security-review`** (`security-review.ts`, a module): sends a read-only security brief as the person's own message (injection, authz, secrets, SSRF, crypto, unpinned dependencies; `file:line`, attack, fix, confidence) and suggests delegating the reading to the read-only `reviewer` agent. `/review` already existed (roles.ts).

### 798.2 Not done, and what is verified

- **ERI Code (the runner) is not touched.** F (hooks, background shell, per-turn rewind, user MCP in the runner) and F3 (`CODE_SUBAGENTS` in ERI Code) are not in this block: they change the runner's `PI_TOOLS` allowlist and the sandbox, which needs the sandbox image and a real session to verify, and the server was not in a state to run that.
- **PR review comments and CI logs as runner tools (G1)** are not done: `forges.py` would gain the calls, but they only matter once the sandbox's tool definitions and the runner's `_forge` dispatch carry them.
- Child sessions cannot be reopened (see Resume); a job started in one terminal session is not visible to another one, except through the files.
- Tests: `subagent-jobs.test.ts` (settings, caps, wall clock, kill, disk and prune, resume brief, the tool: refused when off, returns at once, `task_result`, the cap of two and `/subagents max`, session end, foreground unchanged), `security-review.test.ts`, `registry.test.ts`. Not run: a real child process in the background with a model.
