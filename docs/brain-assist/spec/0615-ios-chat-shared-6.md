## 615. ERI Chat for iOS draws the scheduled-tasks screen of Android (2026-11-26, branch `feat/ios-chat-shared-6`)

Piece 6 of the merge of the two trees of `:core:chatui` (plan in `_plans/ios-chat-shared-roadmap-20261126.md`), first panel: «Scheduled». The panel was written twice: `SchedulesScreen` (Android, over `SchedulesViewModel`) and a read-only page of iOS (`SchedulesArea`, a list with a switch; editing «on the web»). iOS now draws `SchedulesScreen`; the other three panels of the piece (Agents, Studio, Projects) are not in this PR, see 615.4.

### 615.1 What moved
- `PanelBackend` loses `schedules()` and `setScheduleEnabled()` and gains `automation: AutomationSource?` (default null). `RepositoryPanelBackend` answers `ApiAutomationSource(repository)`, the same source Android's `SchedulesViewModel` reads.
- `SchedulesArea` builds the `SchedulesViewModel` over it (its scope cancelled when the page leaves), opens a chat with `ChatController.open`, and shows the VM's notices as a line at the bottom (iOS has no toast).
- `FixtureAutomationSource` (new, `-eriDevFixture` and tests): the schedules live in memory, so create, edit, delete and «Run now» work on the simulator; the tool sources throw (not part of the fixture).

### 615.2 Deleted from iOS
The list page, `ScheduleCard`, the day-name helper and the schedule words of `SchedulesArea.kt` (about 110 lines), the two `PanelBackend` calls and their fixture, and 20 strings (`panel_sched_*`, `panel_day_*`, en + it).

### 615.3 Deliberate differences
- iOS gains: the detail page with the run history and «Run now», the editor (daily, weekly, hourly or cron, preview of the next runs, notification policy), delete, the limits of the server, the dashed empty state with the orb.
- iOS loses: the «Open on the web» button and the line «Create and edit schedules on the web» (editing is here now).
- Android: untouched (no shared Android composable or ViewModel changed), so no parity run.

### 615.4 Not done
Agents (gallery, editor, versions, roster, proposals), Studio (with the MCP screen and skills) and Projects: Android's screens are driven by an orchestration that lives inside `ChatHome` (the dialog state of the agent editor, delete, duplicate, import, export, install of a preset, the folder pickers), about 300 lines that need extracting into a shared host before iOS can draw them; and Studio / Agents use the platform file pickers and share sheet (`StudioExportDialog`, `StudioImportDialog`, `StudioSkills`) that have no iOS counterpart yet. That is a piece of its own.

### 615.5 Verified
- Linux: iOS klib compile of `:core:chatui` (main and test), `:app-ios-chat`, `:app-ios-brain`; Android compile of `:app-chat` and `:androidApp`; `:core:chatui:testDebugUnitTest`; `i18n-check`, `spec-sections`.
- Mac: see the PR description.

### 615.6 Not verified
- Anything that needs a touch (switch, new, edit, delete, «Run now»), the real server (`ApiAutomationSource` on iOS was not run against one), a Dynamic Type or VoiceOver pass.
