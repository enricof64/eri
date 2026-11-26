## 621. QuERI: the person's own rules, git identity, `.claude/commands` (2026-11-26, branch `fix/queri-working-rules`)

The audit of 26/11 saw the model invent a git author when none was configured. The fix is a neutral rule in the shared procedure, and the place for a person's own preferences (commit trailers, conventions) is the person's own configuration, never the repository.

### 621.1 Contract

- `eri-pi/core/prompts/working.md` (shared with the runner) gains rule 11: never invent or set a git identity (stop and ask); follow the commit conventions and trailers that the project or the person's instructions define; add no trailer nobody asked for. No trailer text, name or email is in the repository's code or prompts (a test greps for it).
- `~/.eri/agent/AGENTS.md` (the engine's user-level context file) is loaded for every project. The policy lets the model read it (`AGENT_READ_SAFE`) and never write it; the credentials next to it stay denied.
- Profile setting `commitTrailers` in `eri.json` (`eri profile set-trailers "Key: value" ...`, `eri profile trailers`): up to 10 single-line `Key: value` entries, added to the system prompt as one short instruction. Empty by default: nothing is added.
- `.claude/commands/*.md` of the project and `<agent dir>/commands/*.md` are offered as prompt templates (`/name`, `$ARGUMENTS`, `$1`). Direct children only; no sub-folder namespaces, no `!` shell lines. The engine itself did not read `.claude/commands` before (checked in its sources and by a built-CLI test).

### 621.2 Tests and what is verified

`core/test/rules.test.ts`, `cli/test/rules.e2e.test.ts` (built CLI, fake endpoint: AGENTS.md in the prompt, trailers on/off, `/ship v2.0` expanded from `.claude/commands`).
