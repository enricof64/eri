## 503. The legacy `AgentFilterRow` dropdown is removed (2026-11-25, branch `chore/remove-agent-filter-row`)

§437 replaced the §432 «Agents ▾» dropdown with the «Agents» segment and `AgentChipsRow`, and kept `AgentFilterRow` only because Android's drawer (`HistoryPane`) still called it. It does not any more: the owner approved deleting the dead code.

### 503.1 Verified unused
`grep -rn AgentFilterRow` over the whole repository (Android, iOS, tests, debug gallery, screenshot tests, docs) found only its own definition in `chatui/AgentFilterUi.kt`; no Kotlin, Swift or test file references it, and the five strings had no other reader.

### 503.2 What went
- `AgentFilterRow` (`core/chatui/.../AgentFilterUi.kt`) and the imports only it used.
- Its five strings, in `values/` (en) and `values-it/` (it) of `agent_filter_strings.xml`: `agent_filter_button`, `agent_filter_button_n`, `agent_filter_menu_title`, `agent_filter_clear`, `agent_filter_remove`.
- Kept: `AgentChipsRow`, `agentFilterEmptyText`, `agent_filter_archived`, `agent_filter_roster_failed`, `agent_filter_empty*`, `agent_segment_empty*`, `agent_chip_*` (all still used), and `AgentFilter` in `core/model` (rules, store, tests).

### 503.3 Not verified
Kotlin compile is left to CI (no JDK on the server).
