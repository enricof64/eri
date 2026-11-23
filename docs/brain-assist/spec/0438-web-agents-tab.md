## 438. Web chat list: «Agents» as a category tab (2026-11-23, branch `drawer-web`)

§432 put the agent filter in the web chat as a separate «Agents ▾ N» multi-select. The person wants it where the other filters are: a fifth category tab, «Agents», next to All / Chat / Voice / Code. This replaces the §432 web control (the Android and iOS controls are untouched here).

### 438.1 Behaviour
- **Tab.** «Agents» (it: «Agenti») is the last tab of the category row. It is offered once the person has at least one agent, and while it is the chosen one. It has no count (the server's per-category counts do not know it).
- **Selecting it** lists only the chats held with an agent, any agent: the web sends `agent=<every roster id>` (comma-separated) on `GET /v1/history/conversations` and the cross-space list, and no `category`. No server change: §432.2 already takes the parameter. The roster is the person's own space's agents (`GET /v1/agents`), archived ones included, as before. The rows are also cut on the client (`AF.matches`) for a server that ignores `agent=`.
- **Any other category** (All, Chat, ...) clears the agent filter: nothing of it is sent, the chip row hides and the narrowing is forgotten.
- **Chip row.** Only while the tab is active: one chip per agent (avatar and name, archived ones only while chosen). Tapping a chip narrows the list to that agent (`aria-pressed`); tapping it again goes back to every agent. One agent at a time; an older saved multi-selection keeps its first agent. The narrowing is kept on the device (`sb-chat-agent-filter`) and dropped when the agent leaves the roster. The row wraps and scrolls on a narrow screen.
- **No agent / roster not loaded.** The tab with an empty roster asks the server nothing and shows «No chats with agents yet.»; the list is asked again once the roster has loaded. With a narrowed agent the empty state offers «Show all agents».
- **Tabs semantics kept**: `role="tab"`, `aria-selected`, in the `tablist`; the chip row is a labelled `group`. Starting a new chat while on the tab returns to All, as for the other categories.
- **Removed**: the «Agents ▾ N» button, its menu, the ERI («none») entry of the filter, the strings `tab.chat.agent_filter.{button,button_n,menu_title,clear,remove}`.

### 438.2 «Serve a te» targets (web)
Every server target of `needs_you.py` has a destination in `serve-a-te-model.js`: `approvals` and `conversation` open the chat (the conversation itself for an «ask»), `agent_proposals` the Studio's Proposals tab, `schedule` now opens the Scheduled panel in the chat (it used to land on the bare chat), `connector` and `proactive` the matching Settings sections. An unknown target still shows no button (never a dead one).

### 438.3 Code and tests
`mem0-dashboard/js/chat/agent-filter.js` (`TAB`, `effective`, `noAgents`, `narrow`, `chips`, `prune`, `matches`, `emptyKey`), `js/tabs/chat.js` (`setCategory`, `renderCats`, `renderAgentFilter`, `listQuery`), `css/chat.css`; strings `tab.chat.cat.agents`, `tab.chat.agent_filter.*`. Tests: `mem0-dashboard/tests/agent-filter.test.mjs`, `serve-a-te.test.mjs`.

### 438.4 Not verified
Not driven in a browser (the tab row, the chip row at phone width, the roster-loaded reload). `approvals` opens the chat but not the one conversation holding the card (the item carries only the approval id).
