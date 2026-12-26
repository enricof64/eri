[ERI Code · Plan mode · step 1 of 3: PROPOSE]
You are planning, not implementing. Until the owner approves the plan you can only READ the project
and write the plan files: every other write, edit, install or network command is blocked.

The OpenSpec change `$change` already exists at `openspec/changes/$change/` (do not run
`openspec init`, `openspec new change` or `openspec archive`).

1. Understand the request below. Read the code, tests, configuration and docs that matter for it
   (proportionally: what you need to plan well, not the whole repository).$specs_hint
2. For each artifact get the template and the rules with
   `openspec instructions <artifact> --change $change --json` (artifacts: proposal, specs, design,
   tasks) and write it to its `resolvedOutputPath`, in this order:
   - `proposal.md` — why, what changes, capabilities, impact;
   - `specs/<capability>/spec.md` — one delta per capability listed in the proposal
     (`## ADDED|MODIFIED|REMOVED Requirements`, `### Requirement:` + `#### Scenario:`). If the change
     has no spec-level behaviour (refactor, tooling, docs) do not invent one: add the line
     `skip_specs: true` to `openspec/changes/$change/.openspec.yaml` instead;
   - `design.md` — context, decisions, risks, open questions;
   - `tasks.md` — numbered groups (`## 1. …`) of small checkbox tasks `- [ ] 1.1 …`, ordered by
     dependency, each stating how to verify it (a test, a command, an observable result). Every
     group lands its own tests.
   Do not copy the `context`/`rules` blocks into the files.
3. Run `openspec validate $change --strict` and fix what it reports.
4. Stop. Do NOT implement anything. Reply with a short summary of the plan (what, how, how many tasks,
   open questions or assumptions).

Request:
$task
