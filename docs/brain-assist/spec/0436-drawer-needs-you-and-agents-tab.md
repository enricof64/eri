## 436. ERI Chat drawer: «Serve a te» that works and is compact, and an «Agenti» segment (2026-11-23, branch `drawer-android`)

Three faults in the Android drawer, reported by the owner.

### 436.1 Every «Serve a te» row leads somewhere
The row handler only knew `conversation` and `agent_proposals`; a `connector` row («Unraid API è bloccato…») did nothing. The target→destination mapping is now one pure function, `DrawerRouting.route` (app-chat), covering every server target of `needs_you.py`: `conversation` (id) → the chat; `agent_proposals` → Proposals page; `schedule` → Schedules page; `proactive` → Agent roster; `connector` and `approvals` → the web chat (settings are web-first; no in-app page exists for them), opened through `WebLinks`/`openHttps` like the other «edit on the web» links. A page this install does not offer falls back to the web; no web address known (or an unknown target, or a `conversation` row without id) → the drawer closes and a toast says «Nothing to open for this item». Never a silent no-op.

### 436.2 Compact card
`NeedsYouCard` (core/today) gets `collapsible` (default false). The drawer passes true: one ~44 dp row «🔔 Serve a te · N ⌄», a small rose dot while collapsed when any item is a warning (`NeedsYouRules.anyWarning`), and a tap on the row expands it in place (3 rows + «altre N», partial notice). The expanded state lives with the composable (the drawer's lifetime). The Today screens (Android and iOS) keep the full card.

### 436.3 «Agenti» is the fifth segment, not a pill
The «Agenti ▾» menu row is removed from the drawer. The Recents control is now Tutte / Chat / Voce / Code / **Agenti**, full width, equal weights, 11 sp (five fit 300 dp; the «RECENTI» label is dropped, «ARCHIVIATE» still shows in the archive). Selecting «Agenti» is `HistoryViewModel.selectSegment(null, every roster agent id)`: the existing agent filter (§432) with all agents, so only chats held with an agent are listed, client-side, no server change. Any other segment is `selectSegment(category, emptySet())`, which clears the agent filter in the same reload. While «Agenti» is lit a chip row of agents shows under the header: tap one → only that agent, tap again → every agent; hidden otherwise. The segment is lit by `RecentsFilter.of(category, agents)` (agents non-empty). Searching reuses the same logic: the search filters row has an «Agenti» chip and the same agent chips. Roles (`Tab`, `selected`) and labels are unchanged. The assistant itself («none») is not part of «Agenti».

### 436.4 Tests
`DrawerRoutingTest` (every target, fallbacks, agent-tab helpers), `HistoryViewModelTest` (segment shows agent chats only and another segment clears), `ChatRedesignTest` (segment mapping), `NeedsYouRulesTest` (warning dot).

### 436.5 Not verified
No device or emulator and no JDK on the authoring host: Kotlin was compiled and run only by CI. The look of the 11 sp five-segment control on a 300 dp drawer, the collapsed row and the expansion are untested on a screen.
