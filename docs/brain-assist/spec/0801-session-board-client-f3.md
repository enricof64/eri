## 801. Session board, client side of the children: parallel cards and the clean packet (2026-11-30, branch `track/session-board-c1`)

Stacked on F3 ([§800](0800-board-children-f3.md)) and so on B3 ([§799](0799-session-board-closing-b3.md)) and B2 ([§793](0793-session-board-apps-remote-delegation-b2.md)). §800.2 said the apps and the TypeScript twin did not know `parallel_ok` or `clean`; this closes that. Still behind the board flag, and the children behind `CODE_SUBAGENTS`.

### 801.1 What was built

- **The shared contract.** `model.ts` now has what `board.py` has: the `edit` field `parallel_ok`; `delegate {clean, confirm}` with `env.kids`; `cleanPacket` and `packetHash` (sha-256, first 16 hex), twins of `clean_packet` and `packet_hash`; the executor's `packet` pin and the card's `context` (`shared` / `clean`). The golden (`board_golden.jsonl`) gained a scenario with all of it, including the packet text and its hash, so Python and TypeScript cannot drift: `clean` without children is `board.unavailable`, a private session needs `clean` and `confirm` every time and the dependencies done, a delegation back to the session returns the context to `shared`. The text of the packet is also a golden step (the preview and the send are one function on each side).
- **The apps** (shared Kotlin): several `doing` cards at once are the component's normal grouping; each running card (the writer and the children) has its own «Stop #n» in the bar; a card sheet has the per-card «Parallel» toggle (read-only cards, only when the runner has children); a parallel card shows `∥` next to its number. The delegation dialog offers «Send as a clean packet» when the runner has children, forces it for a private session (a private session without children is refused as before), and shows **the packet text itself** — the `packet` the preview returns, the very text the child is sent — instead of the card's prompt; the send carries `clean` and `confirm`.
- **The terminal** (`/board`): `parallel N [on|off]` sets the flag (shown as `∥`); `delegate N <provider/model> clean` is the same op, and the terminal answers `board.unavailable`: it has no children, its own `task` tool is not the board's driver. The terminal's driver still runs one card at a time. The remote channel accepts the two new op keys (`parallel_ok`, `clean`), still a closed set.

### 801.2 What is left

- The terminal has no children, so no parallel cards and no clean packet there; wiring them to QuERI's `task` tool is separate work.
- The dashboard's web tab (no browser here); a real phone; the iOS build; a real cloud model and key.

### 801.3 Tests

`test_board.py` and `board.test.ts` replay the same golden; `board-delegate.test.ts` (`parallel`, clean refused in the terminal); `SessionBoardTest.kt` (two `doing` cards, the flags, the ops); `test_cli_remote.py` (the new keys pass, the rest still refused).
