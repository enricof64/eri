## 465. ERI Chat on iOS: the full Agent Studio (2026-11-24, branch `feat/ios-studio-code`)

### Problem

On iOS the side panel's «Studio» was a read-only list of agents and tool sources plus «Open Studio on the web». The editor, publishing, «Only chosen people», the service states, «Share as it is» and the post-save report (SPEC 444-448) existed only in the Android module `app-chat` (`AgentsUi`, `AgentShareUi`, `StudioUi`, their view models), written against Android `R.string`.

### Decision

The Studio is shared Compose, same screens on both platforms; the platform parts are slots.

- **Moved to `core/chatui` `commonMain`, same Kotlin packages** (so `app-chat` and its imports are unchanged): `AgentsViewModel` / `AgentForm` / `AgentsState`, `AgentSource` + `ApiAgentSource`, `AgentLook`, `Studio`, `Catalog`, `StudioViewModel` + `ApiStudioSource`, and the screens `AgentEditor`, `AgentShareSection` / `AgentShareReport`, `StudioPage`. The small pieces they use (`AgentGlyph`, `ChatIconButton`, `PageTopBar`, `AgentTile`, `Loading`, `parseColor`) moved with them (`chat/ui/StudioKit.kt`).
- **Strings:** about 130 strings and the `studio_tools_n` plural moved to `composeResources` (`studio_strings.xml`, en + it). The Android resources stay: the Android-only screens still use them.
- **No platform API in shared code:** `System.currentTimeMillis` → `kotlin.time.Clock`; `java.text.Normalizer` (export file name) → an accent table; `Context.openHttps` → `LocalUriHandler`; relative time → `relativeAge`.
- **Slots of `StudioPage`:** `sources` (the «Tools» tab, MCP sources) and `skills`. Android passes `McpScreen` and `StudioSkills`; iOS passes nothing, so the tabs are not offered and tool sources / skills stay on the web («Open Studio on the web» is kept under the page).
- **Export / import:** Android keeps the file pickers and share chooser (`StudioFilesUi.kt`, `app-chat`). iOS has `StudioShareExportDialog` (the system share sheet) and `StudioPasteImportDialog` (pasted JSON), `chat/ui/StudioShareDialogs.kt`.
- **iOS host:** `StudioHost` (panel `StudioArea`) builds the view models from `PanelBackend.repository` (new, null on a fixture, which keeps the old read-only page) and wires the same actions as Android's `ChatHome`: chat, edit, duplicate, hide, delete (with confirmation), install, import, export, versions + restore, «Help me write them», publish and share (SPEC 447/448), the post-save report. Notices are a short banner instead of a toast.
- **Not on iOS (by choice):** the tool-source screen and the skills tab; the shared accounts' «Belongs to» picker; «Create agent» from a tool source (it lives on the sources tab). *(All four were ported in §502.)*

### Tests

The pure tests moved to `core/chatui` `commonTest`: `StudioTest`, `CatalogTest`, `AgentFormTest`, `AgentsViewModelTest` (`kotlin.test`, no platform API). `FakeAgents` stays in `app-chat` tests for the gallery tests.

### Not verified

Nothing was run on a device or simulator by the author: compiled by CI only (Android; iOS when `ios-build.yml` exists).
