## 668. QuERI background commands (2026-11-27, branch `feat/queri-background`)

The `eri` CLI can start a command without waiting for it (a dev server, a watcher, a long build) and read what it prints when the model wants. Code: `eri-pi/core/src/background.ts`, CLI only (never in the runner, never in a child agent).

### 668.1 Contract

- **Tools.** `bash_bg {command}` starts it and returns an id (`j1`, `j2`…) at once. `bash_output {id, wait_s?, until?, all?}` returns what the command wrote since the last read, and whether it still runs; `wait_s` (max 120) waits for new output, `until` (a regular expression, default wait 30 s) waits until the output matches or the command ends: this is the monitor, with no polling loop. `bash_stop {id}` ends the command and its children and returns the last output. `/jobs` lists, `/jobs kill ID` stops, `/jobs out ID` shows the output. The footer shows `bg: N` while some run, and a line tells the person when one ends.
- **Permissions.** For every permission layer `bash_bg` IS `bash` (`policyTool`): the policy and its dangerous list, the saved rules (`Bash(npm test:*)`), Plan mode's read-only classifier, the exfiltration guard, the approval text and the hooks (`PreToolUse` matcher `bash`) all see the command as a `bash` call. A remote (web) turn cannot call it (not in `REMOTE_TURN_TOOLS`). `bash_output` and `bash_stop` only touch commands this session started and never ask.
- **Limits.** 8 running at once; the newest 256 KB of output is kept per job; a read returns at most 30 KB and says how many older characters it left out; all jobs end with the session (SIGTERM to the process group, then SIGKILL after 2 s). The shell is Pi's own (`/bin/bash`, Git Bash on Windows); a Windows job is ended with `taskkill /pid N /T /F`.
- **Not done, on purpose.** A finished job does not wake the model by itself (it reads with `bash_output`); jobs do not survive `eri` exiting; no output to a file; no stdin to a job.

### 668.2 Tests and what is verified

`core/test/background.test.ts`: real processes through `/bin/sh` (incremental reads, `until`, timeout, stderr and exit code, stopping a tree, the output cap and the «older output not shown» count, the job limit, a shell that cannot start); the spawn plan and the kill plan for Windows as pure functions; the three tools and `/jobs` through the extension; the permission aliasing (Plan mode, Ask, never-asks, child agents). Not verified: a real Windows machine (only the plans are tested), a real terminal session with a model.
