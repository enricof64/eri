## 635. ERI Chat for iOS draws the Agents gallery and the Studio of Android, on one shared host (2026-11-26, branch `refactor/ios-chat-shared-6b`)

Piece 6b of the merge of the two trees of `:core:chatui` (plan in `_plans/ios-chat-shared-roadmap-20261126.md`; SPEC 615 is the first panel of piece 6, «Scheduled»). Android's `ChatHome` carried about 300 lines that decide what happens when a person edits, deletes, duplicates, hides, imports, exports or installs an agent: which dialog is open, what a tap in the gallery or in the Studio does, and the dialogs themselves. iOS' `StudioHost` had written the same 260 lines again, and the gallery of iOS was a read-only list. The orchestration is now one class, `AgentStudio` (`:core:chatui`, commonMain), and both platforms build it.

The blocker named in SPEC 615.4 was smaller than it looked: iOS already drew the Studio page, the builder, `McpScreen` and the skills panel from Android's code, and its share-sheet export and pasted-text import (`StudioShareExportDialog`, `StudioPasteImportDialog`) already existed in commonMain. What was missing was the host, not the platform parts.

### 635.1 What moved
- `AgentStudio` + `rememberAgentStudio` (`chat/ui/AgentStudio.kt`): the open tab, the builder (`AgentEditor` with its Studio extras), the delete confirmation, the publishing report, export and import; `edit`, `open`, `duplicate`, `hide`, `export`, `importFile`, `galleryAction`, `studioActions(onClose)`, `Dialogs()` and `FileDialogs(platform)`. What belongs to the chat around it comes in as `AgentStudioHooks`: `onChat` (Android: start a chat in the open pane; iOS: new chat and close the page), `onSaved` (Android: a new agent made from an empty chat is picked for it) and `onDeleted` (Android: forget the agent chosen for an empty chat).
- `StudioPlatform` (skills panel, export dialog, import dialog): the three members `ChatHomePlatform` already had, now a parent interface of it. Android's implementations are unchanged (`AndroidChatHomePlatform`); iOS implements it with `PanelStudioPlatform` (share sheet, pasted text; no skills panel without a server).
- Android `ChatHome` builds an `AgentStudio` and calls its two composables where its own dialogs were (the builder and delete with the other dialogs, export and import last). It loses its `Dialog.EditAgent`, `Dialog.DeleteAgent`, `StudioDialog`, `studioTab`, the publishing report state and the nine texts they read.
- iOS `StudioHost` is the page plus the web button; `AgentsArea` draws `AgentGalleryPage`, `RosterScreen`, `AgentHomeScreen` and `ProposalsScreen` of Android over `AgentsViewModel` and `RosterViewModel`.
- `PanelBackend.agentSource` / `studioSource` (additive, default: the API of `repository`): the fixture serves `FixtureStudio`, an in-memory `AgentSource` + `StudioSource`, so create, edit, duplicate, hide, delete, install a preset, import, export, versions and restore work on the simulator without a server.
- Debug seam `-eriDevPanel studio:edit` (also `new`, `delete`, `export`, `import`, `tab=presets`; `agents:roster`, `roster-home`, `proposals`, `resume`): the step after the area, for the screenshots of a simulator that cannot be tapped.
- The view models of the panel pages are built with their scope cancelled when the page leaves (they were never cancelled before).

### 635.2 Deleted
iOS: `RosterRow.kt` (118 lines), the gallery list, `AgentSheet`, `ProposalsEntry`, `ProposalsPage` and the group words of `AgentsArea.kt` (about 130 lines), the dialog state, texts and orchestration of `StudioHost.kt` (about 170 lines) and 21 strings (`panel_agent_*`, `panel_agents_group_*`, `panel_agents_sub`, `panel_roster_*`, `proposals_entry_none`; en + it). Android: about 150 lines of `ChatHome.kt`.

### 635.3 Deliberate differences
- iOS gains: the gallery of Android (search, «Recent», hidden agents, the card menu with edit, duplicate, hide and delete, the «resume the last chat» switch), the roster and the agent home pages, the builder and the delete dialog of Android (`ConfirmDialog`, was an `AlertDialog`), and the Studio in the fixture.
- iOS loses: the bottom sheet of an agent (starters, «New chat», «Continue last chat»); a tap on a card starts a chat and the switch decides whether it resumes the last one. The switch is the visit's own on iOS (not kept; Android mirrors it with the server).
- iOS: the Tools tab of the Studio and the Skills tab need a server, so the fixture shows only Agents and Ready agents. «Open Studio on the web» stays.
- Android: nothing visible. One thing is not the same in code: the builder and the delete dialog are no longer in the same `dialog` variable as the push prompt, so both could be open at once; they never are.

### 635.4 Verified
See the PR description.

### 635.5 Not verified
- Anything that needs a touch on the simulator (the Studio and gallery states are reached through the debug seam only).
- The real server on iOS (`ApiAgentSource`, `ApiStudioSource` on iOS were not run against one).
