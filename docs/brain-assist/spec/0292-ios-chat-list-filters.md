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

### 292.2 Tests and what is verified

Unit tests: filter to query mapping (Voice sends `voice`), a backend without filters keeps the old list.

Not done: moving Code rows into an ERI Code screen (another agent), Artifacts viewer.
