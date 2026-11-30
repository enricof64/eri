## 786. Code parity: complete hooks, repo hooks with trust, tool-call repair (2026-11-30, branch `track/code-parity`)

Block 1 of the track that brings QuERI and ERI Code to the level of Claude Code with the local model (Qwen 3.8) as the daily driver. It extends §617 (hooks) and changes one of its "not done on purpose" items: hooks from the project folder are now read, but only for a folder the person trusted.

### 786.1 Contract

**Verification of Pi 1.3.0 (read-only, no model run).** Pi already repairs malformed JSON string escapes (`repairJson`), fails every call of a message that stopped on `length` (`failToolCallsFromTruncatedMessage`), reports an unparseable argument string as `argumentsError`, and validates and coerces arguments against the tool schema (`validateToolArguments`). Pi does NOT parse tool calls that the model wrote as text (`<tool_call>…`): that is what `toolfix.ts` adds. The BYOK key was not checked (no model call, no secret read in this block).

**Hooks (`eri-pi/core/src/hooks.ts`).**
- New events: `Stop` (Pi `agent_before_settle`, outcome `completed` only), `SubagentStop` (fired by the `task` tool when a child ends), `PreCompact` (Pi `session_before_compact`).
- `Stop`: exit 2 or `{"decision":"block"}` appends a visible message with the reason and continues the run. The payload carries `stop_hook_active`. After `STOP_MAX` (6) consecutive blocks the hook is let go and the person is told; a new prompt or a pass resets the count. Children (`ERI_SUBAGENT_DEPTH`) never run `Stop`: the parent sees `SubagentStop`.
- `SubagentStop`: a block appends the reason to the child's answer that the parent model reads (resuming a child is block 3).
- `PreCompact`: exit 2 cancels a manual or threshold compaction; never an overflow recovery (the next request would fail again).
- `additionalContext`: `{"additionalContext": "…"}` (top level or under `hookSpecificOutput`) for `SessionStart`, `UserPromptSubmit`, `PostToolUse`. `PostToolUse` exit 2 / block / additionalContext is appended to the tool result the model reads (it was dropped before).
- `UserPromptSubmit` runs in Pi's `input` event and can drop the prompt (`handled`); once per prompt, with a fallback in `before_agent_start` if `input` did not fire.
- Hooks still only tighten: no hook grants a permission.

**Repo hooks and trust (`trust.ts`).** `<folder>/.eri/hooks.json` runs only after the person types `/hooks trust` in that folder (never reachable by the model). The approval is pinned to CONTENT: `<agentDir>/hook-trust.json` stores, per folder, the SHA-256 of the hooks file plus of every regular file inside the folder that a hook command names, and a copy of the approved text. At load time the text that was hashed is the text that is parsed. If the hash differs the hooks do NOT run and the session says "Hooks changed: review with /hooks diff and approve again with /hooks trust"; `/hooks diff` prints the removed/added lines and the changed scripts; `/hooks trust` stores the new hash; `/hooks untrust` forgets the folder. A trusted folder whose file disappeared runs nothing. The trust is SEPARATE from `trustedProjects` (the `.eri/agents` list): being there never trusts hooks. An untrusted `.eri/hooks.json` is counted and reported ("n hook(s) ignored"), never run. The model cannot write `.eri/hooks.json` (PreToolUse guard in `hooks.ts`) nor `hook-trust.json` (protected agent dir). `ERI_NO_REPO_HOOKS=1` and the `repo: false` option (future kit profile) turn it off. Limits, on purpose: scripts outside the folder and what a script downloads are not covered, and a script is hashed when hooks are loaded, not at each run.

**Tool calls as text (`toolfix.ts`).** On `message_end` of an assistant message, markup (`<tool_call><function=…>` or Hermes JSON) in a text block becomes real `toolCall` blocks for tools that are active; they then go through the policy and approvals like any call. An unknown tool or a cut call is never run and is replaced by a one-line note; a reply that stopped on `length` converts nothing. The extraction is a port of `brain-assist/assist/toolcall_text.py`, with shared vectors in `eri-pi/core/policy/toolcall_golden.jsonl` (checked from TS and from `brain-assist/tests/test_toolcall_golden.py`).

**Prompt.** `prompts/working.md` rule 11 already forbade inventing a git identity; it now also forbids `git commit`/`git push` (and amend, rebase, reset, force-push) unless the person asked in the conversation. Appended at the end of the file: the stable prefix does not change.

**Verification at the end of a task.** `eri-pi/core/templates/hooks/stop-verify-tests.mjs` (shipped in the package under `templates/`) is a ready `Stop` hook: it detects the project's test command (or `ERI_VERIFY_CMD`), skips a clean git tree, exits 2 with the failing tail while tests are red, and never blocks on its own timeout.

### 786.2 Not done on purpose, and what is verified

- ERI Code's runner does not load hooks or `toolfix` yet in a way that is tested end to end: `toolfix` is installed in the shared extension and is covered by unit tests, hooks stay CLI only (§617) until the runner block.
- `toolfix` was not exercised against a real model that emits text calls; the rewrite relies on Pi replacing the message in place at `message_end` (read in `agent-session.js`, not run end to end).
- Tests: `hooks.test.ts` (content-pinned trust: changed script, changed file, back to approved, revoke, missing file, agents-trust not enough; Stop cap, stop_hook_active, child skip, SubagentStop, PreCompact, additionalContext, input block, PostToolUse feedback, trust on/off, hostile repo, write guard), `toolfix.test.ts`, `verify-hook.test.ts`, `loopguard.test.ts` (3 new edges), `rules.test.ts`, `test_toolcall_golden.py`.
