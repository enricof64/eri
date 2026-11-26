## 632. QuERI loop guard (2026-11-26, branch `feat/queri-loopguard`)

The `eri` CLI stops a model that repeats the same tool call on a workspace that has not changed: the port of code-runner's `loopguard.py`, in `eri-pi/core/src/loopguard.ts`. CLI only (installed by `createEriExtension`; the runner has its own guard).

### 632.1 Contract

- Key = tool + whitespace-normalised arguments (without `timeout`) + tree fingerprint. 3rd identical call on an unchanged tree: blocked with a note to the model; 4th: blocked and the turn is terminated, with a notice to the person.
- Fingerprint = hash of `git status --porcelain -uall` and `git diff --no-ext-diff --no-textconv HEAD` (3 s timeout, `GIT_OPTIONAL_LOCKS=0`, `core.fsmonitor` off in command scope) plus the count of this session's successful write/edit calls (covers non-git folders and ignored files). Any failure leaves the counter alone.
- `ERI_NO_LOOPGUARD=1` turns it off. A new session starts with empty counts.
- Not done: edits made by a bash command in a non-git folder are not seen.

### 632.2 Tests and what is verified

`core/test/loopguard.test.ts`: the vectors of code-runner's `test_loop_guard_counts_only_unchanged_tree`, the extension flow, the fingerprint on a real temp repo. Real run with qwen38-27b: the third identical `cat` came back as the note and the model stopped.
