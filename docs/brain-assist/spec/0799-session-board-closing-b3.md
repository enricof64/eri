## 799. Session board, PR-B3: what closes the Kanban and what is left (2026-11-30, branch `track/session-board-b3`)

Stacked on PR-B2 ([§793](0793-session-board-apps-remote-delegation-b2.md)); the contract stays [§779](0779-kanban-session-board.md). Everything is still behind the board flag.

### 799.1 What this closes

1. **A bug of B2:** the apps called `GET /v1/code/sessions/{id}/board/preview` on brain-assist, but only the runner had that route, so the delegation preview of the apps answered 404. brain-assist now serves it (`board_routes.py`), as the owner of the session (`require_code` / `owned`).
2. **Prices in the preview** (§779.6): for a paid model of the registry the preview carries `price {amount, currency, assumed_output_tokens}` from the model's own price (`paid_models.cost_of`); the answer is assumed at 4000 tokens, said in the text. The apps show it. A free or unknown model has no figure, never a made-up one.
3. **Delegation from the terminal** (§793.2 item 3): `/board delegate N <provider/model|session>` prints the preview first (what leaves, the text of the card, the results of its dependencies, a token estimate, the price when the model has one); the same command with `confirm` sends. The models are the ones Pi can use now; a priced or price-unknown endpoint counts as cloud, a local one stays on the network, the ERI server's own models are the shared ones. The card runs on its model for its turn only and the previous model is put back (`pi.setModel`). A session that read private data (the Brain) never sends a card to a cloud model. The phone still cannot delegate: only the terminal's preview shows the person what leaves.
4. **The whole cycle, offline, with a stub model** (`test_15_full_cycle_plan_delegate_review_close`): the model proposes a plan (nothing runs), the person edits a card, orders dependencies, delegates one card after its preview, asks to review each card, approves them one by one, the board closes; the delegated card ran on its model, the person's edit is what the model received, the preview was remembered for the provider.

### 799.2 What is left, and why

- **A «clean packet» for a private session** (§779.6): instead of the total refusal of B2, §779 asks for a fresh headless child that gets only the card and its dependencies' results. That is the runner's child process, the same machinery as the sub-agents: it needs the Code harness with children (`CODE_SUBAGENTS`, plan phase F3), which is not in main. Until then a private session is refused for cloud models.
- **Sub-agents running in parallel** (§779.3 rule 2): same dependency. The switch, the cap (default 2) and the rules are in; nothing runs in parallel.
- **The web dashboard's Board tab**: not done. The Code panel of `mem0-dashboard` (`code-ui.js`) switches panes through CSS and `data-pane` attributes in several places; a fourth pane cannot be checked without a browser, and a half-wired one would break the existing tabs. The same routes are ready for it.
- **The key's remaining monthly budget in the preview** (§779.6): the registry has prices, not a per-key remaining budget the runner can read; at the cap the card still becomes `blocked(budget)`.
- **The real-model acceptance run** (§787.4): still not run; the model-written plan stays off.

### 799.3 Tests and what is not verified

`code-runner/tests/test_board.py` (the full cycle), `brain-assist/tests/test_code_board.py` (the preview route and its price), `eri-pi/core/test/board-delegate.test.ts` (preview then confirm, the model set and put back, private refused, the phone refused), the Kotlin build of the chat module. Not verified: a real phone, the iOS build, a real paid model and key, the terminal against a real Pi session.
