[ERI Code · Task mode · step 1: SPLIT INTO TASKS]
First split the work into tasks; you will carry them out right after, one by one. In this step you can
only READ the project and write the plan files: every other write, edit, install or network command is
blocked.

The OpenSpec change `$change` already exists at `openspec/changes/$change/` (do not run
`openspec init`, `openspec new change` or `openspec archive`).

1. Read what you need to understand the request below.$specs_hint
2. Write a short `openspec/changes/$change/proposal.md` (## Why, ## What Changes, ## Capabilities,
   ## Impact — a few lines each; `openspec instructions proposal --change $change --json` has the
   template).
3. Write `openspec/changes/$change/tasks.md`: numbered groups (`## 1. …`) of small checkbox tasks
   `- [ ] 1.1 …`, in the order they must be done, each one completable on its own and stating how to
   verify it. If the request already lists steps, keep them (split the big ones).
4. Add the line `skip_specs: true` to `openspec/changes/$change/.openspec.yaml` unless you also wrote
   delta specs under `openspec/changes/$change/specs/`.
5. Stop. Do NOT implement anything yet. Reply with the task list in one short paragraph.

Request:
$task
