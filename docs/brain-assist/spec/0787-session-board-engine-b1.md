## 787. Session board engine, PR-B1 implementation log (2026-11-30, branch `track/session-board`)

Implements the engine of [§779](0779-kanban-session-board.md) (PR-B1): the board model and its rules, the ERI Code
runner's driver, the `board` event and routes, the `eri` terminal's board, and the export. Everything is **behind a
flag that is off by default**; the apps (PR-B2) are not touched. This file is the log of what was built and where it
differs from §779; §779 stays the contract.

### 787.1 What was built

| Piece | Where |
|---|---|
| The rules, once per language, replaying one golden file (`eri-pi/core/policy/board_golden.jsonl`, written by `gen_board_golden.py` from the Python side) | `code-runner/code_runner/board.py`, `eri-pi/core/src/board/model.ts` |
| Runner: driver (run kind `board`, one card at a time in the same live engine), the model's tools, crash recovery, routes `GET …/board`, `POST …/board/ops` | `code-runner/code_runner/session_board.py`, `api.py` |
| The model's tools `board_done`, `board_block`, `board_note`, `board_status` (+ `board_plan`, `board_add`) over the existing forge channel (`eri.forge`, ops `board_*`): no new engine event, no new transport | `runner/gate.ts`, `session_forge.py` |
| brain-assist: the two proxy routes under `require_code` / `owned`, and `POST …/board/export` | `brain-assist/assist/code/board_routes.py` |
| `eri` terminal: `/board`, widget `eri.board`, the driver on `agent_settled`, tools, the board as a session entry (`eri.board`), `todo` mirrored as cards | `eri-pi/core/src/board/index.ts` (one `installBoard` line in `index.ts`) |
| Prompts (English) | `eri-pi/core/prompts/board_card.md`, `board_nudge.md` |

**Flags.** `CODE_BOARD=1` (runner) / `ERI_BOARD=1` (terminal) turn the board on; with it off the routes answer
`404 board.disabled`, the tools are not in the model's `--tools`, and `_apply_and_verify` is untouched. The
model-written plan (`board_plan`, the model's `board_add`) is a **second** switch, `CODE_BOARD_MODEL_PLAN=1` /
`ERI_BOARD_MODEL_PLAN=1`, off even when the board is on: the person-written board can be turned on without it, as
the owner decided.

**Events.** One new SSE event `board` (`rev`, `state`, `running_card`, `cards[]` = the full changed cards, `order`,
`progress`), a snapshot on every driver pass; `card` is added to the `step`, `file_changed`, `check`, `pr_status`
events while a card runs. The delta follows the §778.2 shape (`rev`, `state`, `cards[]`, `removed[]`, `order`) plus
the session board's header fields; the card fields are §779.2's.

### 787.2 Where this differs from §779 (on purpose)

1. **The confirmation card of `board_plan` is the ▶.** The model's plan creates the cards (`idle`, marked ✦) and
   nothing runs until the person presses ▶: the same guarantee as §779.3 rule 1, with no extra op.
2. **`delegate` and `subagents` are in the closed op set and refused** with `board.unavailable` (PR-B2).
3. **Verification:** `none` and `project_check` (the runner's own check). `verify.kind = command` is refused until
   it can go through the permission gate. In the terminal there is no project check: a card is «non verificata».
4. **OpenSpec:** a session with an OpenSpec change shows its `tasks.md` tasks as cards (`source: openspec`),
   **read-only**: the existing `plan_tasks` loop still drives them, and the board's driver skips them. Making the
   board the loop's source is a follow-up; it was left out to keep `_apply_and_verify` byte-identical.
5. **Priority** is the card's position (rank): «Prima di…» is a `move`; the `priority` label is display only.
6. **Remote (§771):** `remote/*`, `approvals.ts`, `cli_remote.py`, `cli_sync.py` are not touched. The mirror derives
   `board` events from the `eri.board` session entries once the dispatch line is added after `6a689dec4`/`c9a084df4` (PR-B2).
7. **`todo` is a view, not a plan.** In the terminal the model's `todo` checklist is mirrored as cards (`t_<id>`,
   `source: import`), and the OpenSpec tasks are cards of `source: openspec`; the driver never runs a card of either
   source and they never keep the board from reaching `done`. Otherwise the checklist that `working.md` asks the
   model to keep would have become a model-written plan with `ERI_BOARD_MODEL_PLAN` off.
8. **Known small gaps:** `GET …/board` projects `tasks.md` and may bump `rev` without saving or emitting; the delta
   carries `removed: []` as §778.2 does, always empty (B1 has no delete op).
9. **Export of a personal session into a project** needs `confirmed: true` (others can read a project); a
   work-space session can never write the personal CalDAV list.

### 787.3 Tests and what is verified

- Python: `code-runner/tests/test_board.py` (golden replay, all-or-nothing, flag off, the two switches, and **ten
  synthetic tasks** against a stub engine: order, dependencies, failed verification, `board_block`, a missed report
  nudged once then failed, review each card, soft pause, «Pausa subito», crash then paused + interrupted, per-card
  cap); `brain-assist/tests/test_code_board.py` (proxy, stale carries the fresh board, preview, space separation,
  export idempotency: one uid and one `Idempotency-Key = <session>/<card>` per card).
- TypeScript: `core/test/board.test.ts` (the same golden), `core/test/board-queri.test.ts` (driver, nudge, pause now,
  restore paused + interrupted, `todo` alias, commands). The existing policy golden gained the `board_*` rows.
- **Not verified here:** the acceptance run of §779.1(3) **has not been run**. The ten tasks above use a stub
  engine and prove the driver's rules, not that cards make the local model better or worse. Also not run: a real
  model, a real phone, Pi's custom TUI component (the terminal prints the columns with `/board`), CalDAV and the
  ticket server against real services (the writers are tested with fakes).

### 787.4 The real-model acceptance run (to do before the model-written plan is turned on)

Ten real tasks of the criteria of §5 of the plan, each run twice on the same local model with the same prompt:
once as a plain message, once with `CODE_BOARD=1` and `CODE_BOARD_MODEL_PLAN=1` (the model writes its plan, the
person presses ▶). Record per run: success (the project's own check), wall minutes, repeated tool calls, loop-guard
stops. The rule written in advance: the model-written plan stays off unless the board arm is no worse than the plain
arm on all four. The person-written board needs no gate.
