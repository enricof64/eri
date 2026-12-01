## 793. Session board in the apps, remote channel, delegation and sub-agent switch, PR-B2 implementation log (2026-11-30, branch `track/session-board-b2`)

Implements PR-B2 of [§779](0779-kanban-session-board.md) on top of the engine of [§787](0787-session-board-engine-b1.md). Everything stays behind
the board flag (`CODE_BOARD` / `ERI_BOARD`, off by default); the model-written plan keeps its own second switch. §779 stays the contract; this
file records what was built and where it differs.

### 793.1 What was built

| Piece | Where |
|---|---|
| **Remote channel (§771) for the terminal's board.** Mirror event kind `board` (trimmed, every free text through the redactor, one per saved board) and the closed machine message kind `board {rev, ops[≤20]}` with the same op set: no command, path or tool field. The server validates the op names and keys, has its own rate bucket (60/min) and queue (20), orders it after `mode`, and audits `board.<op>` with op kinds, card ids and text LENGTHS only | `eri-pi/core/src/sync/events.ts`, `remote/remote.ts` (one dispatch branch, `board/bridge.ts` is the seam), `brain-assist/assist/code/cli_remote.py`, `cli_sync.py` (kind list) |
| **Delegation** (`delegate` op, `GET …/board/preview`): a card that has not started goes to another model of the session's own list (the egress claims) or back to the session's. Only the person; an API model only after the **preview** of its provider (remembered per session and provider); a server model needs `confirm_swap` (it evicts the loaded one); a session that read private data **never** sends a card to a cloud model; at the key's or the session's cap the card becomes `blocked(budget)` and is never retried by itself | `board.py` / `model.ts` (the rules, golden-tested), `session_board.py` (`board_preview`, the driver runs the card on the delegate model, then back), `api.py` |
| **Sub-agent switch** (`subagents {on, cap}`): off by default, cap 2 by default, clamped to 1..4, shown in the header and in the app | `board.py`, `model.ts`, the app's bar |
| **The apps** (shared Kotlin, so Android and iOS): a «Bacheca» chip and tab in the ERI Code session, on the `core:kanban` component (five fixed columns, the phone pager), a bar (▶ Run, Pause, Pause now, Stop the card, Review each card, Sub-agents, Save as…), a sheet per card (prompt, last steps, files, result, blocked reason; Run this card, Retry, Skip, Approve, Delegate…) and the delegation and export dialogs with their previews. The tab exists only when the server's session JSON carries the compact `board` line, i.e. the board is on | `core/chatui/.../chat/code/SessionBoard.kt` (mapping and closed ops, unit-tested), `chat/ui/SessionBoardPane.kt`, `CodeTab.BOARD`, `core/network/.../CodeApi.kt`, `core/model/.../Code.kt` |
| The session JSON carries a compact `board` line (`enabled`, `state`, `done`, `total`), never the board itself (it can be 256 KiB) | `session_model.py`, `brain-assist/assist/code/service.py` |

### 793.2 Where this differs from §779 (on purpose)

1. **A delegated card runs IN the session**, on the delegate model for that card's turn (`set_model`), with the session's shared context, and the next
   card goes back to the session's model. §779.6 prefers a **clean** packet for an API model; that needs a headless child, which is the sub-agent
   work below. Because the history goes with the card, a session that read private data is refused for cloud models outright (`board.private`)
   instead of offering the «clean packet»; the preview says the history goes along.
2. **Sub-agents: the switch and the cap are state, nothing runs in parallel yet.** The runner's children need the Code harness flag (`CODE_SUBAGENTS`,
   plan phase F3), which is not in main; the board's driver is unchanged (one writing card at a time). The switch is there so the person's decision is
   recorded and shown; it is wired the day F3 lands, as the spec says.
3. **A card dropped in another column never starts anything**: the app maps a drag to a `move` (reorder) or, for a blocked card, back to «To do»;
   everything else is refused (`BoardConflict`), the buttons do the rest.
4. **The terminal cannot delegate** (the key store and `setModel` of `/model` are the delegation path there, not wired to the board yet): a `delegate` op
   from the phone is refused with `board.bad_op` by the terminal's board.
5. **The estimate is tokens only** (characters / 4); the registry's prices are not in the runner, so there is no money figure in the preview yet.

### 793.3 Tests and what is verified

- Python: `code-runner/tests/test_board.py` (delegation: preview required, remembered per provider, private refused, swap confirmation, the card runs on
  the delegate model and the next one goes back, budget blocks; the sub-agent switch; the compact `board` line); the shared golden gained the delegate and
  subagents scenarios (`board_golden.jsonl`, replayed by Python and TypeScript). `brain-assist/tests/test_cli_remote.py`: closed ops, audit without text,
  the board queue does not starve approvals.
- TypeScript: `core/test/board-remote.test.ts` (closed ops, the bridge, a stale revision, no delegation in the terminal, the mirror's `board` event
  redacted), the golden.
- Kotlin: `core/chatui/.../SessionBoardTest.kt` (the mapping to the component's contract in board order, drag rules, stale/disabled mapping, the closed ops).
- **Not verified here:** a real phone, the iOS build (the shared module compiles for Android only here; an exhaustive Swift `switch` over `CodeTab` would need a
  `.board` case, none was found in the sources), a real delegate model, the sub-agent children (not built), the §771 channel against a real terminal and server.
