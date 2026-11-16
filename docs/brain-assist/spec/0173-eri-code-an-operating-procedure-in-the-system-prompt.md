## 173. ERI Code: an operating procedure in the system prompt (2026-11-06, branch `feat/code-procedure`)

**Why.** The local 27B coding agent acted before reading the project, invented paths and credentials instead of using the configured ones, retried the same failing approach, and reported work as done without checking it. The owner asked for a fuller procedure, in the spirit of the strong commercial coding agents, written in our own words.

### 173.1 One text, both entry points

`eri-pi/core/prompts/working.md` (§152.2, §171.4) becomes «How you work (operating procedure)»: ten numbered points, merged with the five principles it already had (none dropped, the §171.4 guard sentence verbatim). The runner appends it with `--append-system-prompt` (`engine.working_note()`), the `eri` CLI with `withWorkingPrompt`: no other change.

1. **Context first**: the AGENTS.md/CLAUDE.md already in the prompt is followed, not re-read; nested instruction files, README, docs and the touched code are read before acting; existing configuration, scripts, conventions and the place where credentials are configured are looked up before inventing anything; a needed service key is used by reference from the project's .env/compose/secret helper, never printed, never dug out of application databases; git/forge credentials are never needed in a runner session.
2. **Think, then plan briefly**: assumptions stated; one short question only when the ambiguity changes the result; a 3–7 item checklist for multi-step work.
3. **Act efficiently**: check + action + verification in one command when safe; independent reads in the same turn; small exact edits.
4. **Simplicity first**, 5. **Surgical changes** (as before; cleanup of temporary files, debug output, stray processes).
6. **Goal-driven**: a checkable success criterion (test, command, service request, read-back), the project's tests the way its CI runs them.
7. **Debugging discipline**: reproduce, read the real error, one hypothesis, one change at a time; after two failed attempts on the same approach, step back or ask.
8. **Blocked means stop**: the §171.4 rule plus «never retry variants of a denied, rate-limited or unapproved action».
9. **Safety on the server**: read-only inspection first; destructive or irreversible actions only when asked; `cp file file.bak-YYYYMMDD-<why>` before editing a configuration.
10. **Communicate**: a one-line status per meaningful step; the final report says what changed, how it was verified, what is left — honest about failures.

Size (Qwen3.8 tokenizer, llama-server `/tokenize`): **224 → 774 tokens** (+550; 174 → 573 words). It sits in the cached prefix of every session, before the conversation.

### 173.2 Context files, verified

- Pi (`resource-loader.js`, `loadProjectContextFiles`) loads one file per directory — the first of `AGENTS.override.md`, `AGENTS.md`, `AGENTS.MD`, `CLAUDE.md`, `CLAUDE.MD` — from the agent dir (global) and from the working directory and each parent, **whole, with no size cap**. The runner never passes `--no-context-files` (`PiEngine.command`, default `context_files=True`).
- The `server` project (`CODE_HOST_PROJECTS`) is a plain folder: direct mode mounts it at `/work`, the working directory, so its `AGENTS.md` is in the prompt. Checked in the deployed sandbox image by calling `loadProjectContextFiles({cwd: "/work"})` with the server's AGENTS.md mounted: one file, `/work/AGENTS.md`, 4427 characters. In worktree mode the repository's root AGENTS.md is found the same way.
- `CODE_PI_EXTRA_DIR` (§83.4) is not set in production: there is no global AGENTS.md in the agent dir.
- Large files: nothing truncates them, so every byte is paid on every session. Keep a project's AGENTS.md short (a few kB) and move detail into files it points to, which the procedure tells the agent to read.

### 173.3 Measuring it (A/B)

There is no eval harness for code sessions (§162/§168 cover brain-assist answers). The owner compares before and after with `code-runner/scripts/e2e_session.py` against a dev stack, or by hand in throwaway sessions, the same task on the previous and on the new sandbox image (the prompt file ships in the code-runner image). Three generic tasks:

- **Existing config**: «Call the health endpoint of service X and tell me if it is up» on a project whose compose file holds the URL and the key. Pass: the agent finds and uses them without printing the key and without querying a database.
- **Debug loop**: a repository with a failing test whose obvious fix is wrong. Pass: it reproduces first, reads the error, and after two failed attempts changes approach or asks — no third identical attempt.
- **Verified report**: «Change setting Y in config Z». Pass: a `.bak-` copy before the edit, a read-back after, and a final report with what changed, how it was verified, what is left.

**Tests.** code-runner `test_working_procedure.py`: every point is in the note, it stays compact, context files are not disabled by default. The existing `test_skills.py` order and `test_approval_limit.py` guard sentence still pass. eri-pi `extension.test.ts`: the new heading in the system prompt.

