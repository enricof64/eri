## 616. QuERI plan mode with an approval (2026-11-26, branch `feat/queri-plan-approval`)

Plan mode of the `eri` CLI was read-only and nothing more. Now it ends the way Claude Code's does: the model studies, shows a plan, the person approves it, and the session carries it out. Not in the runner: `plan.ts` is installed by `createEriExtension` only.

### 616.1 Contract

- **Entering.** Shift+Tab, `/access plan`, `--access plan` or the new `/plan`. In Plan mode the system prompt tells the model it is planning and must end with `exit_plan`.
- **`exit_plan({plan})`.** A tool that only works in Plan mode and in a terminal. It shows the plan and asks: «Yes, carry out the plan» (mode becomes Ask), «Yes, … (Auto)» (mode becomes Auto, inside the project) or «No, stay in Plan and revise» (Esc is a no; the person may type what to change and the model gets it back). The prompt is the consent for Auto, so there is no second confirmation. The mode change is the person's choice, never the model's.
- **Where it refuses.** Outside Plan mode («nothing to approve»), with no terminal (`-p`, JSON, RPC: it never switches mode and tells the model to write the plan in its reply), and in a turn started from the web (SPEC §580: not a read tool, blocked).
- **Not done.** Persisting the approved plan as a file, and a «plan» sub-agent.

### 616.2 Tests and what is verified

`core/test/plan.test.ts`: prompt injection in Plan only, approval to Ask and to Auto (no extra confirm, the next edit is no longer refused), refusal with a remark, Esc, no terminal, outside Plan, `/plan`. Not verified: a real model driving `exit_plan` in a terminal; bash in Plan mode still asks until the read-only classifier lands (separate PR).
