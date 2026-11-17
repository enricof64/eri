## 292. ERI Chat on iOS: list filters and the side panel (2026-11-16, branch `feat/ios-chat3-panel-1`)

The iOS chat list gets what Android's drawer and the web sidebar have: the All / Chat / Voice / Code filter
and (next PRs) the tiles Projects, Code, Artifacts, Scheduled, Agents, Studio.

### 292.1 Contract

- Filters: `GET /v1/history/conversations` as `HistoryFilter.toQuery` on Android: All = no `category`, Chat =
  `chat`, Code = `code`, Voice = `category=voice` (the assistant category AND every spoken chat, §78.4). The search
  box searches inside the chosen filter. A Code row opens through the controller's `codeHook` (the ERI Code area);
  without a hook it opens as a chat.
- Opt-in: `ChatBackend.supportsFilters` is false by default, so ERI Brain's Chat tab (same `ChatRoot`) keeps its
  chats-only list. Only ERI Chat on iOS turns it on (`RepositoryChatBackend(repository, filters = true)`).
- The panel is a `ChatPanelHost` handed to `ChatRoot` (null = no panel). Areas plug in through `PanelArea`.

### 292.1b Panel areas (iOS)

- Tiles in the web order: Projects, Code, Artifacts, Scheduled, Agents, Studio (3 x 2 grid above the list).
- Projects: ONE list (§290): `GET /v1/history/spaces/projects` when the person has a work space
  (`SpaceSnapshot.enabled` and a work space, as Android's `everywhere`), else `/v1/history/projects`. A project of a
  work space carries the quiet «Work» marker; never two sections. A project shows default agent, linked folders and its
  chats, and «New chat in this project» creates the conversation with `project_id` and `agent_id` at the first message.
- Agents: `GET /v1/agents`; archived and hidden (per person) are left out; own, shared-account, published. A sheet
  starts a chat with the agent (`agent_id`) or continues `last_conversation_id`.
- Scheduled: `GET /v1/schedules`, pause/resume with `PATCH enabled`; tap opens the chat it writes to. Creating or
  editing a schedule is on the web.
- Studio: READ-ONLY list of agents and tool sources plus «Open Studio on the web» (the editor is not ported).
- Code and Artifacts: placeholder pages; the module that builds them registers a `PanelArea` with id `code` /
  `artifacts` in `ChatAppEnv.panelAreas` and sets `ChatController.codeHook` for Code rows.

### 292.2 Tests and what is verified

Unit tests: panel rules (everywhere, Work marker, one list, agent visibility, registry), filter to query mapping (Voice sends `voice`), a backend without filters keeps the old list.

Not done: moving Code rows into an ERI Code screen (another agent), Artifacts viewer.
