## 614. QuERI saved permissions (2026-11-26, branch `feat/queri-permissions`)

The `eri` CLI remembers a person's allow and deny rules between sessions, so `npm test`, `npx vitest` or a read outside the project stop asking every time. Nothing changes for the runner (`code-runner`): the shared policy matrix (`policy/rules.json`, `golden.jsonl`) is untouched, the rules act in a layer above it (`eri-pi/core/src/permissions.ts`, called from `approvals.ts`).

### 614.1 Contract

- **File.** `<agentDir>/permissions.json` (default `~/.eri/agent`, mode 0600): `{allow, deny, projects: {"<project root>": {allow, deny}}}`. The project root is the git root of the working directory, else the directory. The agent directory is the one the policy already hides from the agent (file tools and shell), so a model or a cloned repository cannot grant itself a rule.
- **Repository file.** `<workspace>/.eri/permissions.json` is read for `deny` only. The agent can write inside the workspace, so an `allow` there would be a way to approve itself.
- **Rule syntax** (Claude Code's): `Bash(npm test:*)` prefix of whole words, `Bash(git status)` exact, `Read(/dir/**)`, `Edit(/dir/**)` (also `~` and relative paths), `mcp(tool_name)`, or a bare tool name. A prefix or exact rule never matches a command with shell syntax (`; & | \` $ ( ) < > \`, newline): `npm test && curl …` is not `npm test`. A `deny` rule is the other way round: it hits any command of a chain.
- **Effect.** A deny rule blocks the call (also an otherwise allowed one). An allow rule only turns an *ask* into a yes. It never overrides the deny list or any ask the policy marks `noAuto` (dangerous commands, the exfiltration guard after private Brain data was read), and it is ignored in a turn started from the web (SPEC §580). In Plan mode a saved allow does not lift the read-only rule.
- **Prompt.** The approval prompt gets a fourth choice, «Yes, always in this project: <rule>», with the narrowest useful rule (the first two words of a command, the directory of a file; the exact command for inline interpreter code, network tools and deletions). It is not offered for destructive steps or the dangerous list.
- **`/permissions`.** Lists the rules in force with their origin, `allow|deny RULE [--user]` adds one (project by default, `--user` for every project), `rm RULE` removes it.

### 614.2 Tests and what is verified

`core/test/permissions.test.ts`: the grammar, prefix and chain behaviour, trees and `..`, suggestions, the file (0600, per project, broken file), the repository file denies only, «Yes, always» across sessions, a deny rule, the dangerous list unaffected, the agent unable to write `permissions.json`, `/permissions`. Not verified: a session with a real terminal on Windows (paths are posix-only until the Windows PR).
