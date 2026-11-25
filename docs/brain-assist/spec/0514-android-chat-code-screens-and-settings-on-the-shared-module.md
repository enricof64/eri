## 514. Android Chat: ERI Code screens and the settings page move to the shared module (2026-11-25, branch `refactor/chat-ui-shared-4`)

Step 4 of the code-sharing audit (Chat, UI), fourth slice, after 508 and 510. No visible change on Android. The ERI Code screens and the settings page were Android's own copy; they now live in `:core:chatui` `commonMain` (same packages, so `:app-chat` imports are unchanged). iOS does NOT draw them yet: it keeps its lighter screens. Swapping them is a visible iOS change that cannot be checked from this server.

### 514.1 What moved
- `CodeScreens` (the Code page, session list, new session, the session header, approvals, changes, new project, forks, `DirectExecResultDialog`, `codeNoticeTexts`) and `CodeTerminalUi` (QuERI's banner, the activity bar, the slim line).
- `ChatSettings` (links, server functions, the state / reason / place texts, now `StringResource` instead of an integer id), `ChatSettingsViewModel` + `ChatSettingsSource` + `ApiChatSettingsSource`, and the settings pages as `ChatSettingsContent`.
- `McpScreen` and `ProjectFoldersUi` were already shared (508, 510): nothing left of them in `:app-chat`.
- About 2,800 lines leave `:app-chat/src/main/kotlin`; about 310 are added there (the Android host and the settings adapter).

### 514.2 What stays in `:app-chat`, and how the shared code reaches it
- `CodeHost` (new, in `:core:chatui`): toast, clipboard, opening a link, the biometric / screen-lock unlock before an approval, the system back gesture, a lifecycle-aware `StateFlow` collect, `WhileStarted` (the mirrored terminal attaches only while the screen is in front) and the approval card of the chat pane. `AndroidCodeHost` implements it (`CodeExtras.kt`) and `MainActivity` provides it with `ProvideAndroidCodeHost`. Without a provider the screens get `NoCodeHost`: no toast, no links and **no approval without an unlock** (`unlockThen` calls `onNoLock`).
- `codeExtras` (what a session plugs into `ConversationPane`, so it cannot move before that file), `rememberCodeFold` (window width and keyboard), `CodeFilesPane` (`FileBrowser` and `FileDownloads` are Android-only in the design system), `unlockThen` and `openInSecondBrain` (also used by `InlineApprovalCard` and `GroupedApproval`).
- `ChatSettingsPage` and `SettingsSlots` keep their signature (`MainActivity` calls them). The pages that need Android are `SettingsExtraPage` entries: notifications (the container's profile store and HTTP client), proactive and account pages, appearance, Android Auto. Same order and same ids as before (the open sub-page survives a rotation).

### 514.3 Strings
- About 115 keys used only by the moved files go to `composeResources` (`chat_strings*.xml`, en + it), with `app-chat/tools/move_strings_to_chatui.py --ported=<file>`. The four `ctx_ring_*` texts hold a literal `%` that Compose Resources does not collapse (`%%`): they were written by hand with a single `%`; the plural takes `%1$d`.
- Texts read outside a composable (`codeNoticeTexts`, the file browser errors, the «not installed» toast) are read in the composable and filled with a marker (`\u0001`), because Compose Resources cannot be read from a callback.
- One text changes: the new-session fork dialog's «Cancel» was the system string (`android.R.string.cancel`); it is now the app's `cancel` («Annulla» in Italian). The Android wording wins everywhere else.

### 514.4 Verified
- `:app-chat:compileDebugKotlin`, `:app-chat:testDebugUnitTest` (595 tests, `ChatSettingsTest` now compares `StringResource`s), `:app-chat:lintDebug`, `i18n-check`, in the `eclipse-temurin:17` + `android-dev` SDK container.
- `:app-chat:recordParityShots` before (a clean worktree of `origin/main`) and after: the 48 Android reference screenshots are byte-identical.

### 514.5 Not verified, left open
- iOS: `CodeHost.kt` and the moved files use only common APIs (`kotlin.time.Clock` instead of `System`), but no Kotlin/Native compile was run: **to compile on the Mac** (`ios-build.yml` is the check). No `iosMain` code was written or changed; iOS does not provide a `CodeHost`.
- No screenshot covers the Code page, the approvals, the new-project form or the settings pages, and no emulator run: the unlock, the back gesture, `WhileStarted`, the toasts and the links go through `AndroidCodeHost` and were not exercised on a device. Worth a manual pass of: approving a tool in a Code session (unlock prompt), the mirrored terminal, Settings → Notifications / Android Auto.
- `GalleryPages` (debug) draws `CodePage` without `ProvideAndroidCodeHost`: it renders, but back / links / unlock do nothing there.

### 514.6 Not moved
`CodeFilesPane` and `codeExtras` (above), `CodeMapsUi` (WebView), `CodeErrorText` (read by notifications), `CarSetupUi` (Android Auto). `InlineApprovalCard`, `GroupedApproval`, `Composer`, `MessageItem`, `ConversationPane` and `ChatHome` belong to the other slices of the cascade and were not touched.
