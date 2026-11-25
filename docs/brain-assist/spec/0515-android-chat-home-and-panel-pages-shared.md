## 515. Android Chat: ChatHome, the panel pages and the artifact viewer move to the shared module (2026-11-25, branch `refactor/chat-home-shared`)

Step 4 of the code-sharing audit (Chat, UI), fifth slice, after 508, 510, 513 and 514. No visible change on Android. `ChatHome` (the 1,392-line screen that wires the side panel, the conversation, ERI Code, the Agent Studio, the artifact viewer and the voice mode) and the pages it opens were Android's own copy; they now live in `:core:chatui` `commonMain`, same packages, and `:app-chat` draws them from there. iOS does NOT draw them yet: its chat keeps `ChatScreens`; swapping it is a visible iOS change that cannot be checked from this server.

### 515.1 What moved
- `ChatHome` and the pages of the panel: `PanelPages` (projects, artifacts, code), `SchedulesScreen`, `AgentGalleryUi`, `AgentPickerSheet`, `AgentHomeScreen`, `RosterScreen`, `ProposalsScreen`, `TrashPage`, `FeedbackDialog`, `SpacesUi`, `WorkProjectUi`, `VoiceModeScreen`.
- The artifact viewer screen (`ArtifactViewer`) and `ArtifactViewerActions`.
- View models and models: `SchedulesViewModel` (+ `ScheduleForm`), `RosterViewModel`, `NeedsYouViewModel`, `ArtifactLibraryViewModel`, `AgentGallery`, `WorkProjectModel`, `ShareRouting` (`ChatRequest`, the share routing rules), `NEW_SESSION_PREFIX`.
- `ArtifactViewModel` is gone: it was a full copy of the shared `ArtifactViewerModel` plus `: ViewModel()`. `ArtifactViewHolder` (app) only keeps the shared model alive in `viewModelScope`. The duplicates `ArtifactSource` and `ArtifactCardChannel` of `:app-chat` are deleted: Android reads the shared ones.
- 4,880 lines leave `:app-chat/src/main/kotlin` (12,257 to 7,377: 5,138 removed, 258 added, the two Android platform classes and the holder). The tests of the moved code still run in `:app-chat` (`src/test`), not in `commonTest`.

### 515.2 Platform seams
- `ChatHomePlatform` (interface, `ChatHome` takes it as a parameter) and its Android class `AndroidChatHomePlatform`: the push manager and its banner / first-time prompt, the active profile, connectivity, read-aloud, the focus switch, the share sheet, the voice chat (`VoiceChatSession`, implemented by `ChatVoiceChat`) and the microphone permission, the inline OpenUI cards, the code map, the ERI Code extras / picker / downloads, the PDF viewer, the Agent Studio's file dialogs and skills panel, «Apri in ERI Work», the gallery preferences. Each member is the code that stood at that place in `ChatHome`.
- `ArtifactViewerPlatform` / `AndroidArtifactViewerPlatform`: «save as», the share chooser, the locked WebView of the preview, the date style of the versions.
- `PlatformHooks`: `collectLifecycle` (lifecycle-aware `collectAsState`), `LifecycleStartedEffect`, `LifecycleResumedEffect`. Toast, clipboard, links and the system back come from the existing `CodeHost`.
- New expect/actual: `relativeTimeSpan`, `rememberDateTimeLabel` (`RelativeAge`), `decomposeNfd` (for `AgentGallery.fold`). `String.fill` replaces the JVM-only `String.format` for texts read in callbacks.
- `WorkProjectActions.maps`: the «Mappe» tab content is a slot (`CodeMapsPane` is a WebView).

### 515.3 Strings
- Moved to `composeResources` with `app-chat/tools/move_strings_to_chatui.py --ported=...`, plus by hand the five `sched_sum_*` templates (`formatted="false"`, bare `%s` / `%d`: the shared `ScheduleWords` fills them), `space_opened_first` and `work_project_tab_maps` (it was read from `:core:onboarding`'s resources).
- Stay in `res/`: `artifact_to_code_task` (a quoted text with a trailing space) and the `code_shared_*` toasts, read by `AndroidChatHomePlatform`.

### 515.4 Differences from the Android code that was there
- The shared `ArtifactCardChannel` (it replaces the Android copy) has no `@Synchronized` on `Limiter.allow`: it is called from the main thread only. Its `PercentDecoder` now also turns a `+` into a space, like `java.net.URLDecoder` did, so `ArtifactCardChannelTest` is unchanged.
- A work project's colour goes through `parseWorkColor` (expect/actual): `android.graphics.Color.parseColor` on Android, as before; iOS reads `#RRGGBB`. The shared `parseColor` is untouched.
- Fixed on the way: `CodeScreens.kt` (514) imports the Android-only `asImageBitmap` without using it, which breaks `compileCommonMainKotlinMetadata` (so the iOS build) on `main` b0ad9700; the import is gone.

### 515.5 Verified
- `:core:chatui:compileCommonMainKotlinMetadata`, `:core:chatui:compileDebugKotlinAndroid`, `:app-chat:compileDebugKotlin`, `:app-chat:compileDebugUnitTestKotlin`, `:app-chat:testDebugUnitTest` (595 tests), `:app-chat:lintDebug` (0 errors) in the `eclipse-temurin:17` + `android-dev` SDK container.
- `:app-chat:recordParityShots` on a clean worktree of `origin/main` and after: the 48 Android reference screenshots are byte-identical (`cmp`). They cover `ConversationPane` and `HistoryPane`, not `ChatHome`.

### 515.6 Not verified, to do on a Mac / a phone
- No Kotlin/Native compile: the iOS actuals written here (`RelativeAge.ios.kt` x2, `Nfd.ios.kt`, `PlatformHooks.ios.kt`) are new and unchecked (`ios-build.yml` is the check). No iOS code was removed.
- `ChatHome` has no screenshot and no emulator run: the side panel, the pages, the artifact viewer (save as, share, the preview), the voice mode, the push prompt, the ERI Code session pane and the Agent Studio dialogs go through `AndroidChatHomePlatform` / `AndroidArtifactViewerPlatform` and were not exercised on a device.

### 515.7 Not moved
`InlineCardView` and `ArtifactWebView` (Android WebView), `CodeMapsUi` (WebView), `PdfPageViewer` (`PdfRenderer`), `StudioFilesUi` (system file pickers), `codeExtras` and `CodeFilesPane` (`FileBrowser` / `FileDownloads` are Android-only in the design system), `Platform.kt`, Android Auto, widgets, share target, notifications, `ChatVoice`, `MainActivity`.
