## 502. Agent Studio on iOS: the «Tools» and «Skills» tabs, «Belongs to» and «Create agent» from a source (2026-11-25, branch `feat/ios-studio-tabs`)

§465 moved the Agent Studio to shared Compose but left four pieces Android-only (its «Not on iOS» list). They are shared now; the API calls are Android's, unchanged.

### 502.1 What iOS gains
- **«Tools» tab** (`StudioPage.sources`): the tool sources — MCP and OpenAPI servers, their tools and per-tool policy, the templates to add one, test, delete, change the secret. It is Android's `McpScreen` moved to `:core:chatui` `commonMain` (same package, same signature plus `lang` and a `back` slot) with its `McpViewModel` / `McpState` / `McpServerForm` / `AutomationSource` / `ApiAutomationSource`.
- **«Skills» tab** (`StudioPage.skills`): Android's `StudioSkills` as `StudioSkillsPanel(repository, profileKey)`; the client is the new `BrainRepository.skills()` (`/v1/skills`, `SkillsApi`), the same as before.
- **«Belongs to»** (`AgentEditor.sharedAccounts`): `StudioHost` used to pass an empty list. It now passes `SharedAccounts.of(scope, userId, inWorkSpace)`: the profile's shared accounts, none inside a work space. Android's `MainActivity` uses the same function.
- **«Create agent» from a source**: `onMakeAgent` was a no-op. It is the same `StudioViewModel.agentFromServer` + `DraftTarget` handling as Android's `ChatHome` (a draft in the editor, or the ready agent that was installed).
- Import / export stay as §465 left them: share sheet and pasted JSON.

### 502.2 What changed for Android (no regression intended)
`McpScreen`, `WebLinks` (the object; `Context.openHttps` stays in `:app-chat`) and `StudioSkills` (now a thin wrapper) moved; their `R.string` became `composeResources` (`mcp_strings.xml`, en + it, keys unchanged except `retry` → `mcp_retry` and `shared` → `mcp_shared`; Android keeps its own copies for the screens that remain). `DateUtils` → `relativeAge`, `LocalContext.openHttps` → `LocalUriHandler`, `collectAsStateWithLifecycle` → `collectAsState`, `BackHandler` → the `back` slot (ChatHome fills it), the confirmation dialog is a private one. `SchedulesViewModel` and `ScheduleForm` stay in `:app-chat` (same package); `studioLang()` stays there too.

### 502.3 Tests
`SharedAccountsAndMcpFormTest` (core/chatui `commonTest`): the shared-accounts rule and `McpServerForm` (`isValid`, `toCreate`, `toProbe`). Android's `AutomationFormsTest` still runs the same form.

### 502.4 Not verified
No JDK or Mac on the server: Kotlin compilation, the Android build and the tests run in CI; the iOS build is the manual `ios-build` workflow. Not run on a simulator or device: the Tools and Skills tabs against a real server, the editor's «Belongs to» with a shared account, «Create agent» from a source, secrets typed into the iOS keyboard.
