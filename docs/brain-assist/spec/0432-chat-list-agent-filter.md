## 432. Chat lists: filter by agent (2026-11-22, branch `feat/chat-agent-filter`)

Chat, voice and code all live in one list; the person asked to see only the chats held with one or more agents (ERI media, Chef, Posta, …) or with ERI itself. One filter, the same rules in ERI Chat on Android, ERI Chat on iOS and the web chat. The desktop app has no chat code of its own (it loads the web pages the server serves, `apps/eri-desktop/README.md`), so it has the filter with the web chat and needs no change.

### 432.1 Where a chat records its agent
`conversations.meta.agent_id` (§17, set by `POST …/conversations` with `agent_id`, by `PATCH` with `agent_id`, by a project's default agent, and by the agent's own home conversation, channel key `agent:<id>:auto`, §264). It comes back as `agent_id` on every list row (`public_conversation`). A chat with no `agent_id` is held with ERI itself. No new column, no migration.

### 432.2 Server: `agent` query parameter (backward compatible)
`GET /v1/history/conversations` and `GET /v1/history/spaces/conversations` take `agent`, repeatable or comma-separated (`agent=ag_x&agent=none`, `agent=ag_x,none`):
- an agent id keeps the chats bound to it; `none` (alias `eri`) keeps the chats bound to no agent. Several values are an OR.
- ids are matched as stored, never checked against the roster: an agent archived or deleted since still filters its old chats (an id longer than 64 characters is 422 `history.agent_invalid`).
- it is an AND with everything else the lists take: `archived`, `pinned`, `category`/`voice`, `scope`, `project_id`, `before`, the space of the cross-space list, and the full-text search `q` (the filter applies to the hits). Visibility rules are untouched (the SQL clause is added to the existing one; another person's chats never appear).
- absent = the list as before. A server without it ignores the parameter, so the apps also cut the rows themselves (`AgentFilter.matches` / `AF.matches`, no change on a newer server).
- `GET /v1/history/categories` (the per-category counts) is **not** narrowed by agent: the counts describe the categories, not the selection.
Code: `history/routes.py` `_agents_filter`, `history/store.py` `list_conversations(agents=…)`; `work_hub` passes `agent=None` to the route function it calls directly.

### 432.3 Clients
- **Control.** An «Agents» button under «Recent» (web) or under the All/Chat/Voice/Code segments (Android drawer, iOS list; also in the search filters on Android) that opens a multi-select menu: ERI first, then the agents by name, each with its avatar (emoji or initial on the agent's colour) and name; a tick on the chosen ones; «Clear» at the bottom. The button reads «Agents · N» with N chosen. Each choice is also a chip with its avatar and name beside the button; tapping the chip removes it. Archived agents are not offered unless already chosen (then they are marked «archived» so they can be cleared). The control is hidden when the person has no agent and nothing is chosen.
- **Combines** with the search, the category segment, the scope (mine / shared), the archive view, the project filter and the space chip. On the web the existing filter chip in the «Recent» header now also names the agents and «Clear the filters» clears them too.
- **Persisted per device**: web `localStorage` `sb-chat-agent-filter` (JSON array), Android `SharedPreferences` per profile (`eri.chat.agent_filter.<profile id>`), iOS `UserDefaults` (`eri.chat.agent_filter`). Never sent to the server. An id that is no longer in the roster (deleted agent, another profile's) is dropped when the roster loads (Android drops archived agents too: its roster leaves them out).
- **Empty state**, precise: «No chats with Chef, Posta yet.» (agents only) / «No chats with Chef match “pasta”.» (agents + search) with a «Show every chat» action on the web; the usual texts stay for no agent. A roster that failed to load says so in the menu («The agent list could not be loaded, so only ERI and your current choice are shown. Check your connection or the VPN.») and still lets the person clear the choice.
- **Offline** (apps): an agent view never seen online is built from the saved plain list and cut on the device (the copy is saved only for the plain view).
- **Not removed**: every existing filter, menu and page stays.
- **Code.** Web `mem0-dashboard/js/chat/agent-filter.js` (pure) + `js/tabs/chat.js` (`renderAgentFilter`, `setAgentFilter`); strings `tab.chat.agent_filter.*` (`locales/`, mirrored in `i18n/src`). Kotlin `core/model` `shared/history/AgentFilter.kt` (rules, `AgentFilterStore`), `ConversationQuery.agents` (`HistoryApi`, both paths), `chatui/AgentFilterUi.kt` (`agentFilterEmptyText`; the dropdown `AgentFilterRow` was removed in §503; strings `agent_filter_strings.xml` en/it), `ChatListView.agents` / `ChatController.toggleAgent|setAgents` (iOS, `ChatApp`'s `agentFilterStore`), Android `HistoryFilter.agents`, `HistoryViewModel.toggleAgent|setAgents|dropGoneAgents`, `HistoryPane`.
- The roster is the person's own space's agents (`GET /v1/agents`); chats of a work space's agents are listed by id, but those agents are not in the menu.

### 432.4 Tests
`brain-assist/tests/test_history_agent_filter.py` (one, several, `none`/`eri`, comma form, unknown id, archive, search, cross-space list, other users, over-long id). `mem0-dashboard/tests/agent-filter.test.mjs`. Kotlin: `AgentFilterTest` (rules and storage), `HistoryApiTest` (both paths, absent when empty), `ChatListPolishTest` (query, across spaces, picking + search + scope, restore from the device, gone agents, a server that ignores `agent`), `HistoryViewModelTest` (Android: query, persistence, search, gone agents, legacy server, offline).

### 432.5 Not verified
No device or simulator run. iOS was compiled for the simulator target only, the shared Compose menu was not seen on a screen (needs a Mac check on iPhone and iPad: the dropdown position, the chip row, VoiceOver reading of the chips). The Android drawer and the web sidebar were not driven in a browser or on a phone. The desktop app shows the web chat and was not opened.
