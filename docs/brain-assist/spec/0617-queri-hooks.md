## 617. Queri hooks (2026-11-26, branch `feat/queri-hooks`)

The `eri` CLI runs shell commands the person configures on events (PreToolUse, PostToolUse, UserPromptSubmit, SessionStart, SessionEnd). CLI only: the runner and the default export of eri-pi never install them. Not done on purpose: hooks from the project folder, a hook that grants a permission.

### 617.1 Contract

- Config only in `<agentDir>/hooks.json` (`hooks` global, `projects[<abs path>].hooks` per project). The workspace is never read: it may be a fresh clone and the model can write in it.
- The policy denies the model any write/edit into the agent directory, also when the workspace contains it (a home directory). Same reason string family as before; the golden vectors are unchanged.
- stdin: JSON (`event`, `cwd`, `session`, `tool`, `input`, `prompt`, `output`). PreToolUse blocks with exit 2 (stderr = reason) or `{"decision":"block"}`; it runs before the approvals and can only tighten.
- Timeout 10 s default (1..120), process group killed; failures fail open unless `failClosed`.
- UserPromptSubmit / SessionStart stdout becomes a hidden context message. `/hooks`, `/hooks reload`.

### 617.2 Tests and what is verified

`core/test/hooks.test.ts`: block by exit 2 and JSON, matcher and `if`, fail-open/closed, timeout, context, project keying and the workspace never read, policy denial of writes to `hooks.json`.
