## 437. «Agents» is a category segment of the shared chat list (2026-11-23, branch `drawer-ios`)

§432 gave the chat list an agent filter as a separate «Agents ▾» dropdown. The wish is a fifth segment next to All / Chat / Voice / Code. This change applies it to the shared Compose chat list (`core/chatui`, used by iOS ERI Chat); the Android-only drawer and the web have their own changes.

### 437.1 Behaviour
- **Segment «Agents» / «Agenti»**: selecting it lists only the chats held with an agent (any agent). Client side only: the agent filter is set to every agent id of the roster (the server's `agent` parameter is already repeatable; no server change). The assistant (`none`) is never in it. Archived and hidden agents are included (their chats still exist).
- **Other segments clear it**: All / Chat / Voice / Code and the extra categories (WhatsApp, …) drop the agent filter, also from the device copy. «Agents» itself shows every kind of chat (filter All, no extra category).
- **Chip row**: while «Agents» is lit, one chip per agent (not archived or hidden, by name; a lit one stays even if archived). A tap narrows to that agent, a tap on the lit chip goes back to every agent. Hidden otherwise.
- **Derived state**: «Agents» is lit exactly when the agent filter is non-empty (so a selection restored from the device after a restart lights it; no new persisted field). The segment is offered when the roster has an agent or a filter is set (so it can always be left). With no roster loaded, tapping it does nothing.
- Empty list under the segment says «No chats with agents yet.» (not a list of every name); a single narrowed agent keeps the §432 sentence.

### 437.2 Code
- `core/model/.../history/AgentsSegment.kt` (new, additive): `AgentsSegment.ids/active/offered/chips/tap`, `agentsSegmentIds(roster)`.
- `ChatController`: `selectAgentsSegment()`, `tapAgentChip(id)`; `setFilter` and `setCategory` clear the agent filter. `toggleAgent` stays (tests, hosts).
- `ChatListFilterBar` gets an optional fifth segment (`onAgents`/`agentsOn`); with five segments the row scrolls sideways on a narrow phone. Each segment is a `Role.Tab` with a content description (VoiceOver); chips are buttons with a «Only X» / «Show every agent again» description.
- `AgentFilterUi.kt`: the shared list no longer shows the dropdown; `AgentChipsRow` replaces it. `AgentFilterRow` and its five strings stay marked LEGACY only because Android's drawer (`HistoryPane`, edited elsewhere) still calls it: delete them once the drawer has the segment. New: `filter_agents` (en «Agents», it «Agenti»), `agent_chip_only`, `agent_chip_all`, `agent_segment_empty*`.

### 437.3 «Needs you» rows
The card's rows with the targets `connector`, `schedule`, `proactive` and `approvals` (`brain-assist/assist/needs_you.py`) did nothing in the shared chat. Now `ChatController.openNeedsYou` opens the web app in the browser through the platform's URI handler: `/?settings=collegamenti` (connector), `/?settings=automazioni` (schedule), `/?settings=proattivo` (proactive), the web chat `/` (approvals, which are answered in a chat). No web address known: the list shows an error line, never a silent no-op. `ChatSettingsRules.webUrl(base, section)` builds the URL.

### 437.4 Tests
`AgentsSegmentTest` (core/model), `ChatListPolishTest` (segment + chip + other segments clear it; needs-you web row with no address).

### 437.5 Not verified
Kotlin/Native (iOS) compile and a run on a device/simulator; VoiceOver reading; the look of the five scrolling segments on a 320 pt phone.
