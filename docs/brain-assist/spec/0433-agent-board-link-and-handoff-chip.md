## 433. The agent's board, linked both ways, and the hand-off chip on Work rows (2026-11-22, branch `feat/agents-board-chip`)

Closes the two UI gaps left by §428 and §429.5: an agent had no way to its board («Lavagna agente», §427.4), and a Work row did not say which agent a ticket was handed to. **Nothing is removed**; everything new is drawn only when the server already says the hand-off record is on (`AGENT_HANDOFF_RECORD`, the catalogue's `autonomy.handoff_record`) and, for the roster link, that the agent lives in a work space. Flag off, or an old server: web and apps look exactly as before.

### 433.1 Server (additive, brain-assist)

- `tickets/handoff.board_url(space, agent)`: `<WEB_PUBLIC_URL>/?space=<ws>&board=<agent>`, absolute, **None** unless the flag is on, `WEB_PUBLIC_URL` is `https://` and both ids are plain (`[A-Za-z0-9_-]{1,64}`). The apps never build a web address themselves: they open the server's.
- `GET /v1/agents/roster`: a row of a work-space agent gains `space_id` and `board_url` (flag on only). Personal agents have no board (a board is per work space) and get neither.
- `GET /v1/tasks/work` (ERI Task's «Work: assigned to me»): with the flag on, each row whose ticket has a hand-off record gains `handoff: {agent, name, mode, status, requester_agent, board_url}`. One read of `GET …/spaces/{sid}/assignments?limit=300` per space (not per ticket), as the person. The record shown is the **live** one (queued, running, blocked; newest) else the newest finished one; cancelled ones never. `name` and `requester_agent` come from the agents the person may use in that space; unknown = null and the chip says «an agent». Best effort: a space whose record cannot be read (table missing, space off, mem0-api down) leaves its rows as they were; the list never fails because of a chip. Rows without a record carry no key.

### 433.2 Web

- **Agent → board.** Studio Roster row: «Open board» (only with `autonomy.handoff_record` and a `space_id`) goes to `/?space=<ws>&board=<agent>`. `settings-link.takeBoardLink()` remembers the space and agent (`sb-agent-board`), opens the section and drops `board` from the address (`space` stays: it is the space switcher's). A board link without a space is ignored: a board is per space.
- **Board → agent.** The board page shows «Open the agent: <name>» (`/?studio=agents&focus=<id>`). An agent named by a link is kept in the picker even with no hand-off yet (an empty board), never swapped silently for another agent; an unknown id is not invented.
- **Chip on Work rows.** `work/handoff-chip.js` (+ `-model.js`, pure): «Ada · working» on the ticket rows of Oggi Lavoro «Assigned to me» and of the Ticket page (Mine / All lists), a `.sbadge` span with `role="link"` (it sits inside the row button), click or Enter/Space opens that agent's board. Loaded only when the catalogue says so; a space whose record cannot be read has no chips. Tones: waiting ink, working aqua, blocked and failed rose, finished lilac.
- Strings: `work.handoff.*`, `agentboard.open_agent`, `tab.chat.roster.board` (en, it).

### 433.3 Apps (Android and iOS, common Compose where shared)

- `shared/history/BoardLink`: the only link the apps open is exactly `https://<host>/?space=ws_…&board=<id>` (no extra query, no credentials). Anything else (old server, odd value) draws no link.
- ERI Task «Work: assigned to me»: `WorkTask.handoff` (`WorkHandoff`), `WorkTaskRules.chip/handoffStatus/boardLink`; a chip under the meta line, in the common `core/tasks` `WorkList` (iOS and the shared screen) and Android's own `app-tasks` `WorkListScreen`. Tap opens the board in the browser (VPN or local network: the web address is the server's). A status this build does not know shows as «waiting», never «finished». Without a link the chip is a plain label.
- ERI Chat: `AgentRosterEntry.boardUrl/boardLink` and `AgentAutonomyCaps.handoffRecord`; «Open board» on the common `RosterRow` (iOS panel) and on Android's agent home page.
- Strings: `work_handoff_*` (core/tasks Compose resources and app-tasks), `panel_roster_open_board`, `roster_open_board` (en, it).

### 433.4 Tests

`brain-assist/tests/test_agent_board_chip.py` (pick rule, `board_url` rules, chip only on handed-off tickets and one read per space, flag off = no read and no key, unreadable record never fails the list, no roster link in a personal space or with the flag off); `mem0-dashboard/tests/handoff-chip.test.mjs`; Kotlin `AgentRosterTest` (exact link shape, roster row, catalogue flag) and `WorkListTest` (no record = no chip, chip and link, unknown status and odd link).

### 433.5 Not verified

Nothing was opened in a browser or run on a device or simulator: the web layout of the chip inside the row, the keyboard path, the board page opened from a link and the Android and iOS chip tap (browser hand-off) are untested by hand; the iOS target was compiled on Linux only (needs a Mac check). No live server with the flag on: the field names are those of §427. The roster's positive `board_url` (a work-space agent) is not exercised by a server test, only the negative cases. The ERI Brain apps still have **no board screen**: the link opens the web board.
