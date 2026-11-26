## 662. QuERI todo and ask_user_question (2026-11-26, branch `feat/queri-todo-ask`)

Two Claude-Code-style tools for the `eri` CLI (`eri-pi/core/src/worktools.ts`), installed by `createEriExtension({workTools:true})`: the CLI sets it; the runner, the default export and a sub-agent child (`ERI_SUBAGENT_DEPTH>=1`) do not. Both names are already in the policy's no-ask list (`WEB_READ_TOOLS`); `policy.ts`, `rules.json` and the golden vectors are untouched.

### 662.1 Contract

- **`todo({action, text?, id?})`.** `list`, `add`, `toggle`, `clear`. Compact text result. State is kept in the tool-result `details` (as Pi's own example), so `/resume` and branching restore it; the TUI shows it as a widget (`eri.todo`) and `/todos` prints it.
- **`ask_user_question({question, options[2..5]})`.** The person picks an option or «Other» and types an answer; Esc is a cancel, and the model is told not to guess. With no terminal (`-p`, JSON, RPC) or in a web turn (SPEC §580) it returns «no terminal: ask in your reply and stop» without waiting.
- **Not done.** Multi-select, multi-question forms, a todo progress bar in the status line.

### 662.2 Tests and what is verified

`core/test/worktools.test.ts`: add/toggle/clear and the widget, restore from the session, install only for the CLI and not in a child, the question (option, typed, Esc, no terminal, too few options).
