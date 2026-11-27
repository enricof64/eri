## 670. QuERI models by role (2026-11-27, branch `feat/queri-model-roles`)

The profile can name a model for each of three jobs, so the one that plans is not the one that types the code and the review is a second pair of eyes. Code: `eri-pi/core/src/roles.ts` (the behaviour), `eri-pi/cli/src/store.ts` and `profile-cmd.ts` (the setting).

### 670.1 Contract

- **Setting.** `roles: {plan?, execute?, review?}` in the profile's `eri.json` (model ids as `/model` lists them). `eri profile set-role plan|execute|review MODEL` (`-` removes it) and `eri profile roles`; `/roles` shows them in a session. Nothing is set by default and no model is named in the code: which model suits which job is the person's choice. A role not set changes nothing.
- **plan.** The main session while it is in Plan mode (Shift+Tab, `/plan`, `/access plan`, `--access plan`): entering Plan mode switches to the plan model, leaving it (the plan approved, or any other mode) gives back the `execute` model, or the one that was in use. A model the person picks by hand meanwhile (`/model`, Ctrl+P) is theirs and is not taken back. The model must be offered by the endpoint under the current model's provider; one that is not is reported once and ignored.
- **execute.** The starting model of a new session (before the profile's plain `model`, and after an explicit `--model`).
- **review.** The `reviewer` sub-agent (the built-in agents declare `role:` in their frontmatter: `planner` = plan, `reviewer` = review, the others execute) and `/review`, which asks the model to run `git diff` and hand it to the reviewer agent (read-only, no shell). An agent file's own `model:` wins over its role; with no role model the child uses the parent's.
- **Child agents** do not switch models by mode (they run in one mode); they get the model of their role at start.
- **Not done, on purpose.** No automatic escalation (a stalled model promoted to a stronger one), no cost ceiling per role (the server's budget applies as ever), no per-project roles: ERI Code's runner has its own routing and is untouched.

### 670.2 Tests and what is verified

`core/test/roles.test.ts`: parsing; the model each built-in agent starts with; Plan mode switching and giving back (with and without `execute`, starting in Plan, a hand-picked model kept, an unavailable model reported once); `/roles` and `/review`. `cli/test/profile.test.ts`: `set-role`, `roles`, clearing and refusals; the store's copy of the role rules agrees with the core's. Not verified: a live session where two real models swap (the registry call and `setModel` are Pi's, tested with a stand-in); whether Pi applies a mid-turn `setModel` before the very next request after `exit_plan` (the turn goes on with the new model on the next provider call by Pi's design, not observed).
